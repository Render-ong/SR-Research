#!/usr/bin/env python3
"""One gate for the plan and the archive's mechanical constraints.

The agent writes plan.json / questions.json / quota.json. This script never
drafts them and never "fixes" them: it only refuses the ones that are provably
broken. There is no separate frame.json — who/where/which-decision live inside
plan.json, so a study has exactly one contract.

    validate.py plan      four-question self-check + persona/question coverage
    validate.py quota     composition vs quota (percent-point deviations)
    validate.py compare   are two score files comparable?

Everything reported here is deterministic: string membership, proportions,
term coverage. It cannot judge whether a criterion really supports the
decision, or whether an income is plausible in that city. That judgement stays
with the agent and goes into plan.json's self_check.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DECISION_TYPES = ("price", "value", "message", "policy", "b2b", "experience", "general")
DECISION_UNITS = ("individual", "couple", "household", "organization", "community")
PLACE_MODES = ("bounded", "independent")
MOBILITY_KINDS = ("none", "migrant", "temporary", "seasonal")
MOBILITY_FIELDS = ("site_relation", "residence_tenure", "origin_place")
ANSWER_MODES = ("deliberate", "affective", "herd", "habit", "constrained", "perfunctory")
SEGMENT_MIN_N = 5

KPI_TERMS = (
    "复购率", "转化率", "留存率", "净推荐值", "NPS", "客单价", "渗透率",
    "市占率", "毛利率", "ROI", "ROAS", "CAC", "LTV", "动销", "库存周转",
    "点击率", "曝光量", "ARPU", "GMV",
)
LEADING_TERMS = ("难道", "你不觉得", "显然", "当然会", "一定会", "是不是因为",
                 "这么好", "这么好的", "难道不", "肯定会")
WALK_AWAY_TERMS = ("放弃", "不买", "不做", "算了", "换", "拒绝", "走人", "退出", "不签", "不投", "不要")
GENERIC_TERMS = {"现在", "怎么", "什么", "这个", "那个", "多少", "事情", "东西", "情况",
                 "问题", "考虑", "觉得", "他们", "我们", "可以", "一个", "如果"}
BINARY_PATTERNS = (
    r"^(?:你|您)?(?:会|愿意|想|打算|计划)?(?:不会)?(?:买|要|使用|选择|接受|考虑)[吗呢？?]*$",
    r"是不是(?:会|要|想)",
    r"有没有(?:兴趣|意向|需求)",
)
SCORE_ASK = ("打分", "评分", "1-5", "1 到 5", "一分到五分", "几星", "几分")
MONEY_UNITS = {"万": 10000, "千": 1000, "元": 1, "块": 1}
CHI2_CRIT_05 = [3.84, 5.99, 7.81, 9.49, 11.07, 12.59, 14.07, 15.51, 16.92, 18.31, 19.68, 21.03]


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def read_json(path: str) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_personas(path: Optional[str]) -> List[Dict[str, str]]:
    if not path:
        return []
    with Path(path).open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def issue(code: str, severity: str, where: str, message: str, fix: str) -> Dict[str, str]:
    return {"code": code, "severity": severity, "where": where, "message": message, "fix": fix}


def terms_of(c: Dict[str, Any]) -> List[str]:
    return [str(t) for t in (c.get("terms") or []) if len(str(t)) >= 2]


def weak_terms(c: Dict[str, Any]) -> bool:
    terms = terms_of(c)
    return not terms or all(t in GENERIC_TERMS for t in terms)


def hits(text: str, terms: List[str]) -> List[str]:
    return [t for t in terms if t and t in text]


def persona_text(row: Dict[str, str]) -> str:
    keys = ("archetype", "age", "occupation", "role", "scenario", "pain_point",
            "self_intro", "background_story", "income", "budget", "location",
            "site_relation", "residence_tenure", "origin_place", "segment")
    return " ".join(str(row.get(k) or "") for k in keys)


def parse_money(value: Any) -> Optional[Tuple[float, float]]:
    text = str(value or "").strip().replace(",", "").replace("，", "")
    if not text:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)\s*(万|千)?\s*(?:[-~—到至]\s*(\d+(?:\.\d+)?)\s*(万|千)?)?", text)
    if not m:
        return None
    unit = m.group(2) or (m.group(4) if m.group(3) else None)
    low = float(m.group(1)) * MONEY_UNITS.get(unit or "元", 1)
    high = float(m.group(3)) * MONEY_UNITS.get(m.group(4) or unit or "元", 1) if m.group(3) else low
    if re.search(r"每月|/月|月薪|月入", text):
        low, high = low * 12, high * 12
    return min(low, high), max(low, high)


def money_label(pair: Optional[Tuple[float, float]]) -> str:
    if not pair:
        return "未知"
    fmt = lambda v: f"{v / 10000:.1f}万" if v >= 10000 else f"{v:.0f}元"
    a, b = pair
    return fmt(a) if abs(b - a) < 1 else f"{fmt(a)}–{fmt(b)}"


def load_plan(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Tolerant read: the agent writes the JSON by hand, so fill safe defaults."""
    decision = raw.get("decision") or {}
    place = raw.get("place") or {}
    people = raw.get("people") or {}
    answers = raw.get("answers") or {}
    criteria = []
    for i, c in enumerate(decision.get("criteria") or []):
        criteria.append({
            "id": str(c.get("id") or f"c{i + 1}"),
            "label": str(c.get("label") or ""),
            "question": str(c.get("question") or ""),
            "terms": [str(t) for t in (c.get("terms") or [])],
            "test": str(c.get("test") or ""),
            "why": str(c.get("why") or ""),
        })
    segments = []
    for i, s in enumerate(people.get("segments") or []):
        segments.append({
            "id": str(s.get("id") or f"s{i + 1}"),
            "label": str(s.get("label") or ""),
            "share": float(s.get("share") or 0),
            "min_n": int(s.get("min_n") or 0),
            "match_terms": [str(t) for t in (s.get("match_terms") or []) if str(t).strip()],
            "why": str(s.get("why") or ""),
            "recruit": str(s.get("recruit") or ""),
            "screen": [str(x) for x in (s.get("screen") or [])],
            "mobility": str(s.get("mobility") or "none"),
        })
    site = place.get("site") or ""
    if isinstance(site, dict):
        site = str(site.get("name") or "")
    modes = {k: float(v) for k, v in (answers.get("modes") or {}).items()
             if k in ANSWER_MODES and isinstance(v, (int, float))}
    return {
        "decision": {
            "question": str(decision.get("question") or ""),
            "type": str(decision.get("type") or "general"),
            "unit": str(decision.get("unit") or "individual"),
            "who_decides": str(decision.get("who_decides") or ""),
            "who_pays": str(decision.get("who_pays") or ""),
            "trigger": str(decision.get("trigger") or ""),
            "alternatives": [str(x) for x in (decision.get("alternatives") or [])],
            "criteria": criteria,
            "not_to_conclude": [str(x) for x in (decision.get("not_to_conclude") or [])],
        },
        "place": {
            "mode": str(place.get("mode") or "independent"),
            "site": str(site),
            "aliases": [str(x) for x in (place.get("aliases") or [])],
            "dependency": [str(x) for x in (place.get("dependency") or [])],
        },
        "people": {
            "population": str(people.get("population") or ""),
            "n_target": people.get("n_target"),
            "mobility": str(people.get("mobility") or "none"),
            "must_exclude": [str(x) for x in (people.get("must_exclude") or [])],
            "must_include": [str(x) for x in (people.get("must_include") or [])],
            "segments": segments,
        },
        "answers": {
            "modes": modes,
            "web_check": bool(answers.get("web_check")),
            "allow_non_rational": bool(answers.get("allow_non_rational", True)),
        },
        "self_check": raw.get("self_check") or {},
    }


def pack(errors: List[Dict[str, str]], warnings: List[Dict[str, str]],
         gate: str, coverage: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    by_code: Dict[str, int] = {}
    for h in errors + warnings:
        by_code[h["code"]] = by_code.get(h["code"], 0) + 1
    report: Dict[str, Any] = {
        "gate": gate,
        "status": "blocked" if errors else "ok",
        "n_errors": len(errors), "n_warnings": len(warnings),
        "by_code": by_code, "errors": errors, "warnings": warnings,
        "note": "机械检查只查字符串、比例与覆盖；判据是否真的支撑决定，由 Agent 写进 self_check。",
    }
    if coverage is not None:
        report["coverage"] = coverage
    return report


# ---------------------------------------------------------------------------
# gate: plan — 四问自检
# ---------------------------------------------------------------------------

def gate_plan(raw_plan: Dict[str, Any], personas: List[Dict[str, str]],
              questions: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    p = load_plan(raw_plan)
    d, place, people, answers = p["decision"], p["place"], p["people"], p["answers"]
    criteria, segments = d["criteria"], people["segments"]
    errors: List[Dict[str, str]] = []
    warnings: List[Dict[str, str]] = []

    # 1 问对问题
    if not d["question"]:
        errors.append(issue("no_decision_question", "error", "decision.question",
                            "没有决策句，判据和问题无处对齐。", "写成一句取舍：要不要/选哪个/定到多少。"))
    if len(criteria) < 3:
        errors.append(issue("too_few_criteria", "error", "decision.criteria",
                            f"只有 {len(criteria)} 条判据（至少 3 条）。", "补：现状、参照、代价/上限、放弃条件。"))
    elif len(criteria) > 7:
        warnings.append(issue("too_many_criteria", "warning", "decision.criteria",
                              f"{len(criteria)} 条判据，一次问不完。", "压到 5 条以内。"))
    for c in criteria:
        where = f"decision.criteria[{c['id']}]"
        blob = f"{c['label']} {c['question']}"
        bad_kpi = next((k for k in KPI_TERMS if k in c["question"]), "")
        if bad_kpi:
            errors.append(issue("kpi_question", "error", where,
                                f"问了受访者不可能知道的「{bad_kpi}」。", "改成他经历过的：上次何时、为什么没再来。"))
        bad_lead = next((k for k in LEADING_TERMS if k in blob), "")
        if bad_lead:
            errors.append(issue("leading_criterion", "error", where,
                                f"判据带诱导「{bad_lead}」。", "去掉评价词，问当时发生了什么。"))
        if not c["test"]:
            warnings.append(issue("criterion_no_test", "warning", where,
                                  "没写什么算答到。", "写一句可判读标准，如“能说出参照价和上限”。"))
        if weak_terms(c):
            warnings.append(issue("criterion_weak_terms", "warning", where,
                                  "terms 为空或全是通用词，覆盖检查会失真。", "换成这期材料里的词。"))
    if criteria and not any(any(w in f"{c['label']} {c['question']} {c['test']}" for w in WALK_AWAY_TERMS)
                            for c in criteria):
        warnings.append(issue("no_walk_away", "warning", "decision.criteria",
                              "没有一条问放弃条件，样本会偏正面。", "补一条拒绝/放弃条件。"))
    if len(d["alternatives"]) < 2:
        warnings.append(issue("too_few_alternatives", "warning", "decision.alternatives",
                              "替代方案少于 2 条，价格判断会失真。", "写 2–3 个真实替代。"))
    if not d["trigger"]:
        warnings.append(issue("no_trigger", "warning", "decision.trigger",
                              "没写什么时候真会面对这个决定。", "写一个具体触发点。"))
    if not d["not_to_conclude"]:
        warnings.append(issue("no_not_to_conclude", "warning", "decision.not_to_conclude",
                              "没写这份研究不能得出什么。", "至少写：不能预测销量/份额、不能代表未覆盖人群。"))
    if d["type"] == "price":
        blob = " ".join(f"{c['label']}{c['question']}{c['terms']}" for c in criteria)
        if not any(w in blob for w in ("参照", "比", "上限", "最多", "替代", "放弃", "置换")):
            warnings.append(issue("price_criteria_missing_anchors", "warning", "decision.criteria",
                                  "价格研究没有参照价/上限/替代。", "补“拿什么比、最多付多少”。"))

    # 2 问对人
    if not segments:
        errors.append(issue("no_segments", "error", "people.segments",
                            "没有分段，只能说“总体来看”。", "写 2–5 类必须在场的人。"))
    if len(segments) == 1:
        warnings.append(issue("single_segment", "warning", "people.segments",
                              "只有一类人，答不了“谁更买账”。", "按决策角色或处境切出第二类。"))
    if segments:
        total = sum(s["share"] for s in segments)
        if abs(total - 1.0) > 0.05:
            warnings.append(issue("segment_share_mismatch", "warning", "people.segments",
                                  f"share 合计 {total:.2f}，偏离 1。", "调到 1.00 或注明是相对权重。"))
        if len({s["label"] for s in segments}) != len(segments):
            errors.append(issue("duplicate_segment", "error", "people.segments",
                                "有两类人共用 label，会被合并。", "改成可区分的标签。"))
    for s in segments:
        where = f"people.segments[{s['id']}]"
        if not s["why"]:
            warnings.append(issue("segment_no_why", "warning", where,
                                  f"「{s['label']}」没说为什么必须在样本里。", "写他的决策角色。"))
        if not s["recruit"]:
            warnings.append(issue("segment_no_recruit", "warning", where,
                                  f"「{s['label']}」没写从哪找。", "写具体渠道。"))
        if len(s["screen"]) < 2:
            warnings.append(issue("segment_no_screen", "warning", where,
                                  f"「{s['label']}」筛人问题不足 2 条。", "写能区分“像”和“真是”的问题。"))
        if s["min_n"] < SEGMENT_MIN_N:
            warnings.append(issue("segment_too_small", "warning", where,
                                  f"「{s['label']}」min_n={s['min_n']}。", "补到 5 人或只做定性引用。"))
    if not people["population"]:
        errors.append(issue("no_population", "error", "people.population",
                            "没有一句话定义目标人群。", "写“在 X 地、处于 Y 状态、正面对 Z 决定的人”。"))
    if people["mobility"] != "none" and place["mode"] == "bounded" and not place["site"]:
        errors.append(issue("mobility_without_site", "error", "place.site",
                            "迁移人群研究没写研究地。", "补 site 与依赖项。"))

    # 3 问对地方
    if not raw_plan.get("place"):
        warnings.append(issue("place_omitted", "warning", "place",
                              "没写 place，按 independent（结论不依赖具体地点）处理。",
                              "确认确实不依赖；依赖就写 bounded + site + dependency。"))
    if place["mode"] == "bounded":
        if not place["site"]:
            errors.append(issue("bounded_without_site", "error", "place.site",
                                "声明限定地点却没写哪里。", "补 site 及依赖。"))
        if len(place["dependency"]) < 2:
            warnings.append(issue("place_dependency_thin", "warning", "place.dependency",
                                  "没写哪些结论依赖这个地方。", "至少写两条：房租、就业、气候、政策。"))

    # 4 问对决策类型：先查取值合法，再按类型推规则。
    # 拼错的枚举会静默退化成 general/individual/independent，绕过所有相关检查。
    for where, value, allowed in (
        ("decision.type", d["type"], DECISION_TYPES),
        ("decision.unit", d["unit"], DECISION_UNITS),
        ("place.mode", place["mode"], PLACE_MODES),
        ("people.mobility", people["mobility"], MOBILITY_KINDS),
        *((f"people.segments[{s['id']}].mobility", s["mobility"], MOBILITY_KINDS)
          for s in segments),
    ):
        if value not in allowed:
            errors.append(issue("invalid_enum", "error", where,
                                f"「{value}」不是合法取值。", f"改成：{' / '.join(allowed)}。"))
    unknown_modes = [str(k) for k in ((raw_plan.get("answers") or {}).get("modes") or {})
                     if k not in ANSWER_MODES]
    if unknown_modes:
        errors.append(issue("unknown_answer_mode", "error", "answers.modes",
                            f"未知回答方式：{'、'.join(unknown_modes)}，会被静默丢弃。",
                            f"只用：{' / '.join(ANSWER_MODES)}。"))
    bad_mode_values = []
    for k, v in ((raw_plan.get("answers") or {}).get("modes") or {}).items():
        if k not in ANSWER_MODES:
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            bad_mode_values.append(f"{k}={v!r}")
        elif v < 0 or v > 1:
            bad_mode_values.append(f"{k}={v}")
    if bad_mode_values:
        errors.append(issue("invalid_answer_mode_share", "error", "answers.modes",
                            "回答方式占比必须是 0–1 的数字：" + "、".join(bad_mode_values) + "。",
                            "写成数字（如 \"deliberate\": 0.6）；字符串会让 run_survey 直接报错。"))
    if d["unit"] in ("couple", "household", "organization", "community"):
        warnings.append(issue("unit_without_joint", "warning", "decision.unit",
                              f"决策单元是 {d['unit']}，单人设模拟不了协商。",
                              "安排联合访谈，或在报告里写明只采集个人视角。"))
    if d["unit"] == "organization" and d["who_decides"] and d["who_pays"] == d["who_decides"]:
        warnings.append(issue("b2b_decider_is_payer", "warning", "decision",
                              "B2B 里拍板人与出钱人写成同一个。", "分开写：谁提、谁批、谁用、谁付。"))
    if d["type"] in ("price", "policy", "b2b") and not answers["web_check"]:
        warnings.append(issue("facts_not_checked", "warning", "answers.web_check",
                              "这类判断依赖真实行情，但关掉了联网核实。", "打开 web_check。"))
    modes = answers["modes"]
    if not modes:
        warnings.append(issue("no_answer_modes", "warning", "answers.modes",
                              "没写回答方式，整批人都会认真算账。",
                              "按 plan 示例给出六种占比，至少留 20–35% 给非理性。"))
    total_modes = sum(modes.values())
    if total_modes and abs(total_modes - 1.0) > 0.05:
        warnings.append(issue("mode_share_mismatch", "warning", "answers.modes",
                              f"回答方式比例合计 {total_modes:.2f}。", "调到 1.00 或注明是权重。"))
    if modes and all(k == "deliberate" for k, v in modes.items() if v):
        warnings.append(issue("all_rational", "warning", "answers.modes",
                              "全员认真算账，价格结论会过于干净。", "留 20–35% 给跟风/喜好/敷衍。"))
    if modes.get("perfunctory", 0) > 0.25:
        warnings.append(issue("too_much_perfunctory", "warning", "answers.modes",
                              "敷衍超过四分之一，可用回答不够。", "降到 5–15%。"))

    # 5 人设与计划交叉核对
    seg_cov: List[Dict[str, Any]] = []
    if personas:
        has_seg_col = "segment" in personas[0]
        for s in segments:
            if has_seg_col:
                n = sum(1 for r in personas if str(r.get("segment") or "").strip() == s["label"])
            else:
                n = sum(1 for r in personas if hits(persona_text(r), s["match_terms"]))
            seg_cov.append({"id": s["id"], "label": s["label"], "n": n, "min_n": s["min_n"]})
            if n == 0:
                errors.append(issue("segment_uncovered", "error", f"personas/{s['id']}",
                                    f"「{s['label']}」在 {len(personas)} 个人设里一个都没有。",
                                    "补人设或补 match_terms。"))
            elif s["min_n"] and n < s["min_n"]:
                warnings.append(issue("segment_below_min", "warning", f"personas/{s['id']}",
                                      f"「{s['label']}」只有 {n} 人，低于 min_n。", "补人或降为定性。"))
        aliases = [place["site"], *(place["aliases"] or [])]
        aliases = [a for a in aliases if a]
        for i, r in enumerate(personas):
            pid = str(r.get("id") or f"p{i + 1:03d}")
            where = f"personas/{pid}"
            loc = str(r.get("location") or "").strip()
            # 空字符串是任何字符串的子串，必须先单独判断，否则 location 留空会绕过地点核对。
            site_ok = bool(loc) and any(a in loc or loc in a for a in aliases)
            if place["mode"] == "bounded" and aliases and not site_ok:
                errors.append(issue("site_mismatch", "error", where + ".location",
                                    f"研究地是「{place['site']}」，人设在「{loc or '空'}」。",
                                    "改 location 并重做资料检索。"))
            text = persona_text(r)
            excluded = [w for w in people["must_exclude"] if w and w in text]
            if excluded:
                errors.append(issue("population_excluded", "error", where,
                                    f"人设带了排除身份「{'、'.join(excluded)}」。", "换人或改 archetype。"))
            if people["must_include"] and not any(w in text for w in people["must_include"]):
                warnings.append(issue("population_missing", "warning", where,
                                      "目标身份词一个人设里都没有。", "确认后改 archetype 或剔掉。"))
            if people["mobility"] != "none" and not any(str(r.get(f) or "").strip() for f in MOBILITY_FIELDS):
                warnings.append(issue("mobility_identity_missing", "warning", where,
                                      "迁移研究但没写为什么在这、待多久、从哪来。",
                                      "补 site_relation / residence_tenure / origin_place。"))
            budget, income = parse_money(r.get("budget")), parse_money(r.get("income"))
            if budget and income and income[0] > 0 and budget[1] / income[0] > 2:
                warnings.append(issue("budget_income_mismatch", "warning", where,
                                      f"预算 {money_label(budget)} 是年收入 {money_label(income)} 的 2 倍以上。",
                                      "核对预算口径或换人设。"))
        if people.get("n_target") and len(personas) < int(people["n_target"]):
            warnings.append(issue("sample_below_target", "warning", "people.n_target",
                                  f"计划 {people['n_target']} 人，实际 {len(personas)} 人。", "补人或改目标。"))

    # 6 判据是否真被问到
    crit_cov: List[Dict[str, Any]] = []
    if questions is not None:
        core = questions.get("core") or questions.get("questions") or []
        texts = [str(q.get("text") if isinstance(q, dict) else q) for q in core]
        for c in criteria:
            n = sum(1 for t in texts if hits(t, terms_of(c)))
            crit_cov.append({"id": c["id"], "label": c["label"], "n_questions": n, "covered": bool(n)})
            if texts and not n:
                errors.append(issue("criterion_unasked", "error", f"questions/{c['id']}",
                                    f"判据「{c['label']}」没有任何问题问到它。", "补一条问题。"))

    coverage = {
        "criteria": crit_cov,
        "segments": seg_cov,
        "criteria_covered": sum(1 for c in crit_cov if c["covered"]),
        "criteria_total": len(crit_cov),
    }
    return pack(errors, warnings, "plan", coverage)


# ---------------------------------------------------------------------------
# gate: questions — 问法自身的质量
# ---------------------------------------------------------------------------

def gate_questions(raw: Dict[str, Any], plan: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    core = raw.get("core") or raw.get("questions") or []
    # Same aliases as run_survey.load_question_items and collect.extract_qa:
    # a question written as {"question": ...} must not be scored as "too short"
    # just because this gate looked for "text" only.
    texts = [
        str((q.get("text") or q.get("question") or q.get("q")) if isinstance(q, dict) else q)
        for q in core
    ]
    errors: List[Dict[str, str]] = []
    warnings: List[Dict[str, str]] = []
    if len(texts) < 4:
        errors.append(issue("too_few_questions", "error", "questions",
                            f"只有 {len(texts)} 条问题（至少 4 条）。", "补问取舍与条件。"))
    seen: List[str] = []
    for i, t in enumerate(texts):
        if len(t) < 8:
            warnings.append(issue("question_too_short", "warning", f"questions[{i + 1}]",
                                  f"问题太短（{len(t)} 字）。", "写具体处境。"))
        if any(re.search(pat, t.strip()) for pat in BINARY_PATTERNS):
            warnings.append(issue("binary_question", "warning", f"questions[{i + 1}]",
                                  "二值问句，只能答会/不会。", "改成“什么情况下会”。"))
        if any(w in t for w in SCORE_ASK):
            warnings.append(issue("score_in_question", "warning", f"questions[{i + 1}]",
                                  "在问题里要数字评分。", "评分由量表统一处理。"))
        norm = re.sub(r"\s+", "", t)
        if any(norm in re.sub(r"\s+", "", s) or re.sub(r"\s+", "", s) in norm for s in seen):
            errors.append(issue("duplicate_question", "error", f"questions[{i + 1}]",
                                "与前面的问题几乎重复。", "删掉或改成不同角度。"))
        else:
            seen.append(t)
    # 题号是逐题回答、问答矩阵、附录提问表的唯一连接键：重复会让两题的回答
    # 互相覆盖，所以必须提示；缺号由 run_survey 自动补 q1..qN，不报。
    qids: List[str] = []
    for i, q in enumerate(core):
        qid = str(q.get("qid") or q.get("id") or "").strip() if isinstance(q, dict) else ""
        if not qid:
            continue
        # collect_interviews matches qids case-insensitively, so `q1` and `Q1`
        # are the same slot and must be reported as a duplicate here too.
        key = re.sub(r"[\s\u3000]+", "", qid).casefold()
        if key in qids:
            warnings.append(issue("duplicate_qid", "warning", f"questions[{i + 1}]",
                                  f"题号「{qid}」与前面的题重复（大小写不敏感）。",
                                  "让题号唯一；重名的那条会被 run_survey 自动改名成 q{序号}-2，"
                                  "报告里的题号会跟着变。"))
        qids.append(key)
    criterion_cov: List[Dict[str, Any]] = []
    if plan is not None:
        # 必须拿本次 --questions 的题面去对判据逐条算覆盖。
        # gate_plan(plan, [], None) 的 questions 参数为 None，coverage 恒为空，不能用。
        plan_criteria = load_plan(plan)["decision"]["criteria"]
        known_ids = {c["id"] for c in plan_criteria}
        for i, q in enumerate(core):
            ref = str((q.get("criterion") or q.get("cid") or "") if isinstance(q, dict) else "").strip()
            if ref and ref not in known_ids:
                warnings.append(issue("unknown_criterion", "warning", f"questions[{i + 1}]",
                                      f"criterion=「{ref}」不在 plan 判据里。",
                                      "对齐 plan.json 的判据 id，或删掉该字段。"))
        for c in plan_criteria:
            n = sum(1 for t in texts if hits(t, terms_of(c)))
            criterion_cov.append({"id": c["id"], "label": c["label"],
                                  "n_questions": n, "covered": bool(n)})
            if texts and not n:
                errors.append(issue("criterion_unasked", "error", f"questions/{c['id']}",
                                    f"判据「{c['label']}」没有被问到。", "补一条问题。"))
    coverage = {"criteria": criterion_cov,
                "criteria_covered": sum(1 for c in criterion_cov if c["covered"]),
                "criteria_total": len(criterion_cov)} if plan is not None else None
    return pack(errors, warnings, "questions", coverage)


# ---------------------------------------------------------------------------
# gate: quota
# ---------------------------------------------------------------------------

def _numbers_with_units(text: str) -> List[float]:
    """Numbers in a quota label, honouring per-number 万/千 units.

    "18-29" -> [18, 29]; "10万以上" -> [100000]; "8000-1.5万" -> [8000, 15000].
    """
    out: List[float] = []
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(万|千)?", text):
        mult = {"万": 10000.0, "千": 1000.0}.get(m.group(2) or "", 1.0)
        out.append(float(m.group(1)) * mult)
    return out


def _range_of(key: str) -> Tuple[Optional[float], Optional[float]]:
    """Parse a bucket label into [lo, hi]; None means unbounded on that side."""
    k = str(key).strip().replace(" ", "")
    nums = _numbers_with_units(k)
    if not nums:
        return None, None
    if len(nums) >= 2:
        return min(nums), max(nums)
    n = nums[0]
    if re.search(r"以上|及以上|\+|起|大于|超过|>=|≥", k):
        return n, None
    if re.search(r"以下|及以下|以内|不到|小于|<=|≤|<", k):
        return None, n
    return n, n


def _bucket(value: Any, distribution: Dict[str, float]) -> Optional[str]:
    text = str(value or "").strip()
    if not text:
        return None
    if text in distribution:
        return text
    nums = _numbers_with_units(text)
    if not nums:
        return None
    num = nums[0]
    for key in distribution:
        lo, hi = _range_of(key)
        if lo is None and hi is None:
            continue
        if (lo is None or num >= lo) and (hi is None or num <= hi):
            return key
    return None


def gate_quota(personas: List[Dict[str, str]], quota: Dict[str, Any]) -> Dict[str, Any]:
    n = len(personas)
    tolerance = float(quota.get("tolerance") or 0.1)
    if n == 0:
        report = pack([], [issue("no_personas", "warning", "personas",
                                 "人设库为空（没有数据行），配额无法校验。",
                                 "先写 02_personas/personas.csv 再跑 quota 关卡。")], "quota")
        report.update({
            "status": "empty", "n_personas": 0, "tolerance": tolerance,
            "max_abs_deviation": 0.0, "dimensions": {},
            "personas_without_sources": [],
            "generated_at": datetime.now().isoformat(timespec="seconds"),
        })
        return report
    dims: Dict[str, Any] = {}
    overall = 0.0
    for dim, spec in (quota.get("dimensions") or {}).items():
        dist = {str(k): float(v) for k, v in (spec.get("distribution") or {}).items()}
        field = str(spec.get("field") or dim)
        counts = {k: 0 for k in dist}
        for r in personas:
            b = _bucket(r.get(field), dist)
            if b:
                counts[b] += 1
        observed = {k: (v / n if n else 0.0) for k, v in counts.items()}
        deviation = {k: round(observed.get(k, 0.0) - target, 4) for k, target in dist.items()}
        max_dev = max((abs(v) for v in deviation.values()), default=0.0)
        overall = max(overall, max_dev)
        chi = sum((counts.get(k, 0) - target * n) ** 2 / (target * n)
                  for k, target in dist.items() if target > 0)
        df = max(len(dist) - 1, 1)
        crit = CHI2_CRIT_05[min(df, len(CHI2_CRIT_05)) - 1]
        dims[dim] = {
            "status": "ok" if max_dev <= tolerance else ("drift" if max_dev <= tolerance * 2 else "off"),
            "target": dist, "observed": {k: round(v, 4) for k, v in observed.items()},
            "counts": counts, "deviation": deviation,
            "max_abs_deviation": round(max_dev, 4),
            "chi_square": round(chi, 2), "chi_square_critical_05": crit,
            "chi_square_significant": chi > crit,
            "unlisted_share": round((n - sum(counts.values())) / n, 4) if n else 0.0,
            "source": spec.get("source") or quota.get("source") or "",
        }
    status = "ok" if overall <= tolerance else ("drift" if overall <= tolerance * 2 else "off")
    missing = [str(r.get("id") or "") for r in personas
               if not str(r.get("grounding_sources") or "").strip()
               and not str(r.get("library_sources") or "").strip()]
    warnings: List[Dict[str, str]] = []
    for dim, info in dims.items():
        if info["status"] != "ok":
            worst = sorted(info["deviation"].items(), key=lambda kv: -abs(kv[1]))[:2]
            warnings.append(issue("quota_drift", "warning", f"quota/{dim}",
                                  f"偏差 {info['max_abs_deviation']:.0%}（"
                                  + "、".join(f"{k} {v:+.0%}" for k, v in worst) + "）。",
                                  "补人或承认结构性偏差。"))
        if info["unlisted_share"]:
            warnings.append(issue("quota_unlisted", "warning", f"quota/{dim}",
                                  f"{info['unlisted_share']:.0%} 落在配额未定义取值上。", "补定义或改字段。"))
    if missing:
        warnings.append(issue("personas_without_sources", "warning", "personas",
                              f"{len([x for x in missing if x])} 个人设没有任何来源，只能当假设。",
                              "补公开来源。"))
    report = pack([], warnings, "quota")
    report.update({
        "status": status, "n_personas": n, "tolerance": tolerance,
        "max_abs_deviation": round(overall, 4), "dimensions": dims,
        "personas_without_sources": [x for x in missing if x],
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    })
    return report


# ---------------------------------------------------------------------------
# gate: compare
# ---------------------------------------------------------------------------

def gate_compare(scores: List[Dict[str, Any]]) -> Dict[str, Any]:
    errors: List[Dict[str, str]] = []
    for key, code in (("scale", "scale_mismatch"),
                      ("is_true_ssr", "backend_mismatch"),
                      ("embedding_model", "embedding_mismatch")):
        values = {str(s.get(key, "")) for s in scores}
        if len(values) > 1:
            errors.append(issue(code, "error", key,
                                f"不同版本用了不同的 {key}：{'、'.join(sorted(values))}。",
                                "用同一套设置重算所有版本。"))
    return pack(errors, [], "compare", {"n_files": len(scores)})


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def emit(report: Dict[str, Any], out: Optional[str], strict: bool) -> int:
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if out:
        path = Path(out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    brief = {k: report[k] for k in ("gate", "status", "n_errors", "n_warnings", "by_code") if k in report}
    if "coverage" in report:
        brief["coverage"] = report["coverage"]
    print(json.dumps(brief, ensure_ascii=False))
    if strict and report["n_errors"]:
        print(f"{report['gate']} check failed: "
              + "、".join(sorted({e["code"] for e in report["errors"]})), file=sys.stderr)
        return 2
    return 0


def normalize_questions(obj: Any) -> Optional[Dict[str, Any]]:
    """Accept both {"questions": [...]} / {"core": [...]} and a bare top-level
    array — run_survey.py accepts all three, so the gate must too."""
    if obj is None:
        return None
    if isinstance(obj, list):
        return {"questions": obj}
    if not isinstance(obj, dict):
        raise SystemExit("questions file must be a JSON array or object")
    return obj


def main() -> int:
    ap = argparse.ArgumentParser(description="Mechanical gates for the study plan and archive.")
    sub = ap.add_subparsers(dest="gate", required=True)

    a = sub.add_parser("plan", help="four-question self-check + coverage")
    a.add_argument("--plan", required=True)
    a.add_argument("--personas")
    a.add_argument("--questions")
    a.add_argument("--report")
    a.add_argument("--strict", action="store_true")

    a = sub.add_parser("questions", help="question-plan quality")
    a.add_argument("--questions", required=True)
    a.add_argument("--plan")
    a.add_argument("--report")
    a.add_argument("--strict", action="store_true")

    a = sub.add_parser("quota", help="composition vs quota")
    a.add_argument("--personas", required=True)
    a.add_argument("--quota", required=True)
    a.add_argument("--report")
    a.add_argument("--strict", action="store_true")

    a = sub.add_parser("compare", help="are score files comparable")
    a.add_argument("--scores", nargs="+", required=True)
    a.add_argument("--report")
    a.add_argument("--strict", action="store_true")

    args = ap.parse_args()
    if args.gate == "plan":
        questions = normalize_questions(read_json(args.questions)) if args.questions else None
        report = gate_plan(read_json(args.plan), read_personas(args.personas), questions)
    elif args.gate == "questions":
        plan = read_json(args.plan) if args.plan else None
        report = gate_questions(normalize_questions(read_json(args.questions)), plan)
    elif args.gate == "quota":
        report = gate_quota(read_personas(args.personas), read_json(args.quota))
    else:
        report = gate_compare([read_json(p) for p in args.scores])
    return emit(report, getattr(args, "report", None), args.strict)


if __name__ == "__main__":
    sys.exit(main())
