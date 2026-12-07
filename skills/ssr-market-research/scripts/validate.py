#!/usr/bin/env python3
"""One gate for the plan and the archive's mechanical constraints.

The agent writes plan.json / questions.json / quota.json. This script never
drafts them and never "fixes" them: it only refuses the ones that are provably
broken. There is no separate frame.json — who/where/which-decision live inside
plan.json, so a study has exactly one contract.

    validate.py plan      four-question self-check + persona/question coverage
    validate.py quota     composition vs quota (percent-point deviations)
    validate.py compare   are two score files comparable?
    validate.py triage    can AI answer each question at all (four states + veto codes)
    validate.py anchors   does the ruler contain the measured thing, and does it run one way
    validate.py interview guide contract + interviewer lint + transcript hash chain

Everything reported here is deterministic: string membership, proportions,
term coverage. It cannot judge whether a criterion really supports the
decision, or whether an income is plausible in that city. That judgement stays
with the agent and goes into plan.json's self_check.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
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
ANSWER_MODES = ("deliberate", "affective", "herd", "habit", "constrained",
                "perfunctory", "refusing")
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


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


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
                              "按 plan 示例给出七种占比，至少留 20–35% 给非理性。"))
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
    if modes.get("refusing", 0) > 0.20:
        # 拒答是"这个人不提供数据"，不是"这个人数据难听"。占比过高时，
        # 分母还是 30 人、可用回答可能只剩 20 条，却没人会去扣——和敷衍同一类风险。
        warnings.append(issue("too_much_refusing", "warning", "answers.modes",
                              f"拒答占比 {modes['refusing']:.0%}，有效样本会被它吃掉一块。",
                              "降到 5–10%；拒答要留，但不能靠它当主流。"))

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

def gate_compare(scores: List[Dict[str, Any]],
                 personas: Optional[List[str]] = None,
                 questions: Optional[List[str]] = None) -> Dict[str, Any]:
    errors: List[Dict[str, str]] = []
    for key, code in (("scale", "scale_mismatch"),
                      ("is_true_ssr", "backend_mismatch"),
                      ("embedding_model", "embedding_mismatch")):
        values = {str(s.get(key, "")) for s in scores}
        if len(values) > 1:
            errors.append(issue(code, "error", key,
                                f"不同版本用了不同的 {key}：{'、'.join(sorted(values))}。",
                                "用同一套设置重算所有版本。"))

    # 人设库与问题清单必须是同一份。比 sha256 而不是比行数：改一个人设的年龄，
    # 行数不变，但两波已经不是同一批人了，分数差里就混进了人员变化。
    for flag, files, code, label in (("personas", personas, "personas_mismatch", "人设库"),
                                     ("questions", questions, "questions_mismatch", "问题清单")):
        if not files:
            continue
        if len(files) != len(scores):
            raise SystemExit(f"--{flag} needs one file per --scores entry "
                             f"({len(files)} vs {len(scores)})")
        hashes = []
        for path in files:
            try:
                hashes.append(sha256_of(Path(path)))
            except OSError as exc:
                raise SystemExit(f"cannot read {path}: {exc}")
        if len(set(hashes)) > 1:
            errors.append(issue(code, "error", flag,
                                f"{label}不一致：{len(set(hashes))} 个不同版本，"
                                "跨版本比较混进了人员/问法变化。",
                                "用同一份文件重跑所有版本（study 的做法是一个 study 共用一份）。"))
    return pack(errors, [], "compare", {"n_files": len(scores)})


# ---------------------------------------------------------------------------
# gate: triage（题级可模拟性）
# ---------------------------------------------------------------------------

SIMULATABILITY = ("可模拟", "需校准", "不可模拟", "结构性禁区")

# 否决码不看总分，命中即判禁区。这一组是本项目的，不是拟衡原文的照抄：
# 每条都对应一次真实会出错的情形。
VETO_CODES: Dict[str, str] = {
    "V1_真实经历": "问「当时为什么买/没买」，需要真实发生过的经历，合成回答只能编。",
    "V2_未来具体值": "问具体的未来时间点或金额点数，模型会给一个像真的假数字。",
    "V3_内部信息": "问竞品内部定价/渠道政策/未公开规划，受访者不可能知道。",
    "V4_敏感属性": "要求推断或暴露健康、宗教、性取向等敏感属性。",
    "V5_语料空白": "目标人群或品类在公开语料里几乎不存在，模型无据可依。",
    "V6_合规风险": "涉及医疗、法务、金融建议等需要持证判断的内容。",
}


def gate_triage(questions: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Every question must declare whether AI can answer it at all.

    Mechanical on purpose: it checks that the judgement was made and is
    internally consistent, not whether the judgement is right.
    """
    errors: List[Dict[str, str]] = []
    warnings: List[Dict[str, str]] = []
    if not isinstance(questions, dict):
        return pack([issue("questions_missing", "error", "questions",
                           "缺少问题清单，无法分诊。", "先写 questions.json。")], [], "triage", {})
    items = questions.get("questions") or questions.get("core") or []
    if not isinstance(items, list) or not items:
        return pack([issue("questions_empty", "error", "questions",
                           "问题清单为空。", "至少写 1 道题。")], [], "triage", {})

    counts = {state: 0 for state in SIMULATABILITY}
    to_human: List[str] = []
    for idx, item in enumerate(items):
        if isinstance(item, str):
            qid, state, text = f"q{idx + 1}", "", item
        elif isinstance(item, dict):
            qid = str(item.get("qid") or f"q{idx + 1}")
            state = str(item.get("simulatability") or "").strip()
            text = str(item.get("text") or "")
        else:
            errors.append(issue("question_not_object", "error", f"questions[{idx}]",
                                "题目既不是字符串也不是对象。", "改成 {qid,text,simulatability}。"))
            continue
        where = f"questions/{qid}"
        if not text.strip():
            errors.append(issue("empty_question", "error", where, "题干为空。", "补题干。"))
        if not state:
            errors.append(issue("simulatability_missing", "error", where,
                                f"「{text[:20]}」没有标注可模拟性。",
                                "四态之一：" + " / ".join(SIMULATABILITY)))
            continue
        if state not in SIMULATABILITY:
            errors.append(issue("simulatability_invalid", "error", where,
                                f"未知状态「{state}」。", "只允许：" + " / ".join(SIMULATABILITY)))
            continue
        counts[state] += 1
        veto = []
        if isinstance(item, dict):
            raw = item.get("veto") or []
            veto = [str(v) for v in (raw if isinstance(raw, list) else [raw]) if str(v).strip()]
        unknown = [v for v in veto if v not in VETO_CODES]
        if unknown:
            errors.append(issue("veto_code_unknown", "error", where,
                                f"未知否决码：{'、'.join(unknown)}。",
                                "只用已登记的：" + " / ".join(VETO_CODES)))
        if state == "结构性禁区":
            if not veto:
                errors.append(issue("veto_code_missing", "error", where,
                                    "判为结构性禁区却没有写否决码。", "补 veto 字段。"))
            else:
                errors.append(issue("structural_veto", "error", where,
                                    "本题命中否决项（" + "、".join(veto) + "），整份问卷不能只交给 AI。",
                                    "把这题转真人，或删掉它。"))
            to_human.append(qid)
        elif veto:
            errors.append(issue("veto_state_mismatch", "error", where,
                                "写了否决码却没判禁区。", "状态改结构性禁区，或删掉否决码。"))
        if state == "不可模拟":
            to_human.append(qid)
        if state in ("可模拟", "需校准") and isinstance(item, dict) \
                and not str(item.get("evidence") or "").strip():
            warnings.append(issue("triage_without_evidence", "warning", where,
                                  "没写判定依据（语料密度/问题结构/后果）。",
                                  "补一句 evidence，报告要引用它。"))

    coverage = {
        "n_questions": len(items),
        "by_state": counts,
        "to_human": to_human,
        "simulatable_share": round(counts["可模拟"] / len(items), 4),
    }
    if counts["结构性禁区"]:
        warnings.append(issue("blocked_by_veto", "warning", "triage",
                              "存在结构性禁区题，本次只能对剩余题目出合成结论。",
                              "报告须逐题列出去向。"))
    if counts["不可模拟"]:
        warnings.append(issue("unmodellable_present", "warning", "triage",
                              f"{counts['不可模拟']} 道题不可模拟，须转真人。",
                              "不要用合成答案填空。"))
    report = pack(errors, warnings, "triage", coverage)
    report["veto_codes"] = VETO_CODES
    report["states"] = list(SIMULATABILITY)
    return report


# ---------------------------------------------------------------------------
# gate: anchors（锚定句体检）
# ---------------------------------------------------------------------------

ANCHOR_FORBIDDEN = ("价格", "价钱", "单价", "总价", "报价", "定价", "售价", "涨价", "降价",
                    "特价", "性价比", "便宜", "贵", "预算", "划算", "折扣", "优惠", "品牌")
# 光靠字面词不够："1400 元" 写成 "一千四" 或 "¥1400" 一样是被测物进了尺子。
ANCHOR_FORBIDDEN_PATTERNS = (r"\d\s*元", r"[¥￥$]", r"\d+\s*(?:块|万|千)")
ANCHOR_MAX_CHARS = 40
MIDPOINT_INTENSIFIERS = ("非常", "极其", "完全", "绝对", "一定", "毫不", "丝毫不", "强烈")


def _intensifiers_in(text: str) -> List[str]:
    """Intensifiers that actually intensify, i.e. not negated by a preceding 不/没.

    "不一定" is a hedge, not an intensity marker — a perfectly good midpoint.
    A plain substring test flagged it as `midpoint_not_neutral`, so the gate
    rejected the most natural neutral wording.
    """
    hits: List[str] = []
    for word in MIDPOINT_INTENSIFIERS:
        start = text.find(word)
        while start >= 0:
            if start == 0 or text[start - 1] not in "不没别":
                hits.append(word)
                break
            start = text.find(word, start + 1)
    return hits

# 单调性词梯：0 = 最不接受 … 4 = 最能接受。按句中**最早出现**的标记判档
# （中文的情态词在前：我/大概/说不好/完全），同位置取最长，避免 "说不好能不能接受"
# 被后面的 "能接受" 抢走。
TIER_MARKERS: Tuple[Tuple[int, Tuple[str, ...]], ...] = (
    (4, ("毫不犹豫", "非常公道", "完全公道", "明显更好", "好得多", "很乐意", "完全能接受",
         "完全接受", "肯定会", "一定选", "直接选", "主动向", "主动推荐", "毫不犹豫地")),
    (3, ("大概能接受", "应该能接受", "比较公道", "倾向于选", "倾向于接受", "略好", "好一些",
         "可以接受", "愿意", "推荐")),
    (2, ("说不好", "拿不定", "看情况", "再想一想", "也就", "算中等", "中等", "不一定",
         "差不多", "如实说")),
    (1, ("不太", "有点不", "略差", "差一些", "大概不会", "倾向于放弃", "不会主动", "不会主",
         "不会接受", "不会考虑")),
    (0, ("完全不能", "完全不接受", "完全接受不了", "不能接受", "绝不能", "根本不会",
         "肯定不会", "绝对不会", "直接放弃", "明显更差", "差得多", "明显不公平",
         "非常不公平", "别选", "不会为")),
)


def anchor_tier(sentence: str) -> Optional[int]:
    """Ordinal tier 0-4 of one anchor sentence, or None if unreadable.

    This is a *wording* check, not a semantic one: it reads the degree words a
    human wrote, and says "I cannot read the direction" when there are none.
    That limit is reported, never papered over.
    """
    text = str(sentence or "")
    best: Optional[Tuple[int, int, int]] = None   # (start, -len, tier)
    for tier, markers in TIER_MARKERS:
        for marker in markers:
            start = text.find(marker)
            if start < 0:
                continue
            key = (start, -len(marker), tier)
            if best is None or key[:2] < best[:2]:
                best = key
    return None if best is None else best[2]


def _bigrams(text: str) -> set:
    text = "".join(str(text or "").split())
    return {text[i:i + 2] for i in range(len(text) - 1)}


def _cosine(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / (len(a) ** 0.5 * len(b) ** 0.5)


def anchor_monotonicity(sentences: List[str]) -> Dict[str, Any]:
    """Two independent signals on the same five sentences.

    direction : the degree-word ladder must read strictly 0->4 (or it is
                reversed, or unreadable, or scrambled).
    banding   : adjacent anchors must share more surface than distant ones —
                if every pair looks equally similar, the five sentences are not
                one axis with five stops. Character-bigram overlap is a weak
                proxy, so this only ever warns.
    """
    tiers = [anchor_tier(s) for s in sentences]
    readable = all(t is not None for t in tiers)
    increasing = readable and all(tiers[i] < tiers[i + 1] for i in range(4))  # type: ignore[operator]
    decreasing = readable and all(tiers[i] > tiers[i + 1] for i in range(4))  # type: ignore[operator]

    sims = [[_cosine(_bigrams(a), _bigrams(b)) for b in sentences] for a in sentences]
    adjacent = [sims[i][i + 1] for i in range(4)]
    distant = [sims[i][i + 2] for i in range(3)] + [sims[0][4]]
    adj_mean = round(sum(adjacent) / len(adjacent), 4) if adjacent else None
    far_mean = round(sum(distant) / len(distant), 4) if distant else None
    banded = None if adj_mean is None or far_mean is None else bool(adj_mean > far_mean)

    if decreasing:
        verdict, detail = "reversed", "词梯 5→1：这组尺子方向反了，分数会整体倒挂。"
    elif increasing:
        verdict, detail = "ok", "词梯 1→5 单调。"
    elif readable:
        verdict, detail = "unordered", "词梯不是单调序列：五句不在同一根轴上。"
    else:
        verdict, detail = "direction_unreadable", "读不出版本方向（没有可识别的程度词）。"
    return {
        "verdict": verdict, "detail": detail, "tiers": tiers,
        "readable": readable, "banded": banded,
        "adjacent_similarity": adj_mean, "distant_similarity": far_mean,
        "method": "degree_ladder + char_bigram_banding",
    }


def gate_anchors(obj: Any, forbid: Optional[List[str]] = None) -> Dict[str, Any]:
    """Lint an anchor set: the ruler must not contain what it measures, and it
    must run one way.
    """
    forbid_terms = list(ANCHOR_FORBIDDEN if forbid is None else forbid)
    errors: List[Dict[str, str]] = []
    warnings: List[Dict[str, str]] = []
    if not isinstance(obj, dict):
        return pack([issue("anchors_not_object", "error", "anchors",
                           "锚定文件必须是对象（含 sets）。", "改成 {\"scale_label\":…,\"sets\":{…}}。")],
                    [], "anchors", {})
    sets = obj.get("sets")
    if not isinstance(sets, dict) or len(sets) < 4:
        errors.append(issue("too_few_sets", "error", "sets",
                            f"只有 {len(sets) if isinstance(sets, dict) else 0} 组锚定，SSR 至少要 4 组。",
                            "补到 4 组以上，每组 5 档。"))
        sets = sets if isinstance(sets, dict) else {}
    monotone_sets: Dict[str, Any] = {}
    for set_id, sentences in sets.items():
        where = f"sets/{set_id}"
        if not isinstance(sentences, list) or len(sentences) != 5:
            errors.append(issue("set_size", "error", where,
                                "每组的档位数不是 5。", "补齐 5 档。"))
            continue
        if len({s.strip() for s in sentences if isinstance(s, str)}) < 5:
            errors.append(issue("set_duplicates", "error", where,
                                "组内有重复档位，重复档无法区分相邻等级。", "改成 5 句不同的表述。"))
        for point, sentence in enumerate(sentences, start=1):
            text = str(sentence or "")
            if not text.strip():
                errors.append(issue("empty_anchor", "error", f"{where}/{point}",
                                    "空档位。", "补一句。")); continue
            hit = [t for t in forbid_terms if t and t in text]
            hit += [p for p in ANCHOR_FORBIDDEN_PATTERNS if re.search(p, text)]
            if hit:
                errors.append(issue("anchor_mentions_measured", "error", f"{where}/{point}",
                                    f"锚定句含被测词「{'、'.join(hit)}」：{text}",
                                    "换成与品类无关、不含价格/品牌的表述。"))
            if len(text) > ANCHOR_MAX_CHARS:
                warnings.append(issue("anchor_too_long", "warning", f"{where}/{point}",
                                      f"锚定句 {len(text)} 字，偏长，不像口语。", "压到 20 字内。"))
            if point == 3:
                strong = _intensifiers_in(text)
                if strong:
                    errors.append(issue("midpoint_not_neutral", "error", f"{where}/{point}",
                                        f"中点含强度词「{'、'.join(strong)}」：{text}",
                                        "中点要真中性，否则 1-5 的刻度不对称。"))
        mono = anchor_monotonicity([str(s or "") for s in sentences])
        monotone_sets[set_id] = mono
        if mono["verdict"] == "reversed":
            errors.append(issue("anchor_reversed", "error", where,
                                f"{mono['detail']}词梯读作 {mono['tiers']}",
                                "把这一组五句倒过来写（第 1 档必须是最不能接受那一句）。"))
        elif mono["verdict"] == "unordered":
            errors.append(issue("anchor_unordered", "error", where,
                                f"{mono['detail']}词梯读作 {mono['tiers']}",
                                "同一组只能沿一根轴走：轻→重、否→肯，不要中途换维度。"))
        elif mono["verdict"] == "direction_unreadable":
            warnings.append(issue("anchor_direction_unreadable", "warning", where,
                                  "五句里没有可识别的程度词，方向只能靠人判。",
                                  "改成带明确程度词的表述（完全不/大概不/说不好/大概/非常），"
                                  "或改用镜像测试人工确认。"))
        elif mono["adjacent_similarity"] is not None and mono["adjacent_similarity"] < 0.2:
            warnings.append(issue("anchor_band_flat", "warning", where,
                                  f"相邻两档字面几乎不重合（{mono['adjacent_similarity']}），"
                                  "五句可能不是在写同一个构念。",
                                  "用同一句式只改程度词，读完确认像同一个人在回答同一件事。"))
        if mono["tiers"] and None not in mono["tiers"] and \
                len(set(mono["tiers"])) < 5:
            warnings.append(issue("anchor_tier_collision", "warning", where,
                                  f"两档读成了同一个强度 {mono['tiers']}，相邻档可能分不开。",
                                  "换一组程度词，让五档各有其词。"))
    report = pack(errors, warnings, "anchors",
                  {"n_sets": len(sets), "forbidden_terms": forbid_terms,
                   "monotonicity": "checked" if monotone_sets else "no_sets",
                   "monotonicity_by_set": {k: v["verdict"] for k, v in monotone_sets.items()}})
    report["monotonicity"] = monotone_sets
    report["note"] = ("单调性用两路弱信号查：程度词梯（能判方向、能判倒挂）+ 字面梯度（只做提示）。"
                      "两路都读不出来的组会明确标 direction_unreadable，"
                      "脚本不假装它查过语义强度：刻度是否等距、锚定句是否真的被同一个人读成 1-5，"
                      "要靠真人镜像测试。")
    return report


# ---------------------------------------------------------------------------
# gate: interview — 提纲契约 + 主持人行为 lint
#
# 这一关只做机械判据：字符串命中、计数、枚举、前缀映射、哈希链。判"该不该
# 追问""这句话共情不共情"不在这里——外部那套五项二元标准里有两项必须人读，
# 脚本不假装能查（见 docs/ARCHITECTURE_PLAN.md §12.3 的「明确不做」）。
# ---------------------------------------------------------------------------

# 「X得对不对」是宾语从句（问怎么判断做得是否正确），不是求确认的诱导句。
# 不加 (?<!得)，「你怎么判断装得对不对？」会被判成诱导——实测 1/1 误报，
# 而这是中文里最正常的问法之一。真正该拦的是「这样挺好，对不对？」这种表态后求确认。
LEADING_PATTERN = re.compile(r"(?:是不是|(?<!得)对不对|你也觉得|难道不).{0,12}(?:吗|吧|？)")
PRAISE_TOKENS = ("很好", "太棒", "非常有意思", "说得对")
# 只数问号，不数「什么/哪/怎么」这类疑问词：任何一个 wh-问句都必然带疑问词
# 再加一个问号，按词表计数会把每一句正常提问都判成双管问题（实测 3/3 误报）。
# 问号个数是唯一不会被问句语法污染的机械信号。
QUESTION_MARKS = ("？", "?")
SPEAKERS = ("interviewer", "respondent")
KINDS = ("main", "probe")
PROBE_SUFFIX = re.compile(r"-p(\d+)$")
ECHO_MIN_CHARS = 12
TRANSCRIPT_NAME = re.compile(r"^(?P<pid>.+?)__w(?P<wave>\d+)\.jsonl$")


def _norm_text(text: str) -> str:
    """去标点与空白，只留字词。引语溯源与回声道都用它对齐。"""
    return re.sub(r"[\s\W_]+", "", str(text or ""), flags=re.UNICODE)


def _sha_line(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _resolve_ask_id(ask_id: str, qids: List[str]) -> Tuple[Optional[str], Optional[int]]:
    """把 ask_id 拆成 (qid, probe_level)。

    先按完整 qid 精确匹配，再试 `-p<k>` 后缀。顺序不能反：`assign_qids` 会在
    题号冲突时生成 `q1-2` 这种本身就带连字符的 qid，先剥后缀会把 `q1-2`
    误读成「q1 的第 2 层追问」。
    """
    if ask_id in qids:
        return ask_id, 0
    match = PROBE_SUFFIX.search(ask_id)
    if match:
        base = ask_id[:match.start()]
        if base in qids:
            return base, int(match.group(1))
    return None, None


def _guide_map(guide: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """qid -> 它所属的 topic 块。同一 qid 出现在两个 topic 里由调用方判错。"""
    out: Dict[str, Dict[str, Any]] = {}
    for topic in guide.get("topics") or []:
        for qid in topic.get("main_qids") or []:
            out.setdefault(str(qid), topic)
    return out


def _read_transcript(path: Path) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """读一份 transcript，返回 (每行对象, 结构性问题)。

    结构性问题（坏 JSON、prev 对不上、turn 不递增）在这里只记不计分，
    由调用方决定级别——validate 判阻断，collect 只用作派生失败的原因。

    哈希链有三种合法状态，不能混为一谈：
    - **未封存**：所有行都没有 `prev`。主持人按任务卡本来就不写 `prev`
      （LLM 算不出 sha256），封存是 `collect_interviews.py` 的事。此时链还
      不存在，查不了篡改，只记一条 `transcript_unsealed` 警告——把它判成
      阻断，等于规定"主持人必须手写哈希"，那条路必然走不通。
    - **已封存**：所有行都带 `prev`，逐行核对；对不上就是有人改过。
    - **封了一截又续写**：前缀自洽、尾部没有 `prev`。这是"访谈中途跑过一次
      collect、主持人接着往下说"，与 collect 的续写口径保持一致：只警告
      `transcript_unsealed_tail`，让下一次 collect 把尾部补进链。前缀对不上、
      或"有 prev/无 prev"交替出现，才是有人插行删行，判阻断。
    """
    rows: List[Dict[str, Any]] = []
    problems: List[Dict[str, str]] = []
    prev_hash = ""
    expected_turn = 1
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    parsed: List[Any] = []
    for raw in lines:
        try:
            parsed.append(json.loads(raw))
        except json.JSONDecodeError:
            parsed.append(None)          # 坏 JSON 下面按行报，这里只占位
    # 看键在不在，不看值：链首行的 prev 就是空串，按真值数会把它算成"没封存"。
    unsealed_at = [idx for idx, row in enumerate(parsed)
                   if not (isinstance(row, dict) and "prev" in row)]
    chain_upto = len(lines) if not unsealed_at else unsealed_at[0]
    if unsealed_at:
        interleaved = any(isinstance(row, dict) and "prev" in row
                          for row in parsed[chain_upto:])
        if chain_upto == 0:
            problems.append({
                "code": "transcript_unsealed", "severity": "warning",
                "where": f"{path.name}",
                "message": "整份没有 prev：尚未封存，链还不存在，篡改查不出来",
            })
        elif interleaved:
            problems.append({
                "code": "chain_broken",
                "where": f"{path.name}",
                "message": f"第 {chain_upto + 1} 行没有 prev，后面又有：封存后被插入或删改过",
            })
        else:
            problems.append({
                "code": "transcript_unsealed_tail", "severity": "warning",
                "where": f"{path.name}",
                "message": f"尾部 {len(lines) - chain_upto} 行还没封存（封了一截又续写）："
                           "跑 collect_interviews.py 会把它们接进链",
            })
    for lineno, raw in enumerate(lines, start=1):
        try:
            row = json.loads(raw)
        except json.JSONDecodeError as exc:
            problems.append({"code": "transcript_bad_json", "where": f"{path.name}:{lineno}",
                             "message": f"第 {lineno} 行不是合法 JSON：{exc}"})
            prev_hash = _sha_line(raw)
            continue
        if not isinstance(row, dict):
            problems.append({"code": "transcript_bad_json", "where": f"{path.name}:{lineno}",
                             "message": f"第 {lineno} 行不是对象"})
            prev_hash = _sha_line(raw)
            continue
        declared = str(row.get("prev") or "")
        if lineno <= chain_upto and declared != prev_hash:
            problems.append({"code": "chain_broken", "where": f"{path.name}:{lineno}",
                             "message": f"prev 与实际上一行哈希不符（声明 {declared[:12] or '空'}"
                                        f"，实际 {prev_hash[:12] or '空'}）"})
        turn = row.get("turn")
        if turn != expected_turn:
            problems.append({"code": "turn_not_monotonic", "where": f"{path.name}:{lineno}",
                             "message": f"turn 应为 {expected_turn}，实际 {turn!r}"})
        expected_turn = (turn if isinstance(turn, int) else expected_turn) + 1
        rows.append(row)
        prev_hash = _sha_line(raw)
    return rows, problems


def gate_interview(guide_raw: Any, questions_raw: Any, transcripts_dir: Optional[str],
                   questions_path: Optional[str] = None,
                   personas_path: Optional[str] = None,
                   min_answer_chars: int = 350) -> Dict[str, Any]:
    errors: List[Dict[str, str]] = []
    warnings: List[Dict[str, str]] = []

    if not isinstance(guide_raw, dict):
        errors.append(issue("guide_not_object", "error", "guide", "提纲不是 JSON 对象",
                            "按 templates/guide.json 写。"))
        return pack(errors, warnings, "interview")

    topics = guide_raw.get("topics")
    if not isinstance(topics, list) or not topics:
        errors.append(issue("guide_no_topics", "error", "guide.topics",
                            "提纲没有 topics", "至少一个 topic，否则没有可覆盖的问题。"))
        return pack(errors, warnings, "interview")

    question_items = (normalize_questions(questions_raw) or {}).get("questions") or []
    qids: List[str] = []
    for idx, item in enumerate(question_items, start=1):
        qid = str(item.get("qid") or f"q{idx}") if isinstance(item, dict) else f"q{idx}"
        qids.append(qid)

    # --- 提纲结构 ---------------------------------------------------------
    seen_topic_ids: set = set()
    qid_owner: Dict[str, str] = {}
    for topic in topics:
        if not isinstance(topic, dict):
            errors.append(issue("guide_topic_not_object", "error", "guide.topics",
                                "topics 里混了非对象", "每个 topic 必须是对象。"))
            continue
        tid = str(topic.get("topic_id") or "")
        where = f"guide/{tid or '?'}"
        if not tid:
            errors.append(issue("guide_topic_no_id", "error", where, "topic 没有 topic_id",
                                "给每个 topic 一个稳定 id（T1、T2…）。"))
        elif tid in seen_topic_ids:
            errors.append(issue("guide_topic_dup", "error", where, f"topic_id {tid} 重复",
                                "topic_id 必须唯一，否则 coverage 会互相覆盖。"))
        seen_topic_ids.add(tid)

        main_qids = topic.get("main_qids")
        if not isinstance(main_qids, list) or not main_qids:
            errors.append(issue("guide_topic_no_question", "error", where,
                                "topic 没有 main_qids", "每个 topic 至少挂一个问题。"))
        else:
            for qid in main_qids:
                qid = str(qid)
                if qid in qid_owner:
                    errors.append(issue(
                        "guide_qid_dup", "error", where,
                        f"问题 {qid} 同时挂在 topic {qid_owner[qid]} 与 {tid}",
                        "一个主问只能属于一个 topic，否则覆盖与跑题都判不准。"))
                else:
                    qid_owner[qid] = tid
                if qids and qid not in qids:
                    errors.append(issue(
                        "guide_qid_unknown", "error", where,
                        f"main_qids 里的 {qid} 不在 questions.json",
                        "提纲只能引用已存在的问题；改写题面就改 questions.json。"))
            if len({str(q) for q in main_qids}) != len(main_qids):
                errors.append(issue("guide_qid_dup", "error", where,
                                    "同一个 topic 内 main_qids 有重复",
                                    "删掉重复项。"))

        depth = topic.get("probe_depth_max", 0)
        if not isinstance(depth, int) or isinstance(depth, bool) or depth < 0:
            errors.append(issue("guide_depth_invalid", "error", where,
                                f"probe_depth_max 不是非负整数：{depth!r}",
                                "写 0（不追问）或正整数，决定每题的追问层数上限。"))

        off = topic.get("off_limits") or []
        if not isinstance(off, list) or any(not isinstance(x, str) for x in off):
            errors.append(issue("guide_off_limits_invalid", "error", where,
                                "off_limits 不是字符串数组",
                                "写 [] 或一串词；脚本只做词表命中，不做同义扩展。"))

    if qids:
        uncovered = [qid for qid in qids if qid not in qid_owner]
        if uncovered:
            errors.append(issue(
                "guide_qid_uncovered", "error", "guide",
                f"{len(uncovered)} 个问题没有挂进任何 topic：{'、'.join(uncovered[:6])}",
                "漏挂问题会让 coverage 显示 unasked，等于这题白问。"))

    global_off = guide_raw.get("global_off_limits") or []
    if not isinstance(global_off, list) or any(not isinstance(x, str) for x in global_off):
        errors.append(issue("guide_off_limits_invalid", "error", "guide.global_off_limits",
                            "global_off_limits 不是字符串数组", "写 [] 或一串词。"))

    # 题面动了、提纲没跟着动的典型症状：哈希对不上。
    declared = str(guide_raw.get("questions_sha256") or "").strip()
    if declared and questions_path:
        actual = f"sha256:{sha256_of(Path(questions_path))}"
        if declared.replace("sha256:", "") != actual.replace("sha256:", ""):
            errors.append(issue(
                "guide_questions_hash", "error", "guide.questions_sha256",
                f"提纲记的题面哈希与实际不符（声明 {declared[:20]}…，实际 {actual[:20]}…）",
                "改了 questions.json 就要重算 guide.json 的 questions_sha256。"))
    elif not declared and questions_path:
        warnings.append(issue("guide_questions_hash_missing", "warning", "guide.questions_sha256",
                              "提纲没写题面哈希，题面换了也看不出来",
                              "填 questions.json 的 sha256。"))

    topic_by_id = {str(t.get("topic_id") or ""): t for t in topics if isinstance(t, dict)}
    guide_qid_topic = _guide_map({"topics": topics})

    # --- transcript -------------------------------------------------------
    coverage_topics: Dict[str, Any] = {}
    for tid, topic in topic_by_id.items():
        coverage_topics[tid] = {"asked": False, "main_turns": 0, "probe_level_reached": 0,
                                "respondent_chars": 0, "refused": False, "turns": 0}

    chain_files: Dict[str, str] = {}
    n_turns = n_probes = n_asks = 0
    transcripts: List[Path] = []
    if transcripts_dir:
        root = Path(transcripts_dir)
        if not root.is_dir():
            errors.append(issue("transcript_dir_missing", "error", str(root),
                                "transcripts 目录不存在", "对话模式必须落盘 transcripts/<pid>__w<n>.jsonl。"))
        else:
            transcripts = sorted(root.glob("*.jsonl"))
            if not transcripts:
                errors.append(issue("transcript_missing", "error", str(root),
                                    "目录里没有 .jsonl", "每场访谈一个文件：<pid>__w<n>.jsonl。"))

    seen_pids: set = set()
    for path in transcripts:
        match = TRANSCRIPT_NAME.match(path.name)
        if not match:
            warnings.append(issue("transcript_name", "warning", path.name,
                                  "文件名不是 <pid>__w<n>.jsonl",
                                  "命名不规范会被当成未知人设，波次也记不住。"))
        pid = match.group("pid") if match else path.stem
        file_wave = int(match.group("wave")) if match else None
        seen_pids.add(pid)

        rows, structural = _read_transcript(path)
        for p in structural:
            bucket = warnings if p.get("severity") == "warning" else errors
            bucket.append(issue(
                p["code"], p.get("severity") or "error", p["where"], p["message"],
                "还没封存就跑 collect_interviews.py 封存；封存后 transcript 是只追加"
                "的事实记录：不要手改、不要删行、不要重排。"))

        prev_respondent: Optional[Dict[str, Any]] = None
        # 一次问与它对应的答共用同一个 ask_id，同一处违规会在两行上各命中一次。
        # 按 (code, ask_id) 去重：一个人只有一题超层，不该报成两条。
        seen_ask_issue: set = set()

        def ask_issue(code: str, where: str, ask_id: str,
                      message: str, fix: str) -> None:
            key = (code, ask_id)
            if key in seen_ask_issue:
                return
            seen_ask_issue.add(key)
            errors.append(issue(code, "error", where, message, fix))

        for row in rows:
            where = f"{path.name}:turn{row.get('turn')}"
            speaker = str(row.get("speaker") or "")
            kind = str(row.get("kind") or "")
            if speaker not in SPEAKERS:
                errors.append(issue("speaker_invalid", "error", where,
                                    f"speaker={speaker!r}", "只允许 interviewer / respondent。"))
            if kind not in KINDS:
                errors.append(issue("kind_invalid", "error", where,
                                    f"kind={kind!r}", "只允许 main / probe。"))
            wave = row.get("wave")
            if file_wave is not None and wave != file_wave:
                errors.append(issue("wave_mismatch", "error", where,
                                    f"行内 wave={wave!r} 与文件名的 {file_wave} 不一致",
                                    "一场访谈一个波次，混波会让前后测数据互相覆盖。"))

            ask_id = str(row.get("ask_id") or "")
            qid, level = _resolve_ask_id(ask_id, qids or list(guide_qid_topic))
            if qid is None:
                ask_issue("guide_drift", where, ask_id,
                          f"ask_id {ask_id!r} 映射不到任何问题",
                          "ask_id 只能是 <qid> 或 <qid>-p<k>；跑题追问不许进 transcript。")
                continue
            declared_level = row.get("probe_level")
            if declared_level != level:
                ask_issue("probe_level_mismatch", where, ask_id,
                          f"probe_level={declared_level!r} 与 ask_id 推出 {level} 不一致",
                          "层数由 ask_id 的后缀决定，不许另外声明。")
            if kind == "main" and level != 0:
                ask_issue("probe_level_mismatch", where, ask_id,
                          "kind=main 却带追问层数", "主问的 ask_id 就是 qid 本身。")
            if kind == "probe" and level == 0:
                ask_issue("probe_level_mismatch", where, ask_id,
                          "kind=probe 却没有 -p<k> 后缀", "追问必须是 <qid>-p<k>。")

            topic = guide_qid_topic.get(qid)
            if topic is None:
                ask_issue("guide_drift", where, ask_id,
                          f"问题 {qid} 不属于任何 topic", "提纲里没有这个问题。")
                continue
            tid = str(topic.get("topic_id") or "")
            declared_topic = row.get("topic_id")
            if declared_topic and str(declared_topic) != tid:
                ask_issue("topic_mismatch", where, ask_id,
                          f"行内 topic_id={declared_topic!r}，按提纲应为 {tid}",
                          "topic_id 由 qid 反查提纲得到，不要自填。")
            depth_max = topic.get("probe_depth_max", 0)
            if isinstance(depth_max, int) and level > depth_max:
                ask_issue("probe_overrun", where, ask_id,
                          f"第 {level} 层追问超过该 topic 的 probe_depth_max={depth_max}",
                          "追问层数上限写在提纲里，超了就停。")

            bucket = coverage_topics.get(tid)
            text = str(row.get("text") or "")
            if bucket is not None:
                bucket["turns"] += 1
                if speaker == "respondent":
                    bucket["asked"] = True
                    if row.get("refused") is True:
                        bucket["refused"] = True
                    else:
                        bucket["respondent_chars"] += len(_norm_text(text))
                    bucket["probe_level_reached"] = max(bucket["probe_level_reached"], level)
                else:
                    if kind == "main":
                        bucket["main_turns"] += 1

            if speaker == "respondent":
                prev_respondent = row
                n_turns += 1
                n_probes += 0 if kind == "main" else 1
            else:
                # n_turns 数行（与 coverage.totals.turns 同义），n_asks 数问答轮数
                # （与 --max-turns 预算同义）。差一倍，必须两个都报。
                n_asks += 1
                n_turns += 1
                probe_text = _norm_text(text)
                if LEADING_PATTERN.search(text):
                    errors.append(issue("leading_question", "error", where,
                                        f"诱导性提问：{text[:40]}",
                                        "改成开放式问法，不要先给出倾向。"))
                marks = sum(text.count(m) for m in QUESTION_MARKS)
                if marks >= 2:
                    warnings.append(issue("double_barreled", "warning", where,
                                          f"同一句里出现 {marks} 个问号，可能一次问了两件事",
                                          "拆成两句；这是计数，不是判断。"))
                hit = [t for t in PRAISE_TOKENS if t in text]
                if hit:
                    warnings.append(issue("praise_token", "warning", where,
                                          f"主持人用了评价词「{'、'.join(hit)}」",
                                          "赞美会抬高认同，改成中性复述。"))
                if prev_respondent is not None:
                    prior = _norm_text(prev_respondent.get("text"))
                    if len(prior) >= ECHO_MIN_CHARS and \
                            any(prior[i:i + ECHO_MIN_CHARS] in probe_text
                                for i in range(len(prior) - ECHO_MIN_CHARS + 1)):
                        warnings.append(issue("echo_back", "warning", where,
                                              f"复述了受访者上一轮 ≥{ECHO_MIN_CHARS} 字原文",
                                              "回声道会抬高认同，换成自己的话转述。"))
                limits = [str(w) for w in (topic.get("off_limits") or [])] + \
                         [str(w) for w in global_off]
                hit_off = [w for w in limits if w and w in text]
                if hit_off:
                    errors.append(issue("off_limit_probe", "error", where,
                                        f"问到禁区词「{'、'.join(hit_off)}」",
                                        "禁区写在提纲里，命中即阻断。"))

        # 长回答却不追问：只报事实，不判对错（也许这个人确实没得深挖）。
        for idx, row in enumerate(rows):
            if row.get("speaker") != "respondent" or row.get("refused") is True:
                continue
            if row.get("probe_level") not in (0, None):
                continue
            length = len(_norm_text(row.get("text")))
            if length < 2 * min_answer_chars:
                continue
            nxt = next((r for r in rows[idx + 1:] if r.get("speaker") == "interviewer"), None)
            # 后面没有主持人了 = 访谈到这里结束，不是"换题"。只有真的换了题才算漏追问。
            if nxt is not None and str(nxt.get("qid") or "") != str(row.get("qid") or ""):
                warnings.append(issue(
                    "probe_skipped_on_long_answer", "warning",
                    f"{path.name}:turn{row.get('turn')}",
                    f"回答 {length} 字（≥2×{min_answer_chars}）却没有一层追问就换题",
                    "要么补追问，要么在 coverage 里说明为什么不必追。"))

        chain_files[path.stem] = f"sha256:{hashlib.sha256(path.read_bytes()).hexdigest()}"

    if personas_path and transcripts_dir:
        known = {str(row.get("id") or "") for row in read_personas(personas_path)} - {""}
        if known:
            missing = sorted(known - seen_pids)
            if missing:
                errors.append(issue("transcript_missing_persona", "error",
                                    str(transcripts_dir),
                                    f"{len(missing)} 个人设没有 transcript：{'、'.join(missing[:6])}",
                                    "对话模式下每个人设都必须有一场访谈。"))
        extra = sorted(seen_pids - known)
        if extra:
            warnings.append(issue("transcript_unknown_persona", "warning", str(transcripts_dir),
                                  f"transcript 里的人设不在 personas.csv：{'、'.join(extra[:6])}",
                                  "典型是换了人设集却没清旧文件。"))

    reached = [t for t in coverage_topics.values() if t["asked"] and not t["refused"]]
    summary = {
        "n_topics": len(coverage_topics),
        "n_turns": n_turns,
        "n_asks": n_asks,
        "n_probes": n_probes,
        "n_transcripts": len(transcripts),
        "topics_asked": sum(1 for t in coverage_topics.values() if t["asked"]),
        # 这里量的是"问到没被拒"，不是"答够了"。coverage.json 里的 topics_covered
        # 是四态口径（含 thin），两个同名指标在 12 人归档上会一个报 6、一个报 0，
        # 看起来像脚本打架，其实是在量两件事。名字必须分开。
        "topics_reached": len(reached),
        "topics_refused": sum(1 for t in coverage_topics.values() if t["refused"]),
        "topics_unasked": [tid for tid, t in coverage_topics.items() if not t["asked"]],
        "by_topic": coverage_topics,
        "chain_files": chain_files,
        "note": "asked/refused 由 respondent turn 与 refused 标记机械推出；"
                "该不该追问、答得好不好仍归 Agent 抽检。",
    }
    if summary["topics_unasked"]:
        warnings.append(issue("topic_unasked", "warning", "coverage",
                              f"{len(summary['topics_unasked'])} 个 topic 没有任何回答："
                              + "、".join(summary["topics_unasked"][:6]),
                              "提纲里有就要问到，或明确记为 unasked 并在报告里交代。"))
    return pack(errors, warnings, "interview", summary)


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
    a.add_argument("--personas", nargs="+", help="One personas.csv per score file; sha256 must match")
    a.add_argument("--questions", nargs="+", help="One questions.json per score file; sha256 must match")
    a.add_argument("--report")
    a.add_argument("--strict", action="store_true")

    a = sub.add_parser("triage", help="question-level simulatability + veto codes")
    a.add_argument("--questions", required=True)
    a.add_argument("--report")
    a.add_argument("--strict", action="store_true")

    a = sub.add_parser("anchors", help="anchor-set lint (forbidden terms / size / midpoint)")
    a.add_argument("--file", required=True, help="JSON with {scale_label, sets:{id:[5 sentences]}}")
    a.add_argument("--forbid", help="Comma separated terms the anchors must not contain; "
                                    "default: " + ",".join(ANCHOR_FORBIDDEN))
    a.add_argument("--report")
    a.add_argument("--strict", action="store_true")

    a = sub.add_parser("interview", help="dialogue guide contract + interviewer behaviour lint")
    a.add_argument("--guide", required=True, help="01_brief/guide.json")
    a.add_argument("--questions", help="01_brief/questions.json (qid source + hash target)")
    a.add_argument("--transcripts", help="04_interviews/transcripts directory")
    a.add_argument("--personas", help="02_personas/personas.csv: everyone must have one interview")
    a.add_argument("--min-answer-chars", type=int, default=350,
                   help="Threshold for the probe_skipped_on_long_answer hint (2x this)")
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
    elif args.gate == "triage":
        report = gate_triage(normalize_questions(read_json(args.questions)))
    elif args.gate == "anchors":
        forbid = None if not args.forbid else [t.strip() for t in args.forbid.split(",") if t.strip()]
        report = gate_anchors(read_json(args.file), forbid)
    elif args.gate == "interview":
        report = gate_interview(
            read_json(args.guide),
            read_json(args.questions) if args.questions else None,
            args.transcripts,
            questions_path=args.questions,
            personas_path=args.personas,
            min_answer_chars=args.min_answer_chars,
        )
    else:
        report = gate_compare([read_json(p) for p in args.scores], args.personas, args.questions)
    return emit(report, getattr(args, "report", None), args.strict)


if __name__ == "__main__":
    sys.exit(main())
