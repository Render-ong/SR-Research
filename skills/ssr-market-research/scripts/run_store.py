#!/usr/bin/env python3
"""Research archive: create the folder layout, compute the facts, verify the pack.

    init     create the fixed folder layout + 00_meta/run.json
    analyze  personas + responses + scores -> 05_scores/summary.json
                                             + 06_analysis/segments.json
    verify   required-file check + INDEX.md + sha256 manifest + optional zip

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
from validate import parse_money

FOLDERS = [
    "00_meta", "01_brief", "02_personas", "03_research",
    "04_interviews", "04_interviews/tasks", "04_interviews/results",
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
]

DEFAULT_DIMS = ["archetype", "age", "income", "role", "budget", "location"]


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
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
    write_json(meta_path, meta)
    log(run_dir, f"init name={meta['name']} type={meta['research_type']} scale={meta['scale']}")
    print(json.dumps({"status": "ok", "run_dir": str(run_dir), "meta": str(meta_path)}, ensure_ascii=False))
    return 0


def bootstrap_ci(values: List[float], n_boot: int, level: float = 0.95,
                 seed: int = 20261127) -> Optional[Dict[str, Any]]:
    """Percentile bootstrap CI for a mean, deterministic seed.

    Resamples ANSWERS, not people — with replicates the CI is narrower than a
    person-level resample would be. This measures the stability of the synthetic
    text-to-score mapping; it is NOT a real-population sampling error.

    n_boot is clamped to at least 200: below that the percentile tails are too
    sparse to index meaningfully (a 150-draw "95% CI" would top out near the
    73rd percentile and make two groups look different too easily).
    """
    if len(values) < 2:
        return None
    try:
        n_boot = int(n_boot)
    except (TypeError, ValueError):
        return None
    if n_boot <= 1:
        return None
    n_boot = max(n_boot, 200)
    import random as _random
    rng = _random.Random(seed)
    n = len(values)
    means = []
    for _ in range(n_boot):
        sample = [values[rng.randrange(n)] for _ in range(n)]
        means.append(sum(sample) / n)
    means.sort()
    last = len(means) - 1
    lo = means[int((1 - level) / 2 * last)]
    hi = means[int((1 + level) / 2 * last)]
    return {
        "n": n,
        "mean": round(sum(values) / n, 4),
        "ci95": [round(lo, 4), round(hi, 4)],
        "n_boot": n_boot,
        "note": "对合成回答重采样；置信区间覆盖的是文本映射稳定性，不是真人抽样误差。",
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

    persona_scores: Dict[str, List[float]] = defaultdict(list)
    persona_urls: Dict[str, set] = defaultdict(set)
    persona_meta: Dict[str, Dict[str, Any]] = {}
    for idx, row in enumerate(rows):
        if not isinstance(row, dict):
            raise SystemExit(
                f"scores.json responses[{idx}] is not an object; re-run score_ssr.py")
        meta = row.get("meta") or {}
        persona = meta.get("persona") or {}
        pid = str(persona.get("id") or "?")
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
    segments: Dict[str, List[Dict[str, Any]]] = {}
    for dim in dims:
        groups: Dict[str, List[float]] = defaultdict(list)
        for pid, vals in persona_scores.items():
            persona = personas.get(pid) or {}
            value = bucket_value(dim, persona)
            if value:
                groups[value].extend(vals)
        if len(groups) < 2:
            continue
        segments[dim] = []
        for name, vals in sorted(groups.items(), key=lambda kv: -sum(kv[1]) / len(kv[1])):
            entry: Dict[str, Any] = {
                "group": name,
                "n": len(vals),
                "mean": round(sum(vals) / len(vals), 4),
                "min": round(min(vals), 4),
                "max": round(max(vals), 4),
                "small_sample": len(vals) < 10,
            }
            if getattr(args, "bootstrap", 0):
                entry["ci95"] = bootstrap_ci(vals, args.bootstrap)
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
            if getattr(args, "bootstrap", 0):
                entry["ci95"] = bootstrap_ci(vals, args.bootstrap)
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
        warnings.append("每人只有 1 轮回答，稳定性不可用；建议 --replicates 2。")
    if research["used"] and not research["all_personas_distinct"]:
        warnings.append("存在人设拿到相同 URL 集合，资料差异化不足。")
    if research["has_placeholder_material"]:
        warnings.append("检测到 example.invalid 等占位来源，本次只能验证流程。")
    if any(group.get("small_sample") for table in segments.values() for group in table):
        warnings.append("存在少于 10 条回答的分组，只能作为方向提示。")
    if joint_groups:
        warnings.append(
            "存在 %d 个联合组（%s），分数已单列在 joint_groups，不并入人设分群。"
            % (len(joint_groups), ", ".join(g["id"] for g in joint_groups))
        )
    if not personas:
        warnings.append(
            "人设库缺失或为空：无法分群，也无法区分联合组，结果只在 overall 中统计。")
    if stray_ids:
        warnings.append(
            "%d 个 id 不在 personas.csv 且没有联合组标记（%s），已排除出分群与联合组统计。"
            % (len(stray_ids), ", ".join(stray_ids[:5])))
    if "?" in persona_scores:
        warnings.append("有回答缺少 meta.persona.id，无法归属到任何人设，只在 overall 中计入。")
    if not segments and personas:
        warnings.append("--dims 没有产出任何有效分组（列名拼错或取值全空？），分群结论不可用。")

    bootstrap_out: Optional[Dict[str, Any]] = None
    if getattr(args, "bootstrap", 0):
        all_scores = [float(row.get("score", 3.0)) for row in rows]
        bootstrap_out = bootstrap_ci(all_scores, args.bootstrap)
        if bootstrap_out:
            warnings.append(
                "置信区间来自合成回答的重采样；两分位差是否可信请对比各组的 ci95 是否重叠，"
                "而不是直接比较均值。它仍不是真人抽样误差。"
            )

    summary = {
        "generated_at": now_iso(),
        "run_id": (read_json(run_dir / "00_meta" / "run.json", {}) or {}).get("run_id", run_dir.name),
        "overall": overall,
        "distribution": distribution,
        "stability": stability,
        "bootstrap": bootstrap_out,
        "research": research,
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
        "mean_score": overall["mean_score"],
        "stability": stability,
        "segment_dims": list(segments),
        "joint_groups": len(joint_groups),
        "longitudinal": bool(longitudinal),
        "warnings": warnings,
    }, ensure_ascii=False))
    return 0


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
        "4. `05_scores/summary.json`：分布、稳定性、分群、置信区间（若启用 --bootstrap）、资料层体检。",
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
        "python scripts/run_store.py analyze --run-dir .  # 需要置信区间时加 --bootstrap 2000",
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


def cmd_verify(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    if not run_dir.is_dir():
        raise SystemExit(f"run dir not found: {run_dir}")
    meta = read_json(run_dir / "00_meta" / "run.json", {}) or {}

    missing = [(label, rel) for label, rel in REQUIRED if not (run_dir / rel).exists()]
    problems: List[str] = [f"missing required: {rel}" for _, rel in missing]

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
        qa_checks.update({
            "csv": str(qa_csv),
            "rows": qa_rows,
            "expected_rows": expected_rows,
            "legacy_rows": legacy_rows,
            "entries_without_qa": no_qa,
        })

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
        # 用户明确要求"人设信息 / 给他的提问 / 他的回答"进最终结果：这里只查
        # 附录在不在，表格准不准仍归 Agent 判断（弱检查）。
        if qa_enabled and "问答对照" not in report_text:
            problems.append(
                "report.md has no 问答对照 appendix (人设表 / 提问表 / 逐人问答表); "
                "read 04_interviews/qa_matrix.csv instead of retyping the rows")

    optional_present = [label for label, rel in OPTIONAL if (run_dir / rel).exists()]
    optional_missing = [label for label, rel in OPTIONAL if not (run_dir / rel).exists()]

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
        "qa_checks": qa_checks,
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
    p_init.add_argument("--brief", help="Copy an existing brief Markdown into 01_brief/")
    p_init.add_argument("--personas", help="Copy an existing persona CSV into 02_personas/")
    p_init.set_defaults(func=cmd_init)

    p_analyze = sub.add_parser("analyze", help="Compute distribution/stability/segments")
    p_analyze.add_argument("--run-dir", required=True)
    p_analyze.add_argument("--dims", help="Comma separated persona fields, e.g. archetype,age,income,role")
    p_analyze.add_argument("--bootstrap", type=positive_int, default=0, metavar="N",
                           help="Resample answers N times (e.g. 2000; values below 200 are raised to 200) and report 95%% percentile CIs for the overall and per-group means")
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

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
