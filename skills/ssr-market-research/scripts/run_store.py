#!/usr/bin/env python3
"""Research archive: create the folder layout, compute the facts, verify the pack.

    init     create the fixed folder layout + 00_meta/run.json
    analyze  personas + responses + scores -> 05_scores/summary.json
                                             + 06_analysis/segments.json
    verify   required-file check + INDEX.md + sha256 manifest + optional zip
    study    init / check — a study = N stimuli sharing ONE personas+questions set

What is deliberately NOT here
-----------------------------
No readable persona cards, transcript bundles or sources.csv. The raw JSON/CSV
already contain everything, and rewriting them is the agent's job when it
writes the qualitative analysis and report. This script only produces the
deterministic facts an LLM should not compute by hand (PMF, stability, group
means, hashes).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import shutil
import sys
import zipfile
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

# Same parser the plan self-check uses (validate.py): one definition of "what
# income does this persona actually have". Kept as an import rather than a
# second copy because a divergence here silently mis-buckets the whole segment
# table (e.g. "8000-12000元/月" is 9.6万–14.4万, not 8000万).
from validate import normalize_questions, parse_money

FOLDERS = [
    "00_meta", "01_brief", "02_personas", "03_research",
    "04_interviews", "04_interviews/tasks", "04_interviews/results",
    "04_interviews/transcripts",
    "05_scores", "06_analysis", "07_report", "99_logs",
]

REQUIRED = [
    ("运行参数", "00_meta/run.json"),
    ("研究简报", "01_brief/brief.md"),
    ("研究计划", "01_brief/plan.json"),
    ("计划自检报告", "01_brief/plan_check.json"),
    ("问题清单", "01_brief/questions.json"),
    ("人设库", "02_personas/personas.csv"),
    ("访谈回答", "04_interviews/responses.json"),
    ("汇总体检", "04_interviews/audit.json"),
    ("SSR 评分", "05_scores/scores.json"),
    ("统计摘要", "05_scores/summary.json"),
    ("质量抽检", "06_analysis/quality_review.md"),
    ("最终报告", "07_report/report.md"),
]

OPTIONAL = [
    ("逐人研究包", "03_research/research_pack.json"),
    ("问答矩阵", "04_interviews/qa_matrix.csv"),
    ("分群表", "06_analysis/segments.json"),
    ("定性分析", "06_analysis/qualitative.md"),
    ("追问摘录", "06_analysis/followups.md"),
    ("联合分组", "01_brief/joint_groups.json"),
    ("设计配额", "01_brief/quota.json"),
    ("提示词留档", "04_interviews/prompts.jsonl"),
    ("披露清单", "01_brief/disclosure.json"),
    ("人设来源", "02_personas/personas_meta.json"),
    # 对话模式（interview_mode=true）下这两项由 verify 单独强制，不在这里——
    # 旧档案没有它们，列进 OPTIONAL 才不会让它们冒充"必备"。
    ("访谈提纲", "01_brief/guide.json"),
    ("探测账本", "04_interviews/coverage.json"),
]

# 对话模式必须有、问卷模式不该有的东西。动态算，不往 REQUIRED 里塞——
# 否则所有归档 run 会在升级后被追溯性判死（硬线 1）。
DIALOGUE_REQUIRED = [
    ("访谈提纲", "01_brief/guide.json"),
    ("对话记录目录", "04_interviews/transcripts"),
    ("探测账本", "04_interviews/coverage.json"),
]


def required_entries(meta: Dict[str, Any]) -> List[Tuple[str, str]]:
    entries = list(REQUIRED)
    if meta.get("interview_mode") is True:
        entries.extend(DIALOGUE_REQUIRED)
    return entries

DEFAULT_DIMS = ["archetype", "age", "income", "role", "budget", "location"]


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def read_json(path: Path, default: Any = None) -> Any:
    """Read JSON, returning default when the file is missing or unreadable.

    Accepts str as well as Path: the CLI hands over argparse strings, and a
    Windows-side GBK file raises UnicodeDecodeError (a ValueError), not OSError.
    """
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def _num(value: Any) -> Optional[float]:
    """Float or None — JSON written by hand can carry strings or nulls."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def log(run_dir: Path, message: str) -> None:
    path = run_dir / "99_logs" / "run.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(f"{now_iso()} {message}\n")


def load_personas(run_dir: Path) -> Dict[str, Dict[str, str]]:
    path = run_dir / "02_personas" / "personas.csv"
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return {
            str(row.get("id") or f"p{i:03d}"): row
            for i, row in enumerate(csv.DictReader(f), start=1)
        }


def file_sha256(path: Path) -> Optional[str]:
    try:
        return sha256_of(path)
    except OSError:
        return None


def contract_fingerprint(run_dir: Path, scores: Dict[str, Any]) -> Dict[str, Any]:
    """The settings that must be byte-identical across all stimuli of a study.

    study check compares these; validate.py compare accepts the same hashes so a
    cross-stimulus table can be refused before any statistic is computed.
    """
    meta = read_json(run_dir / "00_meta" / "run.json", {}) or {}
    return {
        "personas_sha256": file_sha256(run_dir / "02_personas" / "personas.csv"),
        "questions_sha256": file_sha256(run_dir / "01_brief" / "questions.json"),
        "scale": scores.get("scale"),
        "anchor_set_id": meta.get("anchor_set_id") or scores.get("anchor_set_id") or "",
        # id 是人写的、可以写错；哈希是 scoring 算的，改一个字就变。
        "anchor_sha256": scores.get("anchor_sha256") or "",
        "embedding_model": scores.get("embedding_model"),
        "is_true_ssr": scores.get("is_true_ssr") is True,
    }


def age_group(age: Any) -> str:
    """Bucket an age cell that may read `35`, `35岁` or `35-40`.

    int("35岁") raises, and the old code answered "" — i.e. the persona quietly
    dropped out of every age segment. Take the first 1–3 digit number instead.
    """
    m = re.search(r"\d{1,3}", str(age or ""))
    if not m:
        return ""
    n = int(m.group(0))
    if n < 18:
        return ""
    if n < 30:
        return "18-29"
    if n < 45:
        return "30-44"
    if n < 60:
        return "45-59"
    return "60+"


def income_group(income: Any) -> str:
    """Annual-income bucket, using the same parse as the plan self-check."""
    pair = parse_money(income)
    if not pair:
        return ""
    n = pair[0]
    if n <= 0:
        return ""
    if n < 80000:
        return "低"
    if n < 150000:
        return "中"
    return "高"


def bucket_value(dim: str, persona: Dict[str, str]) -> str:
    if dim == "age":
        return age_group(persona.get("age"))
    if dim == "income":
        return income_group(persona.get("income"))
    return str(persona.get(dim) or "").strip()


def verdict_of(mean: Optional[float]) -> Optional[Dict[str, Any]]:
    """Heuristic banding for internal communication — NOT a general standard.

    The report template quotes this field instead of re-deriving it, so the
    banding lives in exactly one place.
    """
    if mean is None:
        return None
    if mean >= 4.0:
        band = "强信号"
    elif mean >= 3.5:
        band = "偏正面"
    elif mean >= 3.0:
        band = "中性偏弱"
    else:
        band = "弱信号"
    return {
        "band": band,
        "mean": round(mean, 4),
        "rule": ">=4.0 强信号 / >=3.5 偏正面 / >=3.0 中性偏弱 / <3.0 弱信号",
        "note": "工作流启发式分档，不是通用标准，也不代表真实市场表现。",
    }


PERSONA_GRADES = {
    "A": "真实个体记录：客户/会员真实名单或公开数据集里的真实记录，字段有据可查。",
    "B": "基于真实分布的构造：年龄/收入/家庭结构对齐公开统计或真实调研分布，个体是合成的。",
    "C": "纯合成：凭行业经验与常识撰写，没有外部分布依据。",
}
GRADE_UNKNOWN = "unknown"


def load_persona_meta(run_dir: Path) -> Dict[str, Any]:
    """Persona provenance sidecar: 02_personas/personas_meta.json.

    The CSV cannot carry its own provenance (a column repeated 30 times is not
    provenance), so the grade lives next to it. Absent or invalid → `unknown`,
    which the report must treat exactly like C: this batch of personas, not the
    population they were modelled on.
    """
    path = run_dir / "02_personas" / "personas_meta.json"
    obj = read_json(path, None)
    if not isinstance(obj, dict):
        obj = {}
    declared = str(obj.get("grade") or "").strip().upper()
    grade = declared if declared in PERSONA_GRADES else GRADE_UNKNOWN
    return {
        "present": bool(obj),
        "declared": declared,
        "grade": grade,
        "grade_label": PERSONA_GRADES.get(grade, "未声明，按 C 对待"),
        "basis": str(obj.get("basis") or ""),
        "n_personas": len(load_personas(run_dir)),
        "path": str(path),
    }


# 披露不是装饰：这六项缺任何一项，读者都无法判断这份报告该打几折。
DISCLOSURE_ELEMENTS = [
    ("synthetic", "合成受访者声明"),
    ("model", "驱动模型与版本"),
    ("persona_source", "人设来源等级"),
    ("questions_ref", "问题清单引用"),
    ("scale", "量表与锚定集"),
    ("calibration", "校准状态"),
]
REVIEWER_PLACEHOLDERS = {"", "-", "—", "待定", "tbd", "todo", "无", "n/a", "na", "我",
                         "agent", "ai", "someone", "xxx"}
CALIBRATION_STATES = ("measured", "assumed", "none")


def check_disclosure(run_dir: Path, meta: Dict[str, Any], scores: Dict[str, Any],
                     persona_meta: Dict[str, Any]) -> Dict[str, Any]:
    """Audit 01_brief/disclosure.json against the archive itself.

    Two jobs, both mechanical:
      1. all six elements present and non-empty, plus a named reviewer;
      2. the claims match the files — a `measured` calibration with no
         calibration.json, or a `synthetic: false` on an SSR run, is a lie the
         archive can catch on its own.
    """
    required = meta.get("disclosure_required") is True
    path = run_dir / "01_brief" / "disclosure.json"
    problems: List[str] = []
    result: Dict[str, Any] = {
        "required": required, "path": str(path), "status": "skipped",
        "problems": problems, "elements": {}, "cross_checks": {},
    }
    if not required:
        result["note"] = ("本档案建于披露关卡之前（run.json 没有 disclosure_required），"
                          "不强制披露；新档案会自动要求。")
        return result

    obj = read_json(path, None)
    if not isinstance(obj, dict):
        problems.append(
            "01_brief/disclosure.json is missing or not an object; "
            "copy templates/disclosure.json and fill the six elements + reviewer")
        result["status"] = "missing"
        return result

    result["status"] = "checked"
    for key, label in DISCLOSURE_ELEMENTS:
        value = obj.get(key)
        ok = value not in (None, "", [], {})
        if isinstance(value, dict):
            ok = any(v not in (None, "", [], {}) for v in value.values())
        result["elements"][key] = {"label": label, "present": bool(ok)}
        if not ok:
            problems.append(f"disclosure.json 缺「{label}」（{key}）")

    reviewer = obj.get("reviewer") if isinstance(obj.get("reviewer"), dict) else {}
    name = str(reviewer.get("name") or "").strip()
    result["reviewer"] = {"name": name, "role": str(reviewer.get("role") or ""),
                          "reviewed_at": str(reviewer.get("reviewed_at") or "")}
    if name.lower() in REVIEWER_PLACEHOLDERS:
        problems.append(
            "disclosure.json 的 reviewer.name 为空或占位（必须是真实复核人的名字，"
            "合成结果没有署名复核人不算完成披露）")

    # --- 交叉核对：声明必须和档案里的文件对得上 -------------------------
    checks: Dict[str, Any] = {}
    if scores:
        claimed = obj.get("synthetic")
        checks["synthetic"] = {"claimed": claimed, "actual": True}
        if claimed is not True:
            problems.append(
                "disclosure.json 声明 synthetic 不是 true；本流水线的回答全部由模型生成，"
                "把合成回答写成人访是披露造假")
        n_claim = _num((obj.get("persona_source") or {}).get("n_personas")
                       if isinstance(obj.get("persona_source"), dict) else None)
        if n_claim is not None and persona_meta["n_personas"] \
                and int(n_claim) != persona_meta["n_personas"]:
            problems.append(
                f"disclosure 写的人设数 {int(n_claim)} 与 personas.csv 的 "
                f"{persona_meta['n_personas']} 不符")
        scale_block = obj.get("scale") if isinstance(obj.get("scale"), dict) else {}
        want = str(scale_block.get("name") or "").strip()
        got = str(scores.get("scale") or "").strip()
        if want and got and want != got:
            problems.append(f"disclosure 的量表 {want} 与 scores.json 的 {got} 不符")
        want_anchor = str(scale_block.get("anchor_set_id") or "").strip()
        # run.json 的 id 是人手打的，常常是空的；评分时实际用的 id 在 scores.json。
        # 只比 run.json 会让「披露写 A、实跑用 B」在 run.json 为空时静默通过。
        got_anchor = str(meta.get("anchor_set_id")
                         or scores.get("anchor_set_id") or "").strip()
        if want_anchor and got_anchor and want_anchor != got_anchor:
            problems.append(
                f"disclosure 的锚定集 {want_anchor} 与实跑用的 {got_anchor} 不符")
        cal = obj.get("calibration") if isinstance(obj.get("calibration"), dict) else {}
        cal_status = str(cal.get("status") or "").strip().lower()
        checks["calibration"] = {"claimed": cal_status}
        if cal_status and cal_status not in CALIBRATION_STATES:
            problems.append(f"disclosure 的 calibration.status={cal_status!r}；"
                            f"只允许 {'/'.join(CALIBRATION_STATES)}")
        if cal_status == "measured":
            cal_path = run_dir / "09_calibration" / "calibration.json"
            cal_obj = read_json(cal_path, None)
            real = isinstance(cal_obj, dict) and \
                str(cal_obj.get("calibration_status") or "") == "measured"
            checks["calibration"]["file"] = str(cal_path)
            checks["calibration"]["actual"] = "measured" if real else "missing/assumed"
            if not real:
                problems.append(
                    "disclosure 声明已校准（measured），但 09_calibration/calibration.json "
                    "不存在或天花板仍是假设值；未校准就写未校准")

    grade_claim = obj.get("persona_source") if isinstance(obj.get("persona_source"), dict) else {}
    claimed_grade = str(grade_claim.get("grade") or "").strip().upper()
    if claimed_grade and persona_meta["present"]:
        checks["persona_grade"] = {"claimed": claimed_grade, "actual": persona_meta["grade"]}
        if claimed_grade != persona_meta["grade"]:
            problems.append(
                f"disclosure 的人设来源等级 {claimed_grade} 与 "
                f"personas_meta.json 的 {persona_meta['grade']} 不符")

    result["cross_checks"] = checks
    return result


# 「代表性」是合成调研里最容易被随手写下、也最贵的一句话。这些模式只拦
# 明确的主张；"不代表真实市场""不具有代表性"因为带了否定词，不会命中。
REPRESENTATIVENESS_PATTERNS = (
    r"(?<!不)具有代表性",
    r"(?<!不)具备代表性",
    r"(?<!不)代表(?:整体|全体|全国|中国|该人群|这类人群|这类消费者|目标人群)",
    r"(?<!不)普遍(?:如此|认为|接受|偏好)",
    r"(?<!不)典型(?:样本|消费者|用户|客户)",
)


def claims_representativeness(text: str) -> str:
    """Return the first phrase that claims representativeness, else ""."""
    for pattern in REPRESENTATIVENESS_PATTERNS:
        found = re.search(pattern, text or "")
        if found:
            return found.group(0)
    return ""


def cmd_init(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    for folder in FOLDERS:
        (run_dir / folder).mkdir(parents=True, exist_ok=True)

    if args.brief:
        shutil.copy2(args.brief, run_dir / "01_brief" / "brief.md")
    if args.personas:
        shutil.copy2(args.personas, run_dir / "02_personas" / "personas.csv")

    meta_path = run_dir / "00_meta" / "run.json"
    meta = read_json(meta_path, {}) or {}
    meta.update({
        "run_id": meta.get("run_id") or run_dir.name,
        "name": args.name or meta.get("name") or run_dir.name,
        "created_at": meta.get("created_at") or now_iso(),
        "research_type": args.research_type or meta.get("research_type") or "general",
        "scale": args.scale or meta.get("scale") or "purchase_intent",
        "price": args.price if args.price is not None else meta.get("price", ""),
        "replicates": args.replicates or meta.get("replicates") or 2,
    })
    if getattr(args, "anchor_set_id", ""):
        meta["anchor_set_id"] = args.anchor_set_id
    meta.setdefault("anchor_set_id", "")
    # 对话模式：一份提纲对应一场一场的访谈。guide_sha256 与 anchor_sha256 同类——
    # id 是人手打的，哈希是内容算出来的，改了提纲里的一个字就变。
    if getattr(args, "dialogue", False):
        meta["interview_mode"] = True
    else:
        meta.setdefault("interview_mode", False)
    guide_arg = getattr(args, "guide", "") or ""
    if guide_arg:
        guide_path = Path(guide_arg)
        if not guide_path.is_file():
            raise SystemExit(f"--guide not found: {guide_path}")
        meta["guide_sha256"] = f"sha256:{sha256_of(guide_path)}"
    meta.setdefault("guide_sha256", "")
    # 新档案自动开披露关卡；旧档案没有这个键，verify 就不按新标准要求它，
    # 这样「旧档案照样能 verify」这条设计目标还成立。
    meta.setdefault("disclosure_required", True)
    # 模型三关（附录 A 驱动模型列 / 主持人模型 / 扇出回执对账）用独立的开关，
    # 不复用 disclosure_required：披露关卡 2026-12-07 就有了，主持人模型登记是
    # 2026-12-08 才加的——这两天之间的对话档案有披露键但没有主持人键，若拿披露键
    # 当开关，它们会被追溯判死。新键只在本次改动之后建档时写入，旧档案没有它就
    # 整段跳过（同 disclosure_required 的处理方式）。
    meta.setdefault("model_gates_required", True)
    write_json(meta_path, meta)
    log(run_dir, f"init name={meta['name']} type={meta['research_type']} scale={meta['scale']}")
    print(json.dumps({"status": "ok", "run_dir": str(run_dir), "meta": str(meta_path)}, ensure_ascii=False))
    return 0


DEFAULT_RHO = 0.7          # 口径定值，见 docs/ARCHITECTURE_PLAN.md 第九节
RHO_MIN_REPLICATES = 3     # m < 3 时 ρ 估不稳，退化为假设值
RHO_MIN_CLUSTERS = 5
MIN_SEGMENT_PERSONAS = 30  # 单元格最小独立人设，低于此只作方向提示
MDD_Z = 1.96
# 分位自举的一致性依赖「簇足够多」。k 个簇的重抽，均值只落在有限个支撑点上：
# k=1 只有 1 个（区间宽度恒为 0），k=2 只有 3 个，k=4 也只有几十个。此时
# 分位区间的实际覆盖率远低于名义 95%，「整簇重抽」并不能把它修好。
# 少簇的常规近似修法是按 t(k-1,0.975)/z(0.975) 放大半宽（cluster-robust
# 文献里的通行做法）；k 到 10 才回到纯分位区间——与 compare_stimuli.py 的
# MIN_PERSONAS_FOR_RANK=10 对齐，两处门槛不要各说各话。
MIN_CLUSTERS_FOR_PERCENTILE = 10
T975 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365,
        8: 2.306, 9: 2.262, 10: 2.228, 11: 2.201, 12: 2.179, 13: 2.160,
        14: 2.145, 15: 2.131, 16: 2.120, 17: 2.110, 18: 2.101, 19: 2.093,
        20: 2.086, 21: 2.080, 22: 2.074, 23: 2.069, 24: 2.064, 25: 2.060,
        26: 2.056, 27: 2.052, 28: 2.048, 29: 2.045, 30: 2.042}


def critical_value(k: int) -> float:
    """Critical value for a 95% interval built on k clusters.

    z=1.96 only holds when the cluster count is large. Below 10 we use the
    t(k-1) value, which is what makes a 2-cluster interval honestly enormous
    instead of narrowly wrong.
    """
    if k >= MIN_CLUSTERS_FOR_PERCENTILE:
        return MDD_Z
    # k 个簇的自由度是 k-1；0 或负数在调用点已被拦掉，这里给最保守值兜底。
    return T975.get(k - 1, T975[1])
DEFAULT_BOOT = 2000        # 整簇重抽样，默认开启


def clusters_from(persona_scores: Dict[str, List[float]]) -> Dict[str, List[float]]:
    """Turn per-persona score lists into bootstrap clusters.

    Responses with no `meta.persona.id` are split into singleton clusters: if
    they were merged under one "?" cluster, every unassigned answer would look
    perfectly correlated within that cluster and n_eff would be inflated.
    """
    clusters: Dict[str, List[float]] = {}
    for pid, vals in persona_scores.items():
        if not vals:
            continue
        if pid == "?":
            for i, value in enumerate(vals):
                clusters[f"?{i}"] = [value]
        else:
            clusters[pid] = list(vals)
    return clusters


def estimate_rho(clusters: Dict[str, List[float]]) -> Optional[Dict[str, Any]]:
    """One-way random-effects estimate of the within-persona correlation.

    ρ is what makes the design effect bite: with m replicates per persona, the
    effective sample is n / (1 + (m-1)ρ), not n. Estimated only when every
    cluster has ≥ 3 replicates (m=2 estimates are too unstable to report) and
    there are ≥ 5 clusters; otherwise the caller falls back to DEFAULT_RHO.
    """
    k = len(clusters)
    sizes = [len(v) for v in clusters.values()]
    n = sum(sizes)
    if k < RHO_MIN_CLUSTERS or n - k < 1 or min(sizes) < RHO_MIN_REPLICATES:
        return None
    grand = sum(sum(v) for v in clusters.values()) / n
    ssb = sum(len(v) * (sum(v) / len(v) - grand) ** 2 for v in clusters.values())
    ssw = sum(sum((x - sum(v) / len(v)) ** 2 for x in v) for v in clusters.values())
    msb = ssb / (k - 1)
    msw = ssw / (n - k)
    m0 = (n - sum(len(v) ** 2 for v in clusters.values()) / n) / (k - 1)
    denom = msb + (m0 - 1) * msw
    if denom <= 0:
        return None
    rho = (msb - msw) / denom
    return {
        "rho": round(min(max(rho, 0.0), 0.99), 4),
        # 负的 ρ 在数学上可能（组内比随机更不像），但 deff 只对 ρ>=0 有定义；
        # 记下原值，读者才知道这个 0 是估出来的还是截断的。
        "rho_raw": round(rho, 4),
        "rho_clamped": bool(rho < 0 or rho > 0.99),
        "n_clusters": k,
        "n_responses": n,
        "m_bar": round(n / k, 4),
        "msb": round(msb, 4),
        "msw": round(msw, 4),
    }


def cluster_bootstrap_ci(clusters: Dict[str, List[float]], n_boot: int,
                         level: float = 0.95,
                         seed: int = 20261127) -> Optional[Dict[str, Any]]:
    """Percentile bootstrap over PERSONAS, not answers, plus n_eff and mdd.

    Resampling answers treats each replicate as independent evidence; it is not,
    so the interval comes out 1.5-2.5x too narrow. Resampling whole personas
    keeps each one's replicates together and is the unit the design effect is
    defined on. It still covers only persona-to-persona variation under this
    persona set — not real-population sampling error, not anchor error.

    n_boot is clamped to at least 200: below that the percentile tails are too
    sparse to index meaningfully.

    Few clusters is a different failure and is handled explicitly: k=1 returns
    no interval at all (`ci_method="no_ci"`), 2<=k<10 widens the bootstrap
    half-width by t(k-1)/z, and only k>=10 is reported as a plain percentile
    interval. Resampling cannot create between-cluster information that the
    design does not have.

    Zero between-persona variance is the third degenerate case: k identical
    values give a zero-width interval and mdd=0, which reads as "perfect
    precision" and lets any spread look detectable. It also gets `no_ci`.
    """
    if not clusters:
        return None
    try:
        n_boot = int(n_boot)
    except (TypeError, ValueError):
        return None
    if n_boot < 1:
        return None
    # Below 200 the percentile tails are too sparse to index meaningfully, so a
    # small-but-positive value is raised rather than rejected. Returning None
    # here would silently drop the interval (and crash callers that index it).
    n_boot = max(n_boot, 200)

    pids = sorted(clusters)
    k = len(pids)
    values = [x for pid in pids for x in clusters[pid]]
    n = len(values)
    if not n:
        return None
    mean = sum(values) / n
    sd = (sum((x - mean) ** 2 for x in values) / n) ** 0.5

    rho_info = estimate_rho(clusters)
    rho = rho_info["rho"] if rho_info else DEFAULT_RHO
    rho_source = "estimated" if rho_info else "assumed"
    m_bar = n / k if k else 1.0
    deff = 1 + (m_bar - 1) * rho
    n_eff = n / deff if deff > 0 else float(n)
    crit = critical_value(k)
    # crit·√2·SD/√n_eff: the smallest difference between two equally sized
    # cells that this design could detect. Below it, a ranking is noise.
    mdd = crit * (2 ** 0.5) * sd / (n_eff ** 0.5) if n_eff > 0 else None

    ci = None
    ci_raw = None
    ci_clamped = False
    if k == 1:
        # 一个簇：重抽每次都抽到它自己，分位区间退化成 [mean, mean]。那不是
        # "很准"，是"根本没估"。宁可没有区间，也不给一个假的精度。
        ci_method, ci_reason = "no_ci", "single_cluster"
    elif sd <= 0:
        # 所有人设得分完全一致：重抽每次回到同一批值，区间宽度恒为 0，mdd 也会
        # 变成 0——那等于宣称"任何极差都可检出"。这同样是假精度，而且比 k=1
        # 更危险（区间非空、mdd 非空，下游会当成"可以排序"）。零方差通常不是
        # 好消息，是评分退化或人设同质化的征兆，先查这个再谈区间。
        ci_method, ci_reason = "no_ci", "zero_variance"
        mdd = None
    else:
        import random as _random
        rng = _random.Random(seed)
        means = []
        for _ in range(n_boot):
            drawn = [pids[rng.randrange(k)] for _ in range(k)]
            total = 0.0
            count = 0
            for pid in drawn:
                vals = clusters[pid]
                total += sum(vals)
                count += len(vals)
            means.append(total / count)
        means.sort()
        last = len(means) - 1
        ci_raw = [means[int((1 - level) / 2 * last)],
                  means[int((1 + level) / 2 * last)]]
        if k >= MIN_CLUSTERS_FOR_PERCENTILE:
            ci_method, ci_reason = "bootstrap_percentile", ""
            ci = [round(ci_raw[0], 4), round(ci_raw[1], 4)]
        else:
            # 少簇时把半宽按 t(k-1)/z 放大。这一步不上报"更准"，只把区间拉回到
            # 覆盖率该有的量级：k=2 时会宽到接近整根 1–5 量表，这才是实话。
            ci_method, ci_reason = "bootstrap_t_widened", ""
            half = (ci_raw[1] - ci_raw[0]) / 2
            widened = [mean - half * crit / MDD_Z, mean + half * crit / MDD_Z]
            lo, hi = max(widened[0], 1.0), min(widened[1], 5.0)
            ci_clamped = (lo != widened[0]) or (hi != widened[1])
            ci = [round(lo, 4), round(hi, 4)]

    note = "按人设整簇重抽样；覆盖人设间变异，不含真人抽样误差与锚定误差。"
    if ci_reason == "single_cluster":
        note = ("只有 1 个簇（同一人设/联合组内部的重复回答）：重抽不产生簇间变异，"
                "区间无法估计，故不给 ci95。至少 2 个独立人设才有区间。")
    elif ci_reason == "zero_variance":
        note = ("所有人设得分完全相同（簇间方差为 0）：区间宽度恒为 0、mdd 也会是 0，"
                "两者都是假精度，故都不给。先查评分是否退化、人设是否同质化。")
    elif ci_method == "bootstrap_t_widened":
        note = (f"只有 {k} 个簇，纯分位区间偏窄，半宽已按 t({k - 1})/z 放大到名义 95%"
                f"（放大 {crit / MDD_Z:.2f} 倍）。区间仍只覆盖人设间变异，"
                "不含真人抽样误差与锚定误差。")

    return {
        "n": n,
        "n_clusters": k,
        "mean": round(mean, 4),
        "sd": round(sd, 4),
        "ci95": ci,
        "ci95_boot_only": [round(ci_raw[0], 4), round(ci_raw[1], 4)] if ci_raw else None,
        "ci_method": ci_method,
        "ci_reason": ci_reason,
        "ci_widen_factor": round(crit / MDD_Z, 4),
        "ci_clamped": ci_clamped,
        "n_boot": n_boot,
        "n_eff": round(n_eff, 2),
        "deff": round(deff, 4),
        "rho": rho,
        "rho_source": rho_source,
        "rho_detail": rho_info,
        "mdd": round(mdd, 4) if mdd is not None else None,
        "mdd_z": crit,
        "unit": "persona",
        "coverage": {"persona": "measured", "model": "not_covered", "anchor": "not_covered"},
        "note": note,
    }


def build_longitudinal(prev: Dict[str, Any], cur: Dict[str, Any],
                       against_path: str) -> Dict[str, Any]:
    """Score-shift table between two waves of the same study design.

    Same personas.csv + same questions + same scoring engine is the caller's
    contract (`validate.py compare` checks the settings); this only compares the
    numbers and flags obvious mismatches. The interpretive write-up (位移分析,
    who moved and why) is the agent's job — it must read both waves' answers.
    """
    warnings: List[str] = []
    p_all, c_all = prev.get("overall") or {}, cur.get("overall") or {}
    if p_all.get("scale") and c_all.get("scale") and p_all["scale"] != c_all["scale"]:
        warnings.append(f"两波量表不同（{p_all['scale']} vs {c_all['scale']}），位移不可解释。")
    if (p_all.get("is_true_ssr") is True) != (c_all.get("is_true_ssr") is True):
        warnings.append("两波评分内核不同（真 SSR vs fallback），位移不可比较。")
    if p_all.get("n_personas") and c_all.get("n_personas") \
            and p_all["n_personas"] != c_all["n_personas"]:
        warnings.append(
            f"两波人数不同（{p_all['n_personas']} vs {c_all['n_personas']}），"
            "位移里混进了样本变化，只能当参考。")

    p_mean, c_mean = _num(p_all.get("mean_score")), _num(c_all.get("mean_score"))
    overall: Dict[str, Any] = {
        "prev_mean": p_mean,
        "mean": c_mean,
        "delta": round(c_mean - p_mean, 4)
                 if p_mean is not None and c_mean is not None else None,
    }
    p_dist = {d.get("score"): d.get("probability") for d in prev.get("distribution") or []}
    c_dist = {d.get("score"): d.get("probability") for d in cur.get("distribution") or []}
    overall["distribution_shift"] = [
        {"score": s, "prev": p_dist.get(s), "now": c_dist.get(s),
         "delta": round(c_dist[s] - p_dist[s], 4)
                  if s in p_dist and s in c_dist and p_dist[s] is not None
                  and c_dist[s] is not None else None}
        for s in sorted(set(p_dist) | set(c_dist), key=lambda v: (v is None, v))
    ]

    segments: Dict[str, List[Dict[str, Any]]] = {}
    for dim, groups in (cur.get("segments") or {}).items():
        prev_map = {g.get("group"): g for g in (prev.get("segments") or {}).get(dim) or []}
        table = []
        for g in groups:
            pg = prev_map.get(g.get("group"))
            if not pg:
                continue
            prev_mean, cur_mean = _num(pg.get("mean")), _num(g.get("mean"))
            table.append({
                "group": g.get("group"),
                "prev_mean": prev_mean,
                "mean": cur_mean,
                "delta": round(cur_mean - prev_mean, 4)
                         if prev_mean is not None and cur_mean is not None else None,
                "prev_n": pg.get("n"),
                "n": g.get("n"),
            })
        if table:
            segments[dim] = table

    return {
        "against": against_path,
        "overall": overall,
        "segments": segments,
        "warnings": warnings,
        "note": "位移对比的是两波合成回答的分数，不是真人态度的因果变化；"
                "同批人设（同一 personas.csv）+ 同问法 + 同评分内核时才可解释。"
                "位移分析（谁变了、为什么变、谁没变）由 Agent 读两波原文撰写。",
    }


def cmd_analyze(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    scores = read_json(run_dir / "05_scores" / "scores.json")
    if not scores or not isinstance(scores.get("responses"), list):
        raise SystemExit(f"missing or invalid scores: {run_dir / '05_scores' / 'scores.json'}")
    rows = scores["responses"]
    if not rows:
        raise SystemExit("scores.json contains no scored responses")
    personas = load_personas(run_dir)
    persona_source = load_persona_meta(run_dir)
    # 模型异质性：personas.csv 带 model 列时自动追加一个 model 维度——走的是
    # 与其他维度完全相同的整簇重抽机制，不另造一套统计。这里只呈现计数事实。
    persona_models = {
        pid: str((p or {}).get("model") or "").strip()
        for pid, p in personas.items()
    }
    persona_models = {pid: m for pid, m in persona_models.items() if m}
    boot_n = int(getattr(args, "bootstrap", 0) or 0)

    persona_scores: Dict[str, List[float]] = defaultdict(list)
    persona_urls: Dict[str, set] = defaultdict(set)
    persona_meta: Dict[str, Dict[str, Any]] = {}
    dialogue_run = False
    # 逐题覆盖度：collect 在对话模式把 refused_qids 写进 responses.json，score_ssr
    # 又把它原样带进 scores.json[*].meta。这里只**呈现**，不改任何权重。
    coverage_known = False
    partial_rows: List[Dict[str, Any]] = []
    for idx, row in enumerate(rows):
        if not isinstance(row, dict):
            raise SystemExit(
                f"scores.json responses[{idx}] is not an object; re-run score_ssr.py")
        meta = row.get("meta") or {}
        persona = meta.get("persona") or {}
        pid = str(persona.get("id") or "?")
        if "refused_qids" in meta:
            coverage_known = True
            refused = [str(q) for q in (meta.get("refused_qids") or [])
                       if str(q).strip()]
            if refused:
                partial_rows.append({"persona_id": pid,
                                     "refused_qids": sorted(refused),
                                     "n_refused": len(refused)})
        raw_score = row.get("score")
        try:
            value = float(raw_score)
        except (TypeError, ValueError):
            raise SystemExit(
                f"scores.json responses[{idx}].score is missing or not numeric: {raw_score!r}")
        if not (0.0 <= value <= 5.0):
            raise SystemExit(
                f"scores.json responses[{idx}].score={value} is outside the 1-5 scale")
        persona_scores[pid].append(value)
        persona_meta[pid] = persona
        if meta.get("interview_mode"):
            dialogue_run = True
        for url in meta.get("research_urls") or []:
            if url:
                persona_urls[pid].add(url)

    # Stability: within-persona SD across replicates.
    sds = []
    for pid, vals in persona_scores.items():
        if len(vals) < 2:
            continue
        mean = sum(vals) / len(vals)
        sds.append((sum((v - mean) ** 2 for v in vals) / len(vals)) ** 0.5)
    if sds:
        mean_sd = sum(sds) / len(sds)
        stability = {
            "available": True,
            "n_grouped": len(sds),
            "mean_sd": round(mean_sd, 4),
            "low_sd_ratio": round(sum(1 for s in sds if s < 0.5) / len(sds), 4),
            "level": "较高" if mean_sd < 0.4 else ("中等" if mean_sd < 0.8 else "较低"),
        }
    else:
        stability = {"available": False, "note": "每人只有 1 轮回答，无法估计稳定性。"}

    dims = [d.strip() for d in (args.dims or "").split(",") if d.strip()] or DEFAULT_DIMS
    if persona_models and "model" not in dims:
        dims.append("model")
    segments: Dict[str, List[Dict[str, Any]]] = {}
    for dim in dims:
        # Keep the persona split, not just the flat values: the bootstrap must
        # resample whole personas or the group CI repeats the answer-level error.
        groups: Dict[str, Dict[str, List[float]]] = {}
        for pid, vals in persona_scores.items():
            persona = personas.get(pid) or {}
            value = bucket_value(dim, persona)
            if value:
                groups.setdefault(value, {})[pid] = list(vals)
        if len(groups) < 2:
            continue
        segments[dim] = []

        def _group_mean(members: Dict[str, List[float]]) -> float:
            flat = [x for v in members.values() for x in v]
            return sum(flat) / len(flat)

        for name, members in sorted(groups.items(), key=lambda kv: -_group_mean(kv[1])):
            flat = [x for v in members.values() for x in v]
            entry: Dict[str, Any] = {
                "group": name,
                "n": len(flat),
                "n_personas": len(members),
                "mean": round(sum(flat) / len(flat), 4),
                "min": round(min(flat), 4),
                "max": round(max(flat), 4),
                "small_sample": len(members) < MIN_SEGMENT_PERSONAS,
            }
            if boot_n:
                entry["uncertainty"] = cluster_bootstrap_ci(members, boot_n)
                # legacy key: older summaries/reports read segments[*].ci95.
                # ci_method/ci_reason 一并抬到同一层：报告要按分组判「有没有区间、
                # 为什么没有」，只嵌在 uncertainty 里会让人读到 ci95=None 却查不到原因。
                entry.update({k: (entry["uncertainty"] or {}).get(k)
                              for k in ("ci95", "ci_method", "ci_reason")})
            segments[dim].append(entry)

    filled_urls = [u for u in persona_urls.values() if u]
    all_urls = set().union(*filled_urls) if filled_urls else set()
    research = {
        "used": bool(filled_urls),
        "n_personas_with_material": len(filled_urls),
        "n_unique_urls": len(all_urls),
        "all_personas_distinct": len({frozenset(u) for u in filled_urls}) == len(filled_urls),
        "has_placeholder_material": any(
            any(h in url for h in ("example.invalid", "example.com", "example.org"))
            for url in all_urls
        ),
    }

    # 联合组单独归类，不静默丢出分群。判定：J* 前缀，或条目自带 members/joint
    # 标记——"不在 personas.csv"本身不足以说明它是联合组（可能只是 id 写错）。
    joint_groups: List[Dict[str, Any]] = []
    stray_ids: List[str] = []
    if personas:
        for pid in sorted(pid for pid in persona_scores
                          if pid not in personas and pid != "?"):
            persona = persona_meta.get(pid) or {}
            is_joint = (pid.upper().startswith("J") or bool(persona.get("members"))
                        or bool(persona.get("joint")))
            if not is_joint:
                stray_ids.append(pid)
                continue
            vals = persona_scores[pid]
            entry: Dict[str, Any] = {
                "id": pid,
                "members": [str(m) for m in persona.get("members") or []],
                "n": len(vals),
                "mean": round(sum(vals) / len(vals), 4),
                "is_joint_group": True,
            }
            if boot_n:
                # A joint group is one construct, so it contributes exactly one
                # cluster. Resampling then has nothing to resample: the interval
                # degenerates to a point, which is false precision rather than
                # evidence. cluster_bootstrap_ci returns ci95=None here.
                entry["uncertainty"] = cluster_bootstrap_ci({pid: list(vals)}, boot_n)
                entry.update({k: (entry["uncertainty"] or {}).get(k)
                              for k in ("ci95", "ci_method", "ci_reason")})
            joint_groups.append(entry)

    mean_value = scores.get("mean_score")
    try:
        mean_value = float(mean_value) if mean_value is not None else None
    except (TypeError, ValueError):
        mean_value = None
    overall = {
        "backend": scores.get("backend"),
        "is_true_ssr": scores.get("is_true_ssr") is True,
        "ssr_engine": scores.get("ssr_engine"),
        "embedding_model": scores.get("embedding_model"),
        "n_reference_sets": scores.get("n_reference_sets", 0),
        "scale": scores.get("scale"),
        "scale_label": scores.get("scale_label"),
        "n_responses": scores.get("n_responses", len(rows)),
        "n_personas": len(persona_scores),
        "mean_score": mean_value,
        "survey_pmf": scores.get("survey_pmf"),
        "likert": scores.get("likert", [1, 2, 3, 4, 5]),
        "verdict": verdict_of(mean_value),
    }
    likert = list(overall["likert"] or [])
    pmf = overall["survey_pmf"] or []
    warnings: List[str] = []
    # 复核发现的读数口径问题：只答了 4/6 题的人，response 仍会进 SSR 并与完整
    # 回答同权计入 overall。这里不重算任何分数——overall.mean_score 是 PMF 聚合
    # 口径，按组对逐行 score 求算术平均得到的数字与它不同定义、不可比，写出来
    # 只会制造第二个「同名不同义」。所以只把「谁、拒了哪几题」摆到台面上。
    coverage_split: Dict[str, Any] = {
        "available": coverage_known,
        "n_full": (len(rows) - len(partial_rows)) if coverage_known else None,
        "n_partial": len(partial_rows) if coverage_known else None,
        "partial": sorted(partial_rows, key=lambda d: d["persona_id"]),
        "note": (
            "只呈现逐题覆盖度，不改变评分：含拒答的 response 由未拒答题的原话拼成，"
            "仍与完整回答同权计入 overall.mean_score（PMF 聚合口径）。"
            "这里不给按组重算的均分——逐行算术平均与 PMF 口径不可比；"
            "如需分层比较，须按组重新聚合 PMF。"
            if coverage_known else
            "本归档未记录逐题覆盖度（问卷模式或旧版 collect 产物），"
            "无法区分完整回答与含拒答回答。"
        ),
    }
    if partial_rows:
        names = "、".join(
            f"{d['persona_id']}({d['n_refused']}题)"
            for d in coverage_split["partial"][:5])
        warnings.append(
            f"{len(partial_rows)} 份回答含拒答（{names}）：这些 response 只由未拒答题拼成，"
            "却仍与完整回答同权计入 overall.mean_score，总体读数会偏向愿意谈敏感题的人。"
            "清单见 summary.coverage_split；本摘要不提供与之不可比的分层均分。")
    if pmf and len(pmf) != len(likert):
        warnings.append(
            f"survey_pmf 有 {len(pmf)} 档、likert 有 {len(likert)} 档，分布按较短者截断；"
            "评分文件可能来自不同量表，先核对再用于结论。")
    distribution = [
        {"score": score, "probability": round(float(prob), 4)}
        for score, prob in zip(likert, pmf)
    ]
    if not overall["is_true_ssr"]:
        warnings.append("本次评分不是 SSR（词典近似），只能用于流程验证，不能用于结论。")
    if not stability["available"]:
        # 对话模式一班一波、一场一次，`--replicates` 本来就会被拒（见 run_survey.py）。
        # 在这里还劝人加 replicate，等于把人引到一个必然报错的参数上。
        warnings.append(
            "每人只有 1 轮回答，稳定性不可用；对话模式一班一波就是 1 轮，"
            "要更稳的区间就加人设或分波次（--wave），不要用 --replicates。"
            if dialogue_run else
            "每人只有 1 轮回答，稳定性不可用；建议 --replicates 2。")
    if research["used"] and not research["all_personas_distinct"]:
        warnings.append("存在人设拿到相同 URL 集合，资料差异化不足。")
    if research["has_placeholder_material"]:
        warnings.append("检测到 example.invalid 等占位来源，本次只能验证流程。")
    if any(group.get("small_sample") for table in segments.values() for group in table):
        warnings.append(
            f"存在少于 {MIN_SEGMENT_PERSONAS} 个独立人设的分组（按人设计，不按回答条数），"
            "只能作为方向提示。")
    if joint_groups:
        warnings.append(
            "存在 %d 个联合组（%s），分数已单列在 joint_groups，不并入人设分群。"
            % (len(joint_groups), ", ".join(g["id"] for g in joint_groups))
        )
    if not personas:
        warnings.append(
            "人设库缺失或为空：无法分群，也无法区分联合组，结果只在 overall 中统计。")
    if persona_source["grade"] in ("C", GRADE_UNKNOWN):
        warnings.append(
            f"人设来源等级 {persona_source['grade']}（{persona_source['grade_label']}）："
            "结论只能写「这 %d 个人设怎么看」，不得写「这类消费者怎么看」；"
            "n_eff 是这批人设内部的有效样本量，不是抽样下的有效样本量，"
            "不能换算成对真实人群成立的置信度。" % max(persona_source["n_personas"], 0))
    elif persona_source["grade"] == "B":
        warnings.append(
            "人设来源等级 B（分布对齐真实统计、个体是合成的）：可以写「按 XX 分布构造的"
            "人设样本」，不能写「随机抽样」或「具有代表性」。")
    if stray_ids:
        warnings.append(
            "%d 个 id 不在 personas.csv 且没有联合组标记（%s），已排除出分群与联合组统计。"
            % (len(stray_ids), ", ".join(stray_ids[:5])))
    if "?" in persona_scores:
        warnings.append("有回答缺少 meta.persona.id，无法归属到任何人设，只在 overall 中计入。")
    if not segments and personas:
        warnings.append("--dims 没有产出任何有效分组（列名拼错或取值全空？），分群结论不可用。")

    uncertainty: Optional[Dict[str, Any]] = None
    if boot_n:
        uncertainty = cluster_bootstrap_ci(clusters_from(persona_scores), boot_n)
        if uncertainty:
            warnings.append(
                "区间按人设整簇重抽样（n_eff 才是有效样本量，不要把调用次数当样本量）；"
                "两个分位差能不能排，先看 ci95 是否重叠、再看极差是否超过 mdd。"
            )
            if uncertainty["rho_source"] == "assumed":
                warnings.append(
                    f"ρ 未能由数据估计（需每人 ≥{RHO_MIN_REPLICATES} 轮），按 {DEFAULT_RHO} 假设，需核实。")
            if uncertainty["ci_method"] == "bootstrap_t_widened":
                warnings.append(
                    f"整体只有 {uncertainty['n_clusters']} 个独立人设：纯分位区间偏窄，"
                    f"已按 t({uncertainty['n_clusters'] - 1}) 放大半宽 "
                    f"{uncertainty['ci_widen_factor']:.2f} 倍；这个区间只能说明「不知道」，"
                    "不能用来宣称差异显著。")
            elif uncertainty["ci_method"] == "no_ci":
                if uncertainty.get("ci_reason") == "zero_variance":
                    warnings.append(
                        "所有人设得分完全相同（簇间方差为 0）：区间与 mdd 都无法估计，"
                        "本次既不给区间也不能排序。先查评分是否退化、人设是否同质化。")
                else:
                    warnings.append(
                        "只有 1 个独立人设：人设间变异无法估计，本次不给置信区间。")

    # 分群里的少簇情况单独提出来：一个组只有 1 个人设时，组均值就是一个人的
    # 均值，任何区间都是假的。
    thin_groups = [
        f"{dim}:{g['group']}({g.get('n_personas')})"
        for dim, table in segments.items() for g in table
        if (g.get("uncertainty") or {}).get("ci_reason") == "single_cluster"
    ]
    if thin_groups:
        warnings.append(
            "%d 个分组只有 1 个独立人设（%s），组均值等于一个人的均值，不给区间、"
            "不得用于任何组间比较。" % (len(thin_groups), ", ".join(thin_groups[:5])))
    flat_groups = [
        f"{dim}:{g['group']}({g.get('n_personas')})"
        for dim, table in segments.items() for g in table
        if (g.get("uncertainty") or {}).get("ci_reason") == "zero_variance"
    ]
    if flat_groups:
        warnings.append(
            "%d 个分组内所有人设得分完全一致（%s），这是评分退化或人设同质化的征兆，"
            "不是「高度一致」；这些组的区间与 mdd 都不成立。"
            % (len(flat_groups), ", ".join(flat_groups[:5])))
    widened = [
        f"{dim}:{g['group']}({g.get('n_personas')})"
        for dim, table in segments.items() for g in table
        if (g.get("uncertainty") or {}).get("ci_method") == "bootstrap_t_widened"
    ]
    if widened:
        warnings.append(
            "%d 个分组的人设数少于 %d（%s），区间已按 t 分布放大；"
            "这些组之间不要做「谁高谁低」的判断。"
            % (len(widened), MIN_CLUSTERS_FOR_PERCENTILE, ", ".join(widened[:5])))

    model_counts: Dict[str, int] = {}
    for m in persona_models.values():
        model_counts[m] = model_counts.get(m, 0) + 1
    if len(model_counts) > 1:
        warnings.append(
            f"本次回答由 {len(model_counts)} 个不同模型驱动（"
            + "、".join(f"{m}×{n}" for m, n in sorted(model_counts.items())) + "）："
            "分群差异必须对照 segments.model 判断是模型效应还是人设效应，"
            "报告必须写「模型异质性」一节。")

    summary = {
        "generated_at": now_iso(),
        "run_id": (read_json(run_dir / "00_meta" / "run.json", {}) or {}).get("run_id", run_dir.name),
        "overall": overall,
        "coverage_split": coverage_split,
        "distribution": distribution,
        "stability": stability,
        "uncertainty": uncertainty,
        # legacy view: older reports read summary["bootstrap"], and they only
        # know these four keys. Keep the shape, do not duplicate the whole block.
        "bootstrap": None if uncertainty is None else {
            "n": uncertainty["n"], "mean": uncertainty["mean"],
            "ci95": uncertainty["ci95"], "n_boot": uncertainty["n_boot"],
            "note": uncertainty["note"],
        },
        "contract": contract_fingerprint(run_dir, scores),
        "personas_source": {
            "grade": persona_source["grade"],
            "label": persona_source["grade_label"],
            "basis": persona_source["basis"],
            "declared": persona_source["declared"],
            "note": "A/B/C 是来源等级，不是质量分数；等级只在报告里约束措辞与推算范围。",
        },
        "research": research,
        "models": None if not model_counts else {
            "source": "personas.csv:model",
            "n_models": len(model_counts),
            "counts": model_counts,
        },
        "segments": segments,
        "joint_groups": joint_groups,
        "warnings": warnings,
    }
    longitudinal = None
    if getattr(args, "against", None):
        prev_summary = read_json(Path(args.against))
        if not prev_summary or not isinstance(prev_summary.get("overall"), dict):
            raise SystemExit(f"invalid previous summary: {args.against}")
        longitudinal = build_longitudinal(prev_summary, summary, str(args.against))
        for w in longitudinal.get("warnings", []):
            if w not in warnings:
                warnings.append(w)
    summary["longitudinal"] = longitudinal
    summary_path = run_dir / "05_scores" / "summary.json"
    write_json(summary_path, summary)
    write_json(run_dir / "06_analysis" / "segments.json", {"dimensions": segments})
    log(run_dir, f"analyze rows={len(rows)} dims={list(segments)}")
    print(json.dumps({
        "status": "ok",
        "summary": str(summary_path),
        "n_responses": overall["n_responses"],
        "n_personas": overall["n_personas"],
        "mean_score": overall["mean_score"],
        "stability": stability,
        "uncertainty": {
            "ci95": (uncertainty or {}).get("ci95"),
            "n_eff": (uncertainty or {}).get("n_eff"),
            "deff": (uncertainty or {}).get("deff"),
            "rho": (uncertainty or {}).get("rho"),
            "rho_source": (uncertainty or {}).get("rho_source"),
            "mdd": (uncertainty or {}).get("mdd"),
        },
        "segment_dims": list(segments),
        "joint_groups": len(joint_groups),
        "longitudinal": bool(longitudinal),
        "warnings": warnings,
    }, ensure_ascii=False))
    return 0


STUDY_FOLDERS = ["00_baseline", "runs", "08_compare", "09_calibration/cases"]

# 这四项是「同一次研究」的定义：任一不同，跨方案统计就不成立。
STUDY_CONTRACT = [
    ("personas_sha256", "人设库"),
    ("questions_sha256", "问题清单"),
    ("scale", "量表"),
    ("anchor_set_id", "锚定集"),
    ("anchor_sha256", "锚定集内容"),
    ("embedding_model", "嵌入模型"),
    ("is_true_ssr", "评分内核"),
    ("guide_sha256", "访谈提纲"),
    ("models_sha256", "模型分配"),
]


def cmd_study_init(args: argparse.Namespace) -> int:
    """Create the study envelope. run 目录结构不动，study 是外层。"""
    study_dir = Path(args.study_dir)
    for folder in STUDY_FOLDERS:
        (study_dir / folder).mkdir(parents=True, exist_ok=True)
    path = study_dir / "study.json"
    study = read_json(path, {}) or {}
    created = not study
    study.setdefault("study_id", args.study_id or study_dir.name)
    study.setdefault("created_at", now_iso())
    study.setdefault("shared", {})
    study.setdefault("stimuli", [])
    study.setdefault("baseline", {"design": "none", "ref": ""})
    study.setdefault("gates", {"triage": "", "calibration": ""})
    write_json(path, study)
    print(json.dumps({
        "status": "ok",
        "created": created,
        "study_dir": str(study_dir),
        "study": str(path),
        "next": "往 study.json 的 stimuli 里写 {id,label,brief,run_dir}，一档一个 run，再跑 study check",
    }, ensure_ascii=False))
    return 0


def cmd_study_check(args: argparse.Namespace) -> int:
    """Verify that every stimulus really shares one set of premises.

    This is where "these 10 price tiers belong to one study" stops being a
    sentence in the agent's head and becomes a checked object: one stimulus
    without a run directory fails, one edited persona fails.
    """
    study_dir = Path(args.study_dir)
    result = check_study(study_dir)
    out_path = Path(args.report) if args.report else study_dir / "08_compare" / "study_check.json"
    write_json(out_path, result)
    brief = {k: result[k] for k in
             ("status", "study_id", "n_stimuli", "problems", "backfilled_study_json")}
    brief["report"] = str(out_path)
    print(json.dumps(brief, ensure_ascii=False))
    if result["problems"] and args.strict:
        print("STUDY BLOCKED: " + " | ".join(result["problems"]), file=sys.stderr)
        return 2
    return 0


def check_study(study_dir: Path) -> Dict[str, Any]:
    study_path = study_dir / "study.json"
    study = read_json(study_path, None)
    if not isinstance(study, dict):
        raise SystemExit(f"study.json missing or not an object: {study_path}")

    problems: List[str] = []
    stimuli = study.get("stimuli")
    if not isinstance(stimuli, list) or not stimuli:
        stimuli = []
        problems.append("study.json 的 stimuli 为空：一次研究至少要有 1 个方案，"
                        "缺方案就没有跨方案统计的对象。")

    rows: List[Dict[str, Any]] = []
    seen_ids: set = set()
    seen_runs: set = set()
    for idx, stim in enumerate(stimuli):
        if not isinstance(stim, dict):
            problems.append(f"stimuli[{idx}] 不是对象")
            continue
        sid = str(stim.get("id") or "").strip()
        run_rel = str(stim.get("run_dir") or "").strip()
        entry: Dict[str, Any] = {"id": sid, "label": str(stim.get("label") or ""), "run_dir": run_rel}
        if not sid:
            problems.append(f"stimuli[{idx}] 缺少 id")
        elif sid in seen_ids:
            problems.append(f"stimulus id 重复：{sid}")
        seen_ids.add(sid)
        if not run_rel:
            problems.append(f"{sid or idx}: 缺少 run_dir")
            rows.append(entry)
            continue
        if run_rel in seen_runs:
            problems.append(f"{sid}: run_dir 与其他方案重复（{run_rel}），一个 run 只能属于一个方案")
        seen_runs.add(run_rel)
        run_dir = Path(run_rel)
        if not run_dir.is_absolute():
            run_dir = study_dir / run_rel
        if not run_dir.is_dir():
            problems.append(f"{sid}: run 目录不存在 {run_dir}")
            rows.append(entry)
            continue
        for label, rel in (("personas", "02_personas/personas.csv"),
                           ("questions", "01_brief/questions.json"),
                           ("scores", "05_scores/scores.json")):
            target = run_dir / rel
            if not target.is_file():
                problems.append(f"{sid}: 缺少 {rel}")
                continue
            entry[f"{label}_sha256"] = sha256_of(target)
        scores = read_json(run_dir / "05_scores" / "scores.json", {}) or {}
        meta = read_json(run_dir / "00_meta" / "run.json", {}) or {}
        if not scores:
            problems.append(f"{sid}: scores.json 为空或不可读")
        # 空方案会让下游的整簇重抽样直接崩（没有簇可抽），所以在校验这一层
        # 就挡住，而不是等 compare_stimuli 抛 TypeError。
        if isinstance(scores, dict) and not scores.get("responses"):
            problems.append(f"{sid}: scores.json 的 responses 为空，这个方案没有可统计的回答")
        entry.update({
            "scale": scores.get("scale"),
            "embedding_model": scores.get("embedding_model"),
            "is_true_ssr": scores.get("is_true_ssr") is True,
            # 与 contract_fingerprint 一致：run.json 没写 id 时退到评分时实际用的
            # id。两处各写一套会让「声明值」和「实跑值」在不同校验里指不同东西。
            "anchor_set_id": str(meta.get("anchor_set_id")
                                 or scores.get("anchor_set_id") or ""),
            "anchor_sha256": str(scores.get("anchor_sha256") or ""),
            "guide_sha256": str(meta.get("guide_sha256") or ""),
            "n_responses": scores.get("n_responses"),
            "n_personas": len(load_personas(run_dir)),
        })
        # 模型分配指纹：manifest.models 是 run_survey 从 personas.csv 的 model 列
        # 原样抄下来的 {pid: 模型|null}。内容哈希（sort_keys 后整串）——CSV 行序
        # 不变、列名不改，改了任何一人的分配就是换了一组回答者。
        stim_manifest = read_json(run_dir / "04_interviews" / "manifest.json", None)
        stim_models = stim_manifest.get("models") \
            if isinstance(stim_manifest, dict) else None
        if isinstance(stim_models, dict) and stim_models:
            canonical = json.dumps(stim_models, sort_keys=True, ensure_ascii=False)
            entry["models_sha256"] = "sha256:" + hashlib.sha256(
                canonical.encode("utf-8")).hexdigest()
        rows.append(entry)

    hashed = [r for r in rows if r.get("anchor_sha256")]
    unhashed = [r["id"] for r in rows if not r.get("anchor_sha256")]
    if hashed and unhashed:
        # 一部分方案带锚定集哈希、一部分没有（旧版评分）。缺哈希的那几个无法证明
        # 用的是同一把尺子，混在一起统计等于把两把尺子当成一把。
        problems.append(
            "有方案缺锚定集哈希而其他方案有（" + "、".join(unhashed[:5]) + "）："
            "无法证明这几个方案用的是同一把尺子，重新用当前脚本评分再合并统计。")

    guided = [r for r in rows if r.get("guide_sha256")]
    unguided = [r["id"] for r in rows if not r.get("guide_sha256")]
    if guided and unguided:
        # 同一个 study 里一半走对话、一半走问卷（或对话但没记提纲哈希）：
        # 提案不同，得到的回答形态也不同，不能当成一对可比方案。
        problems.append(
            "有方案没有访谈提纲哈希而其他方案有（" + "、".join(unguided[:5]) + "）："
            "对话模式与问卷模式的回答形态不同，不能放进同一个 study 比较。")

    modeled = [r["id"] for r in rows if r.get("models_sha256")]
    unmodeled = [r["id"] for r in rows if not r.get("models_sha256")]
    if modeled and unmodeled:
        # 一半方案登记了模型分配、一半没有：没登记的无法证明用同一批驱动模型，
        # 模型效应会混进方案差异。全部方案都没有分配（单模型旧档案）不拦。
        problems.append(
            "有方案没有模型分配记录而其他方案有（" + "、".join(unmodeled[:5]) + "）："
            "缺记录的方案无法证明与登记过的方案用同一批驱动模型；"
            "给全部方案补 personas.csv 的 model 列并重跑 run_survey。")

    shared: Dict[str, Any] = {}
    for key, label in STUDY_CONTRACT:
        values = {r.get(key) for r in rows if r.get(key) not in (None, "")}
        if len(values) > 1:
            problems.append(
                f"{label}不一致（{key}）：{'、'.join(sorted(str(v) for v in values)[:5])}；"
                "同一 study 的所有方案必须共用一套前提。")
            shared[key] = None
        elif values:
            shared[key] = sorted(values, key=str)[0]

    declared = (study.get("shared") or {}) if isinstance(study.get("shared"), dict) else {}
    for key, label in STUDY_CONTRACT:
        want, got = declared.get(key), shared.get(key)
        # `False` must not be swallowed by an `or ""` fallback: is_true_ssr=False
        # is a real value and a real mismatch.
        if want in (None, "") or got in (None, ""):
            continue
        if str(want) != str(got):
            problems.append(f"study.json 声明的{label}与实跑不符（{str(want)[:12]}… vs {str(got)[:12]}…）")

    backfilled = False
    if not problems:
        for key, _ in STUDY_CONTRACT:
            value = shared.get(key)
            if value is not None and value != "" and declared.get(key) in (None, ""):
                study.setdefault("shared", {})[key] = value
                backfilled = True
        if backfilled:
            write_json(study_path, study)

    return {
        "status": "ok" if not problems else "blocked",
        "study_id": study.get("study_id") or study_dir.name,
        "n_stimuli": len(rows),
        "problems": problems,
        "shared": shared,
        "backfilled_study_json": backfilled,
        "stimuli": rows,
        "generated_at": now_iso(),
        "note": "只校验前提是否一致，不计算任何统计量；跨方案统计由 compare_stimuli.py 做。",
    }


def archive_files(run_dir: Path, skip: set) -> List[Dict[str, Any]]:
    files = []
    for path in sorted(run_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(run_dir).as_posix()
        if rel in skip:
            continue
        files.append({"path": rel, "bytes": path.stat().st_size, "sha256": sha256_of(path)})
    return files


def build_index(run_dir: Path, meta: Dict[str, Any], missing: List[Tuple[str, str]],
                true_ssr: bool) -> str:
    tree = []
    for folder in sorted({p.relative_to(run_dir).as_posix() for p in run_dir.rglob("*") if p.is_dir()}):
        tree.append(f"  {folder}/")
    lines = [
        f"# 研究档案索引：{meta.get('name') or run_dir.name}",
        "",
        f"- run_id：`{meta.get('run_id') or run_dir.name}`",
        f"- 创建时间：{meta.get('created_at') or '未知'}",
        f"- 调研类型：`{meta.get('research_type') or 'general'}`",
        f"- 量表：`{meta.get('scale') or '未知'}`",
        f"- 多轮：{meta.get('replicates') or '未知'}",
        f"- 生成时间：{now_iso()}",
        "",
        "## 完整性",
        "",
    ]
    lines.append("全部必填文件已就位。" if not missing else "缺失必填文件：")
    for label, rel in missing:
        lines.append(f"- {label}：`{rel}`")
    lines.append("")
    if true_ssr:
        lines.append("评分内核已确认为真 SSR。")
    else:
        lines.append("评分内核不是真 SSR（fallback 或缺失）：本次结论不可用，只能验证流程。")
    lines.extend([
        "",
        "## 先读什么",
        "",
        "1. `07_report/report.md`：最终报告（结论、反对意见、真人验证清单、限制）。",
        "2. `01_brief/plan.json` + `plan_check.json`：这次到底要判断什么、自检有没有过。",
        "3. `06_analysis/quality_review.md`：质量抽检表（抽了哪些条、判几分、排除了谁）。",
        "4. `05_scores/summary.json`：分布、稳定性、`uncertainty`（区间 / n_eff / deff / ρ 与来源 / mdd / 覆盖范围）、分群、资料层体检。",
        "5. `04_interviews/responses.json`：逐人逐轮原话（评分输入），`qa` 为逐题回答。",
        "6. `04_interviews/qa_matrix.csv`：逐题问答矩阵（一题一行，Excel 直接打开）。",
        "7. `03_research/research_pack.json`：每个人拿到的资料与自己的 brief。",
        "",
        "## 怎么复跑",
        "",
        "```bash",
        "python scripts/validate.py plan --plan 01_brief/plan.json --personas 02_personas/personas.csv \\",
        "  --questions 01_brief/questions.json --report 01_brief/plan_check.json --strict",
        "python scripts/run_survey.py --brief 01_brief/brief.md --personas 02_personas/personas.csv \\",
        "  --plan 01_brief/plan.json --questions 01_brief/questions.json \\",
        "  --research 03_research/research_pack.json \\",
        "  --tasks-dir 04_interviews --out 04_interviews/responses.json",
        "python scripts/collect_interviews.py --responses 04_interviews/responses.json \\",
        "  --results-dir 04_interviews/results --plan 01_brief/plan.json \\",
        "  --audit-out 04_interviews/audit.json --strict",
        "python scripts/score_ssr.py --responses 04_interviews/responses.json \\",
        "  --scale " + str(meta.get("scale") or "purchase_intent")
        + " --backend local --allow-download --out 05_scores/scores.json --strict",
        "python scripts/run_store.py analyze --run-dir .  # 区间默认按人设整簇重抽；只要点估计加 --no-bootstrap",
        "python scripts/run_store.py verify --run-dir . --strict",
        "```",
        "",
        "## 目录",
        "",
        *tree,
        "",
        "> 所有原话、资料与评分都在原始文件中；`00_meta/manifest.json` 记录了每个文件的 sha256。",
        "",
    ])
    return "\n".join(lines)


def make_zip(run_dir: Path, zip_path: Path) -> int:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(run_dir.rglob("*")):
            if not path.is_file() or path.resolve() == zip_path.resolve():
                continue
            zf.write(path, path.relative_to(run_dir).as_posix())
            count += 1
    return count


# ---------------------------------------------------------------------------
# 引语溯源（对话模式）：报告里的「…」——p003 要能在 p003 的对话里找到出处
# ---------------------------------------------------------------------------

# 报告模板写的是 `>「原话」——p003`。只认这种带署名的引语；没有署名的引语
# 本来就无法溯源，属于写报告的人该改的格式问题，不是脚本能补的。
QUOTE_PATTERN = re.compile(
    r"[「“](?P<quote>[^」”\n]{4,})[」”]\s*[—–-]{1,2}\s*(?P<pid>[A-Za-z0-9][A-Za-z0-9_-]*)")
QUOTE_MIN_CHARS = 20


def _norm_quote(text: str) -> str:
    """去标点与空白，只留字词。引语与回答两边都这么归一，才谈得上"连续子串"。"""
    return re.sub(r"[\s\W_]+", "", str(text or ""), flags=re.UNICODE)


def parse_report_quotes(text: str) -> List[Tuple[str, str]]:
    return [(m.group("quote").strip(), m.group("pid")) for m in QUOTE_PATTERN.finditer(text)]


def respondent_texts(transcripts_dir: Path) -> Dict[str, List[str]]:
    """pid -> 他所有波次里说过的原话（已归一，只留 respondent 的非拒答 turn）。"""
    said: Dict[str, List[str]] = {}
    for path in sorted(transcripts_dir.glob("*.jsonl")):
        pid = path.stem.split("__w", 1)[0]
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if str(row.get("speaker")) != "respondent" or row.get("refused") is True:
                continue
            text = _norm_quote(row.get("text"))
            if text:
                said.setdefault(pid, []).append(text)
    return said


def check_quote(quote: str, texts: List[str]) -> str:
    """"ok" / "short" / "not_found"。

    连续子串是硬条件：跨 turn 拼接、跨人设拼接、润色过的句子都对不上。
    长度门槛按 turn 自身矮化（min(20, 0.6×turn 净字数)），否则敷衍型人设
    那些 40 字的回答永远无法被引用——把"答得短"判成"造假"是错的。
    """
    wanted = _norm_quote(quote)
    if not wanted:
        return "not_found"
    verdict = "not_found"
    for text in texts:
        if wanted in text:
            floor = min(QUOTE_MIN_CHARS, math.ceil(0.6 * len(text)))
            if len(wanted) >= floor:
                return "ok"
            verdict = "short"
    return verdict


def persona_table_header(text: str) -> str:
    """人设表的表头行（表头含「编号」或 pid/id 的那张表），找不到返回空串。

    按结构认表、不按「附录 A」标题认：标题措辞会改，表头 + 分隔行的形状不会。
    有多张候选表时优先带「原型」的那张——附录 C 逐人问答表也有「编号」列，
    取第一张会把两张表搞混（缺列与通过都可能判错）；判据由调用方查「原型」。
    这一关只查「这一列在不在」——值抄没抄对仍是弱检查之外的事。
    """
    candidates: List[str] = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        header = line.strip()
        if not header.startswith("|"):
            continue
        nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
        if not re.match(r"^\|[\s:\-|]+\|$", nxt):
            continue
        if "编号" in header or re.search(r"(?i)\|\s*(pid|id)\s*\|", header):
            candidates.append(header)
    for header in candidates:
        if "原型" in header:
            return header
    return candidates[0] if candidates else ""


DISPATCH_KINDS = ("respondent", "moderator", "joint")


def read_dispatch_log(path: Path) -> Tuple[List[Dict[str, Any]], List[int]]:
    """dispatch_log.jsonl -> (rows, bad_line_numbers)。

    一行一个起过的子代理：pid / model_arg / session_id / kind / ts。这文件只能
    主代理写（脚本起不了子代理），所以它是**申报**不是证据——见 AGENTS.md 偏差
    登记「有对账、无防伪」。坏行（不是 JSON 对象、kind 不认识、model_arg 空、
    kind 非 moderator 却没有 pid）整行记坏而不是静默跳过：跳过等于那次扇出没记录。
    """
    rows: List[Dict[str, Any]] = []
    bad: List[int] = []
    if not path.is_file():
        return rows, bad
    for lineno, line in enumerate(
            path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            bad.append(lineno)
            continue
        if not isinstance(obj, dict):
            bad.append(lineno)
            continue
        kind = str(obj.get("kind") or "respondent").strip()
        pid = str(obj.get("pid") or "").strip()
        arg = str(obj.get("model_arg") or "").strip()
        if kind not in DISPATCH_KINDS or not arg or (kind != "moderator" and not pid):
            bad.append(lineno)
            continue
        rows.append(obj)
    return rows, bad


def cmd_verify(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    if not run_dir.is_dir():
        raise SystemExit(f"run dir not found: {run_dir}")
    meta = read_json(run_dir / "00_meta" / "run.json", {}) or {}

    missing = [(label, rel) for label, rel in required_entries(meta)
               if not (run_dir / rel).exists()]
    problems: List[str] = [f"missing required: {rel}" for _, rel in missing]
    # 警告走独立通道：不影响 status，但必须出现在输出里。静默的"查到了 0 条"
    # 与"没查"在文件里长得一样，所以缺回执这件事要可数地说出来。
    warnings: List[str] = []

    # 模型分配对账：manifest.models 是唯一事实源（run_survey 从 personas.csv 的
    # model 列原样抄下来）。没有这个键 = 单模型旧档案，整段跳过，不追溯判死。
    verify_manifest = read_json(run_dir / "04_interviews" / "manifest.json", None)
    _raw_models = verify_manifest.get("models") if isinstance(verify_manifest, dict) else None
    models_map: Dict[str, Any] = {}
    if isinstance(_raw_models, dict) and _raw_models:
        models_map = _raw_models
        model_roster = load_personas(run_dir)
        ghosts = sorted(pid for pid in models_map
                        if pid not in model_roster and not str(pid).startswith("J"))
        if ghosts:
            problems.append(
                f"manifest.models 里有人设不在 personas.csv（{'、'.join(ghosts[:5])}）："
                "模型分配与人设库不同步，重跑 run_survey.py 重新生成 manifest")
        unrecorded = sorted(pid for pid in model_roster if pid not in models_map)
        if unrecorded:
            problems.append(
                f"{len(unrecorded)} 个人设没有模型分配记录（{'、'.join(unrecorded[:5])}）："
                "model 列存在时每个人设都必须登记（没填的记 null）；"
                "重跑 run_survey.py")

    responses_path = run_dir / "04_interviews" / "responses.json"
    responses = read_json(responses_path, None)
    answered = 0
    if responses_path.exists():
        if responses is None:
            problems.append("responses.json is not valid JSON (or is null)")
        elif not isinstance(responses, list):
            problems.append("responses.json is not a JSON array")
        elif not responses:
            problems.append("responses.json is empty")
        else:
            bad = [i for i, item in enumerate(responses) if not isinstance(item, dict)]
            if bad:
                problems.append(
                    f"responses.json entries {bad[:5]} are not objects; "
                    "re-run collect_interviews.py")
            else:
                answered = sum(
                    1 for item in responses if str(item.get("response") or "").strip())
                if answered < len(responses):
                    problems.append("responses.json still contains empty answers")

    # 逐题问答：只有 responses.json 真的带 qa[] 时才查，旧档案（只有 response）
    # 自动跳过，否则 v1.1 之前的所有档案会在升级后被追溯性判死。
    qa_enabled = bool(
        isinstance(responses, list)
        and any(
            isinstance(item, dict) and isinstance(item.get("qa"), list) and item["qa"]
            for item in responses
        )
    )
    qa_checks: Dict[str, Any] = {"enabled": qa_enabled}
    if qa_enabled:
        qa_csv = run_dir / "04_interviews" / "qa_matrix.csv"
        # One row per question, so the expected count comes straight from
        # responses.json. The old threshold (>= number of answered entries) was
        # satisfied by the legacy "one row per persona" fallback, i.e. a run
        # where nobody split their answer by question passed the check.
        expected_rows = sum(
            len(item.get("qa")) for item in responses
            if isinstance(item, dict) and isinstance(item.get("qa"), list)
        )
        no_qa = sum(
            1 for item in responses
            if isinstance(item, dict) and not item.get("qa")
        )
        qa_rows = 0
        legacy_rows = 0
        qa_csv_ok = False
        if not qa_csv.is_file():
            problems.append(
                "04_interviews/qa_matrix.csv is missing but responses.json carries per-question "
                "answers; re-run collect_interviews.py")
        else:
            try:
                # csv.reader, not splitlines(): an answer may contain a quoted
                # newline, so counting physical lines would inflate a matrix
                # that was actually truncated.
                with qa_csv.open("r", encoding="utf-8-sig", newline="") as handle:
                    rows = list(csv.reader(handle))
                qa_rows = max(0, len(rows) - 1)
                legacy_rows = sum(1 for row in rows[1:] if row and row[2] == "legacy")
                qa_csv_ok = True
            except (OSError, csv.Error, UnicodeDecodeError):
                problems.append("04_interviews/qa_matrix.csv is unreadable")
        if qa_csv_ok and qa_rows < expected_rows:
            problems.append(
                f"qa_matrix.csv has {qa_rows} data rows; responses.json needs {expected_rows} "
                "(one row per question). Re-run collect_interviews.py")
        if qa_csv_ok and qa_rows > expected_rows:
            problems.append(
                f"qa_matrix.csv has {qa_rows} data rows but responses.json only accounts for "
                f"{expected_rows}; the CSV is stale (re-run collect_interviews.py)")
        if legacy_rows:
            problems.append(
                f"qa_matrix.csv still has {legacy_rows} legacy row(s) while {no_qa} entries carry "
                "no per-question answers; the appendix cannot be expanded. Re-run the personas "
                "that ignored the qa[] schema")
        # qid 外键：行数对得上不代表行是对的。一个凭空写出来的 qid 会让"逐题展开"
        # 看起来齐备，实际上那一列永远对不上题面。
        questions_obj = read_json(run_dir / "01_brief" / "questions.json", None)
        known_qids: List[str] = []
        for pos, item_q in enumerate(((normalize_questions(questions_obj) or {}).get("questions") or []),
                                     start=1):
            known_qids.append(str(item_q.get("qid") or f"q{pos}")
                              if isinstance(item_q, dict) else f"q{pos}")
        if qa_csv_ok and known_qids:
            unknown_qids: List[str] = []
            with qa_csv.open("r", encoding="utf-8-sig", newline="") as handle:
                for row in list(csv.reader(handle))[1:]:
                    if len(row) < 3 or row[2] in ("legacy", ""):
                        continue
                    if row[2] not in known_qids and row[2] not in unknown_qids:
                        unknown_qids.append(row[2])
            if unknown_qids:
                problems.append(
                    "qa_matrix.csv 里有不在 01_brief/questions.json 的 qid："
                    + "、".join(unknown_qids[:5])
                    + "；逐题展开会错位，重跑 collect_interviews.py")
            if unknown_qids:
                qa_checks["unknown_qids"] = unknown_qids[:10]
        qa_checks.update({
            "csv": str(qa_csv),
            "rows": qa_rows,
            "expected_rows": expected_rows,
            "legacy_rows": legacy_rows,
            "entries_without_qa": no_qa,
        })

    # --- 对话模式 ---------------------------------------------------------
    # transcript 是原始记录，coverage 是从它派生的账本。这里不重跑主持人 lint
    # （那是 validate.py interview 的活），只核对"该有的在不在、几份文件对不对账"。
    # 不重跑是刻意的：一份规矩只在一个脚本里实现，两处各写一遍必然漂移。
    interview: Dict[str, Any] = {"enabled": meta.get("interview_mode") is True}
    transcripts_dir = run_dir / "04_interviews" / "transcripts"
    coverage = read_json(run_dir / "04_interviews" / "coverage.json", None)
    if not interview["enabled"]:
        # 两个开关是分开的：`run_survey --dialogue` 产出 transcript，`run_store init --dialogue`
        # 才把 interview_mode 写进 run.json。漏了后者，对话模式的整套关卡（transcript 完整性、
        # 哈希链、提纲指纹、引语溯源）会**整段静默跳过**——档案看着齐备，其实一项没查。
        # 只在"对话的产物确实在"时报：升级前的老档案连 transcript 都没有，那没什么可跳过的。
        has_dialogue_files = (
            (transcripts_dir.is_dir() and any(transcripts_dir.glob("*.jsonl")))
            or isinstance(coverage, dict))
        manifest = read_json(run_dir / "04_interviews" / "manifest.json", None)
        if has_dialogue_files and isinstance(manifest, dict) and manifest.get("dialogue"):
            problems.append(
                "04_interviews 里有对话产物（transcript / coverage），但 run.json 的 interview_mode "
                "不是 true：哈希链、提纲指纹、引语溯源这些关卡会被整段跳过；"
                "重跑 run_store.py init --dialogue --guide 01_brief/guide.json")
    if interview["enabled"]:
        tfiles = sorted(transcripts_dir.glob("*.jsonl")) if transcripts_dir.is_dir() else []
        roster = sorted(load_personas(run_dir))
        without = [pid for pid in roster
                   if not any(t.name.startswith(f"{pid}__w") for t in tfiles)]
        if not tfiles:
            problems.append("interview_mode=true 但 04_interviews/transcripts 里没有对话记录")
        if without:
            problems.append(
                f"{len(without)} 个人设没有 transcript（{'、'.join(without[:5])}）："
                "对话模式下每个人设都必须有一场访谈")
        if not isinstance(coverage, dict):
            problems.append("04_interviews/coverage.json 缺失或不是对象；重跑 collect_interviews.py")
        else:
            chain = coverage.get("chain") or {}
            if chain.get("ok") is not True:
                problems.append(
                    "coverage.chain.ok 不为 true：transcript 被改动过，或 collect 之后又追加了"
                    "没封存的行；重跑 validate.py interview 看是哪一行断的")
            if coverage.get("guide_given") is not True:
                # 没有提纲的账本 = 空账：topic 一个都判不出来，"全覆盖"和"一个没问"
                # 在文件里长得一模一样。这种账本不能算数。
                problems.append(
                    "coverage.json 不是对照提纲生成的（guide_given 不为 true）："
                    "topic 覆盖与追问层数无从判断；重跑 collect_interviews.py --guide")
            derived = coverage.get("derived_from") or []
            absent = [rel for rel in derived if not (run_dir / "04_interviews" / rel).is_file()]
            if not derived:
                problems.append("coverage.derived_from 为空：账本没有说明它是从哪几份对话推出来的")
            elif absent:
                problems.append(
                    f"coverage.derived_from 指向的对话不存在（{'、'.join(absent[:3])}）："
                    "账本与档案不同步，重跑 collect_interviews.py")
            totals = coverage.get("totals") or {}
            if not totals.get("turns"):
                problems.append("coverage.totals.turns 为 0：这场访谈一行对话都没有")
            covered = totals.get("topics_covered")
            if covered == 0 and totals.get("topics_total"):
                problems.append(
                    "没有 topic 达到 covered：访谈问了但没问出可用的内容，结论不能建立在它上面")
            # 少数人设没达标不阻断（那是 coverage 的四态账本要披露的事），
            # 但必须在这里露出来，否则"多数派 covered"会把个体缺口吃掉。
            if totals.get("topics_with_gap"):
                interview["topics_with_gap"] = totals["topics_with_gap"]
            thin_pids = sorted({pid for t in (coverage.get("by_topic") or {}).values()
                                for pid in (t.get("thin_personas") or [])})
            if thin_pids:
                interview["thin_personas"] = thin_pids
        guide_rel = run_dir / "01_brief" / "guide.json"
        want_guide = str(meta.get("guide_sha256") or "")
        if guide_rel.is_file() and want_guide:
            actual = f"sha256:{sha256_of(guide_rel)}"
            if want_guide != actual:
                problems.append(
                    f"run.json 记的提纲哈希（{want_guide[:16]}…）与 01_brief/guide.json 实际"
                    f"（{actual[:16]}…）不符：提纲在 init 之后被改过，这批访谈答的不是这份提纲")
        # 引语溯源：报告里的「…」——p003 必须是某一条 respondent turn 的连续子串。
        report_file = run_dir / "07_report" / "report.md"
        quotes = parse_report_quotes(report_file.read_text(encoding="utf-8", errors="ignore")) \
            if report_file.is_file() else []
        said = respondent_texts(transcripts_dir) if tfiles else {}
        checked = failed = short = 0
        for quote, pid in quotes:
            if pid not in said:
                problems.append(f"报告引语署名为 {pid}，但档案里没有这个人的对话记录")
                failed += 1
                continue
            verdict = check_quote(quote, said[pid])
            if verdict == "ok":
                checked += 1
            elif verdict == "short":
                short += 1
            else:
                failed += 1
                problems.append(
                    f"引语无法溯源到 {pid} 的任何一条回答：『{quote[:24]}…』"
                    "——引语必须是某一条 respondent turn 的连续子串，跨轮拼接/润色都算编造")
        interview["quotes"] = {"parsed": len(quotes), "ok": checked,
                               "short": short, "failed": failed}
        interview["transcripts"] = len(tfiles)
        interview["personas_without"] = without

    scores_path = run_dir / "05_scores" / "scores.json"
    scores = read_json(scores_path, None)
    if scores_path.exists():
        if not isinstance(scores, dict):
            problems.append("scores.json is not a JSON object (or is null)")
        else:
            if not scores.get("responses"):
                problems.append("scores.json has no scored responses")
            if scores.get("is_true_ssr") is not True and not args.allow_fallback:
                problems.append(
                    "scores are not true SSR (fallback); pass --allow-fallback for smoke archives")
    true_ssr = isinstance(scores, dict) and scores.get("is_true_ssr") is True

    # 披露 + 人设来源：两件事都在档案里能对上账，所以不做成"请你自己写一句"。
    persona_meta = load_persona_meta(run_dir)
    disclosure = check_disclosure(run_dir, meta, scores if isinstance(scores, dict) else {},
                                  persona_meta)
    problems.extend(disclosure["problems"])
    if disclosure["required"] and persona_meta["grade"] == GRADE_UNKNOWN:
        problems.append(
            "02_personas/personas_meta.json 缺失或 grade 非法：人设来源等级没声明，"
            "读者无法判断结论能推到多远（未声明一律按 C 对待）")

    # 模型三关（只对新档案生效：run.json 有 model_gates_required 键）。旧档案
    # 没有这个键就整段跳过——2026-12-08 之前的对话档案有披露键但没有主持人键，
    # 拿披露键当开关会把它们追溯判死。
    model_gates = meta.get("model_gates_required") is True
    dialogue_block = (verify_manifest.get("dialogue")
                      if isinstance(verify_manifest, dict) else None)
    moderator = str((dialogue_block or {}).get("moderator_model") or "").strip()
    if model_gates:
        if isinstance(dialogue_block, dict) or meta.get("interview_mode") is True:
            if not moderator:
                problems.append(
                    "对话档案缺主持人模型登记（04_interviews/manifest.json 的 "
                    "dialogue.moderator_model 为空/不存在）：重跑 run_survey.py --dialogue "
                    "并带 --moderator-model；主持人由主代理自己担当时写「主代理转发」。")

    # 扇出回执对账：manifest.models 是"应该用什么"，dispatch_log 是"实际传了什么"。
    # 两者不符 → 档案的可复现性已经失效（要么登记错、要么传参错），阻断。
    # 只有登记没有回执 → 警告（可数地说出 0/N，不静默通过）。
    dispatch_path = run_dir / "04_interviews" / "dispatch_log.jsonl"
    dispatch_rows, dispatch_bad = read_dispatch_log(dispatch_path)
    if model_gates:
        if dispatch_bad:
            problems.append(
                f"04_interviews/dispatch_log.jsonl 第 {'、'.join(map(str, dispatch_bad[:5]))} 行"
                "不是合法回执（须为 JSON 对象、kind ∈ respondent/moderator/joint、"
                "model_arg 非空、非主持人行有 pid）：回执必须一行一个子代理"
                "（json.dumps 写，不手写 JSONL），坏行等于那次扇出没有记录。")
        # 联合组：manifest.joint_groups 把组号映射到成员，一条 J 行覆盖全组
        # （一个子代理同时扮演整组并协商）。不做这层换算，联合档里每个成员都会
        # 被误报「没有回执」——假警告跑几次就没人看了。
        joint_members: Dict[str, List[str]] = {}
        raw_groups = (verify_manifest.get("joint_groups")
                      if isinstance(verify_manifest, dict) else None)
        if isinstance(raw_groups, list):
            for group in raw_groups:
                if not isinstance(group, dict):
                    continue
                gid = str(group.get("id") or "").strip()
                members = group.get("members")
                if gid and isinstance(members, list) and members:
                    joint_members[gid] = [str(m).strip() for m in members]

        by_pid: Dict[str, List[str]] = defaultdict(list)
        moderator_args: List[str] = []
        lonely_groups: List[str] = []
        for row in dispatch_rows:
            kind = str(row.get("kind") or "respondent").strip()
            arg = str(row.get("model_arg") or "").strip()
            pid = str(row.get("pid") or "").strip()
            if kind == "moderator":
                moderator_args.append(arg)
                continue
            if kind == "joint" or (pid.startswith("J") and pid not in models_map):
                members = joint_members.get(pid)
                if not members:
                    lonely_groups.append(pid)
                    continue
                for member in members:
                    by_pid[member].append(arg)
                continue
            by_pid[pid].append(arg)
        # 主持人行：有则对账；没有不警告——主代理转发形态下主持人不是子代理，
        # 没有独立的扇出行，这条回执天然可选。缺主持人登记已由上面一条阻断。
        if moderator and moderator_args:
            disagree = sorted({a for a in moderator_args if a and a != moderator})
            if disagree:
                problems.append(
                    f"主持人模型与回执不符：manifest 登记「{moderator}」，"
                    f"dispatch_log 记「{'、'.join(disagree)}」——登记的是测量工具，"
                    "两处不一致时无法证明两臂主持人相同。")
        if lonely_groups:
            warnings.append(
                f"dispatch_log 有 {len(set(lonely_groups))} 条联合组回执在 manifest.json 的 "
                f"joint_groups 里找不到组号（{'、'.join(sorted(set(lonely_groups))[:5])}）："
                "这条回执覆盖不到任何成员，等于没记。")
        if models_map:
            unverified: List[str] = []
            for pid, registered in models_map.items():
                received = by_pid.get(pid)
                if not received:
                    unverified.append(pid)
                    continue
                actual = sorted({a for a in received if a})
                if not actual:
                    unverified.append(pid)
                    continue
                reg = "" if registered is None else str(registered).strip()
                if not reg:
                    # null 的语义：personas.csv 的 model 列没填 = 未指定。
                    # 未指定却有实际用过的模型，就是"登记与执行不符"，不是"没登记"。
                    problems.append(
                        f"{pid} 的模型登记为未指定（null），dispatch_log 却记了"
                        f"「{'、'.join(actual)}」：登记值必须是实际执行值。")
                elif actual != [reg]:
                    problems.append(
                        f"{pid} 的模型登记「{reg}」与 dispatch_log「{'、'.join(actual)}」"
                        "不符：扇出时照登记值传参，两处不一致说明传错了或登记错了。")
            if unverified:
                reason = ("dispatch_log.jsonl 不存在（回执未留存）"
                          if not dispatch_path.is_file()
                          else "dispatch_log.jsonl 缺这些人设的行")
                warnings.append(
                    f"{len(unverified)}/{len(models_map)} 个人设登记了驱动模型但没有扇出回执"
                    f"（{'、'.join(sorted(unverified)[:5])}）：{reason}；"
                    "回执是主代理的申报，缺了就只能信登记。")
            ghosts = sorted(pid for pid in by_pid if pid not in models_map)
            if ghosts:
                warnings.append(
                    f"dispatch_log 记了 {len(ghosts)} 个 manifest.models 里没有的人设"
                    f"（{'、'.join(ghosts[:5])}）：要么 pid 写错，要么登记漏了这些人，"
                    "这条回执对不上任何登记值。")
        elif dispatch_rows:
            # 有日志但没有 models 键：多半是 personas.csv 没 model 列，登记这一步漏了。
            warnings.append(
                "04_interviews/dispatch_log.jsonl 有回执，但 manifest.json 没有 models 键"
                "（personas.csv 没有 model 列）：实际用过的模型没有落进档案。")
    # 计划是契约：写了但自检没过，等于没写。
    plan_check_path = run_dir / "01_brief" / "plan_check.json"
    plan_check = read_json(plan_check_path, None)
    if plan_check_path.exists():
        if not isinstance(plan_check, dict):
            problems.append("plan_check.json is not a JSON object (or is null)")
        elif not plan_check:
            problems.append("plan_check.json is empty; re-run validate.py plan --report")
        elif plan_check.get("status") == "blocked" or plan_check.get("n_errors", 0) > 0:
            problems.append(
                "study plan self-check is blocked; fix plan.json and re-run validate.py plan")

    audit_path = run_dir / "04_interviews" / "audit.json"
    audit = read_json(audit_path, None)
    if audit_path.exists():
        if not isinstance(audit, dict):
            problems.append("audit.json is not a JSON object (or is null)")
        elif not audit:
            problems.append("audit.json is empty; re-run collect_interviews.py --audit-out")
        elif audit.get("status") != "ok":
            problems.append(f"collection audit status={audit.get('status')}")

    # 抽检表不能是空壳：至少 max(3, 10%) 条抽检条目。只数第一张表，避免把
    # "排除清单"等第二张表也累加进来；条目抽得准不准仍归 Agent 判断。
    quality_path = run_dir / "06_analysis" / "quality_review.md"
    if quality_path.is_file():
        required = max(3, math.ceil(0.1 * answered)) if answered else 3
        blocks: List[List[str]] = []
        current: List[str] = []
        for line in quality_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.strip().startswith("|"):
                current.append(line)
            elif current:
                blocks.append(current)
                current = []
        if current:
            blocks.append(current)
        entries = max(0, len(blocks[0]) - 2) if blocks else 0  # 减表头与分隔行
        if entries < required:
            problems.append(
                f"quality_review.md has {entries} sampled entries; need at least {required} "
                "(max(3, 10% of answered questions), one markdown table row per entry)")

    # 人设库回流闭环：报告必须写明已回流/未回流及原因。回流执行本身仍归 Agent，
    # 这里只拦"忘了交代"——没有这一行，人设校准回路就是断的。
    report_path = run_dir / "07_report" / "report.md"
    if report_path.is_file():
        report_text = report_path.read_text(encoding="utf-8", errors="ignore")
        if "回流" not in report_text:
            problems.append(
                "report.md does not declare whether validated personas were flowed back "
                "into personas_lib.jsonl (must state 已回流/未回流及原因)")
        # 模型异质性披露：多模型驱动时读者必须知道每个人设用的是哪个模型，
        # 否则「这群人更乐观」和「模型 A 更乐观」分不开。
        distinct_models = sorted({m for m in models_map.values() if m})
        if len(distinct_models) >= 2 and "模型异质性" not in report_text:
            problems.append(
                "report.md does not declare 模型异质性 (本次由 "
                + "、".join(distinct_models) + " 多模型驱动；每个人设用了哪个模型、"
                "未分配的人设落在哪个默认模型，必须逐人写清)")
        # 用户明确要求"人设信息 / 给他的提问 / 他的回答"进最终结果：这里只查
        # 附录在不在，表格准不准仍归 Agent 判断（弱检查）。
        if qa_enabled and "问答对照" not in report_text:
            problems.append(
                "report.md has no 问答对照 appendix (人设表 / 提问表 / 逐人问答表); "
                "read 04_interviews/qa_matrix.csv instead of retyping the rows")
        # 附录 A 的「驱动模型」列：模板 report.md 本来就有这一列，脚本此前只查
        # 「问答对照」四个字在不在，列缺了也照样过——2026-12-10 漏过一整份深访报告。
        # 这一关只查表头列在不在；值抄得对不对（是否照 manifest.models 抄）不在
        # 机械判定范围内，但缺列必须阻断：那一列是披露的一部分。
        if model_gates:
            header = persona_table_header(report_text)
            if not header or "原型" not in header:
                # 连人设表都没认出来（表换了形态、或附录 A 整段没写）——只警告。
                # 这一关的靶子是「表在、列缺」；把「表不在」也判成缺列，是拿一句
                # 不准的话去阻断，读数的人会被指向错误的地方。
                warnings.append(
                    "报告里找不到含「编号」+「原型」的人设表表头，无法核对「驱动模型」"
                    "列：附录 A 若没有这张表，或列名换了写法，这一关会静默失效。")
            elif "驱动模型" not in header:
                problems.append(
                    "report.md 附录 A 人设表表头缺「驱动模型」列：逐人抄 "
                    "04_interviews/manifest.json 的 models 登记值，未登记的写"
                    "「未登记（主模型）」，单模型档案也照抄不省"
                    "（templates/report.md 本来就有这一列）。")
        if disclosure["required"]:
            if "披露" not in report_text:
                problems.append(
                    "report.md has no 披露 section; the six elements live in "
                    "01_brief/disclosure.json but the reader of the report must see them too")
            if "人设来源" not in report_text:
                problems.append(
                    f"report.md does not state 人设来源等级（本次为 {persona_meta['grade']}）; "
                    "without it the reader cannot tell how far the conclusion travels")
        # C 级/未声明的人设只能写"这批人设怎么看"。机器只拦最硬的越界说法，
        # 措辞的分寸仍归 Agent——但"具有代表性"这种一句顶一万句的话，能拦就拦。
        # 只对新档案生效：旧档案建于这条规则之前，追溯判死会让"旧档案照样能
        # verify"这条设计目标失效（该说的话仍然在 report 里错着，属于历史债）。
        if disclosure["required"] and persona_meta["grade"] in ("C", GRADE_UNKNOWN):
            claim = claims_representativeness(report_text)
            if claim:
                problems.append(
                    f"人设来源等级为 {persona_meta['grade']}，报告却写「{claim}」；"
                    "纯合成人设不能声称代表性，改成「这 N 个人设怎么看」")

    # 对话模式专属的两项同时也写在 OPTIONAL 里（为了让 INDEX 能列出它们），
    # 但在问卷档案里它们根本不该出现——否则每份旧档案的 optional_missing 都会
    # 多报两条"缺提纲/缺账本"，把真正的缺失淹掉。
    dialogue_only = {rel for _, rel in DIALOGUE_REQUIRED}
    optional = [(label, rel) for label, rel in OPTIONAL
                if meta.get("interview_mode") is True or rel not in dialogue_only]
    optional_present = [label for label, rel in optional if (run_dir / rel).exists()]
    optional_missing = [label for label, rel in optional if not (run_dir / rel).exists()]

    index_path = run_dir / "00_meta" / "INDEX.md"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text(build_index(run_dir, meta, missing, true_ssr), encoding="utf-8")

    manifest_path = run_dir / "00_meta" / "manifest.json"
    zip_path = Path(args.zip) if args.zip else None
    skip = {"00_meta/manifest.json"}
    if zip_path:
        try:
            skip.add(zip_path.resolve().relative_to(run_dir.resolve()).as_posix())
        except ValueError:
            pass
    manifest = {
        "generated_at": now_iso(),
        "run_id": meta.get("run_id") or run_dir.name,
        "missing_required": [rel for _, rel in missing],
        "allow_fallback": bool(args.allow_fallback),
        "files": archive_files(run_dir, skip),
    }
    write_json(manifest_path, manifest)

    zipped = None
    if zip_path:
        zipped = make_zip(run_dir, zip_path)

    result = {
        "status": "ok" if not problems else "incomplete",
        "run_dir": str(run_dir),
        "missing_required": [rel for _, rel in missing],
        "optional_present": optional_present,
        "optional_missing": optional_missing,
        "problems": problems,
        "warnings": warnings,
        "qa_checks": qa_checks,
        "interview": interview,
        "disclosure": disclosure,
        "personas_source": persona_meta,
        "index": str(index_path),
        "manifest": str(manifest_path),
        "manifest_files": len(manifest["files"]),
        "zip": str(zip_path) if zip_path else None,
        "zip_files": zipped,
    }
    print(json.dumps(result, ensure_ascii=False))
    log(run_dir, f"verify status={result['status']} problems={len(problems)}")
    if problems and args.strict:
        print("ARCHIVE INCOMPLETE: " + " | ".join(problems), file=sys.stderr)
        return 2
    return 0


def positive_int(text: str) -> int:
    """argparse type: reject 0/negatives before they reach the bootstrap."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected an integer, got {text!r}")
    if value < 1:
        raise argparse.ArgumentTypeError("must be a positive integer, e.g. 2000")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description="Create, analyse and verify a research archive.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Create the run folder layout")
    p_init.add_argument("--run-dir", required=True)
    p_init.add_argument("--name", default="")
    p_init.add_argument("--research-type", default="")
    p_init.add_argument("--scale", default="")
    p_init.add_argument("--price")
    p_init.add_argument("--replicates", type=int, default=0)
    p_init.add_argument("--anchor-set-id", default="",
                        help="Which anchor set the scoring used (e.g. pricing-v2); "
                             "study check refuses mixed anchor sets")
    p_init.add_argument("--brief", help="Copy an existing brief Markdown into 01_brief/")
    p_init.add_argument("--personas", help="Copy an existing persona CSV into 02_personas/")
    p_init.add_argument("--dialogue", action="store_true",
                        help="Dialogue mode: the archive must also carry guide.json, "
                             "transcripts/ and coverage.json (verify enforces them)")
    p_init.add_argument("--guide", help="01_brief/guide.json; its sha256 goes into run.json "
                                        "so a study can prove every stimulus used one guide")
    p_init.set_defaults(func=cmd_init)

    p_analyze = sub.add_parser("analyze", help="Compute distribution/stability/segments")
    p_analyze.add_argument("--run-dir", required=True)
    p_analyze.add_argument("--dims", help="Comma separated persona fields, e.g. archetype,age,income,role")
    p_analyze.add_argument("--bootstrap", type=positive_int, default=DEFAULT_BOOT, metavar="N",
                           help="Resample PERSONAS N times (default %d; values below 200 are raised to 200) "
                                "and report 95%% percentile CIs plus n_eff/deff/rho/mdd" % DEFAULT_BOOT)
    p_analyze.add_argument("--no-bootstrap", action="store_true",
                           help="Skip resampling; point estimates only")
    p_analyze.add_argument("--against", metavar="PREV_SUMMARY",
                           help="Path to the previous wave's summary.json; adds a longitudinal score-shift table to summary.longitudinal (same personas.csv + same questions + same engine required)")
    p_analyze.set_defaults(func=cmd_analyze)

    p_verify = sub.add_parser("verify", help="Check completeness, write INDEX + manifest, optional zip")
    p_verify.add_argument("--run-dir", required=True)
    p_verify.add_argument("--zip", help="Optional output zip path")
    p_verify.add_argument("--allow-fallback", action="store_true",
                          help="Allow a fallback (not true SSR) score file for smoke archives")
    p_verify.add_argument("--strict", action="store_true", help="Exit 2 when the archive is incomplete")
    p_verify.set_defaults(func=cmd_verify)

    p_study = sub.add_parser("study", help="Study envelope: many stimuli, one set of premises")
    study_sub = p_study.add_subparsers(dest="study_command", required=True)

    a = study_sub.add_parser("init", help="Create the study folder layout + study.json")
    a.add_argument("--study-dir", required=True)
    a.add_argument("--study-id", default="")
    a.set_defaults(func=cmd_study_init)

    a = study_sub.add_parser("check", help="Verify every stimulus shares one personas/questions/scoring set")
    a.add_argument("--study-dir", required=True)
    a.add_argument("--report", help="Default: <study-dir>/08_compare/study_check.json")
    a.add_argument("--strict", action="store_true", help="Exit 2 when the study is blocked")
    a.set_defaults(func=cmd_study_check)

    args = parser.parse_args()
    if getattr(args, "no_bootstrap", False):
        args.bootstrap = 0
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
