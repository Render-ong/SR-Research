#!/usr/bin/env python3
"""Cross-stimulus statistics for ONE study, plus a cross-model robustness mode.

    python compare_stimuli.py --study-dir output/studies/<study_id>
    -> <study-dir>/08_compare/compare.json

    python compare_stimuli.py --cross-model --run-a <runA> --run-b <runB>
    -> <runA>/08_compare/cross_model.json

只做：按人设整簇配对重抽样、每方案均值与区间、P(rank1)、可检测差异 mdd、
排名三态判定。不写结论、不写措辞、不写建议。

Cross-model 模式回答另一个问题：同一套设置（人设/问题/量表/锚定/提纲/评分尺）
换成另一批驱动模型后，分群排序与绝对水平还站不站得住。前置阻断在契约层：
八项契约指纹必须全同、models_sha256 必须不同、两臂主持人模型必须一致。
输出配对均分差、分群 Spearman 与三态 gate。同样不写结论、不写措辞。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from run_store import (
    MDD_Z,
    bucket_value,
    check_study,
    cluster_bootstrap_ci,
    clusters_from,
    critical_value,
    file_sha256,
    load_personas,
    now_iso,
    read_json,
    write_json,
)

RANK_RANKABLE = 0.90
RANK_HEAD_ONLY = 0.70
MIN_PERSONAS_FOR_RANK = 10

# 跨模型对照的两条实验判据（2026-12-08 实验方案定，都是项目自定阈值，
# 不是文献值——来源写在这里，改阈值就是改实验口径，要连文档一起改）。
# 拟衡线：分群排序 Spearman 低于它 = 排序本身依赖驱动模型。
CROSS_SPEARMAN_ROBUST = 0.85
# 实验线：分群均分漂移超过它（量表档位）= 模型效应不可忽略，只能保方向。
CROSS_LEVEL_SHIFT = 0.2

CONTRACT_KEYS = ["personas_sha256", "questions_sha256", "scale", "embedding_model",
                 "is_true_ssr", "anchor_set_id", "anchor_sha256", "guide_sha256"]


def load_clusters(run_dir: Path) -> Dict[str, List[float]]:
    scores = read_json(run_dir / "05_scores" / "scores.json", None)
    if not isinstance(scores, dict) or not isinstance(scores.get("responses"), list):
        raise SystemExit(f"missing or invalid scores: {run_dir / '05_scores' / 'scores.json'}")
    per_persona: Dict[str, List[float]] = {}
    for idx, row in enumerate(scores["responses"]):
        if not isinstance(row, dict):
            raise SystemExit(f"{run_dir}: responses[{idx}] is not an object")
        try:
            value = float(row.get("score"))
        except (TypeError, ValueError):
            raise SystemExit(f"{run_dir}: responses[{idx}].score is not numeric")
        pid = str(((row.get("meta") or {}).get("persona") or {}).get("id") or "?")
        per_persona.setdefault(pid, []).append(value)
    return clusters_from(per_persona)


def rank_stability(clusters: Dict[str, Dict[str, List[float]]], n_boot: int,
                   seed: int) -> Dict[str, Any]:
    """P(rank1) under a PAIRED cluster bootstrap.

    The same personas are drawn for every stimulus in a replicate, because the
    same people judged all of them. Drawing independently would answer a
    different question ("what if different people saw each offer").
    """
    ids = sorted(clusters)
    if len(ids) < 2:
        return {"available": False, "note": "少于 2 个方案，无法排名。"}
    common = sorted(set.intersection(*[set(clusters[s]) for s in ids]))
    if len(common) < MIN_PERSONAS_FOR_RANK:
        return {"available": False,
                "note": f"共同人设只有 {len(common)} 个（需 ≥{MIN_PERSONAS_FOR_RANK}），排名稳定性不可用。",
                "n_common": len(common)}
    rng = random.Random(seed)
    k = len(common)
    wins = {s: 0.0 for s in ids}
    top_two = {s: 0 for s in ids}
    for _ in range(n_boot):
        drawn = [common[rng.randrange(k)] for _ in range(k)]
        means: Dict[str, float] = {}
        for sid in ids:
            total = 0.0
            count = 0
            for pid in drawn:
                vals = clusters[sid].get(pid) or []
                total += sum(vals)
                count += len(vals)
            means[sid] = total / count if count else float("nan")
        best = max(means.values())
        tied = [s for s, m in means.items() if m == best]
        for s in tied:
            wins[s] += 1.0 / len(tied)
        order = sorted(means.items(), key=lambda kv: -kv[1])
        for s, _ in order[:2]:
            top_two[s] += 1
    return {
        "available": True,
        "n_boot": n_boot,
        "n_common_personas": k,
        "p_rank1": {s: round(wins[s] / n_boot, 4) for s in ids},
        "p_top2": {s: round(top_two[s] / n_boot, 4) for s in ids},
    }

def pair_mdd(a: Dict[str, Any], b: Dict[str, Any]) -> Optional[float]:
    sd_a, sd_b = a.get("sd"), b.get("sd")
    ne_a, ne_b = a.get("n_eff"), b.get("n_eff")
    if None in (sd_a, sd_b, ne_a, ne_b) or not ne_a or not ne_b:
        return None
    pooled = ((float(sd_a) ** 2 + float(sd_b) ** 2) / 2) ** 0.5
    n_eff = 2 / (1 / float(ne_a) + 1 / float(ne_b))
    # 少簇时关键值不是 1.96。用两个方案里较少的簇数决定关键值，否则
    # 「mdd 用的是 z、区间用的是 t」会让同一个文件里两条结论互相打架。
    k = min(int(a.get("n_personas") or 0), int(b.get("n_personas") or 0))
    crit = critical_value(k) if k else MDD_Z
    return round(crit * (2 ** 0.5) * pooled / (n_eff ** 0.5), 4)


def decide(stats: List[Dict[str, Any]], stability: Dict[str, Any],
           spread: float, threshold: Optional[float]) -> Dict[str, Any]:
    """Three-state ranking gate. Closed vocabulary, no hedging."""
    if len(stats) < 2:
        return {"status": "single_stimulus", "verdict": "禁止排名",
                "reason": "只有一个方案，排名无对象。"}
    if spread <= 0:
        return {"status": "no_ranking", "verdict": "禁止排名",
                "reason": "各方案均分完全相同，本次无法区分，只能报同档。"}
    if threshold is None:
        return {"status": "no_ranking", "verdict": "禁止排名",
                "reason": "可检测差异 mdd 不可计算（缺 sd 或 n_eff），无法判断差异是否可检出。"}
    if spread <= threshold:
        return {"status": "no_ranking", "verdict": "禁止排名",
                "reason": f"均分极差 {spread:.3f} ≤ 可检测差异 {threshold:.3f}，本次无法区分，"
                          "只能报同档。"}
    if not stability.get("available"):
        return {"status": "no_ranking", "verdict": "禁止排名",
                "reason": stability.get("note") or "排名稳定性不可用。"}
    best = max(stability["p_rank1"].values())
    if best >= RANK_RANKABLE:
        status, verdict = "rankable", "可排名"
        reason = f"P(rank1)={best:.2f} ≥ {RANK_RANKABLE}"
    elif best >= RANK_HEAD_ONLY:
        status, verdict = "head_only", "只报头部"
        reason = f"P(rank1)={best:.2f} 在 {RANK_HEAD_ONLY}–{RANK_RANKABLE} 之间，只报第一名与末位，其余同档"
    else:
        status, verdict = "no_ranking", "禁止排名"
        reason = f"P(rank1)={best:.2f} < {RANK_HEAD_ONLY}，第一名会换人，只能报同档"
    # Top-1 与 top-2 区间重叠时，即使 P(rank1) 够也不能写「A 高于 B」。
    ordered = sorted(stats, key=lambda s: -(s.get("mean") or 0))
    if len(ordered) >= 2 and status == "rankable":
        lo1, hi1 = ordered[0]["ci95"] or [None, None]
        lo2, hi2 = ordered[1]["ci95"] or [None, None]
        if None not in (lo1, hi1, lo2, hi2) and lo1 <= hi2 and lo2 <= hi1:
            status, verdict = "head_only", "只报头部"
            reason = "第一名与第二名的 ci95 重叠，不得写「高于」，只能报头部同档"
    return {"status": status, "verdict": verdict, "reason": reason}


def _avg_ranks(values: List[float]) -> List[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + j) / 2 + 1  # 并列取平均名次，Spearman 才是 tie-corrected
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def spearman(xs: List[float], ys: List[float]) -> Optional[float]:
    """Spearman via Pearson-on-average-ranks. None when undefined (n<3 或全并列)."""
    n = len(xs)
    if n != len(ys) or n < 3:
        return None
    rx, ry = _avg_ranks(xs), _avg_ranks(ys)
    mx, my = sum(rx) / n, sum(ry) / n
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    dx = sum((a - mx) ** 2 for a in rx)
    dy = sum((b - my) ** 2 for b in ry)
    if dx <= 0 or dy <= 0:
        return None
    return num / (dx * dy) ** 0.5


def run_contract(run_dir: Path) -> Dict[str, Any]:
    """Per-run fingerprint, same extraction as check_study's stimulus rows."""
    scores = read_json(run_dir / "05_scores" / "scores.json", {}) or {}
    meta = read_json(run_dir / "00_meta" / "run.json", {}) or {}
    manifest = read_json(run_dir / "04_interviews" / "manifest.json", None)
    manifest = manifest if isinstance(manifest, dict) else {}
    models = manifest.get("models")
    dialogue = manifest.get("dialogue")
    dialogue = dialogue if isinstance(dialogue, dict) else {}
    contract: Dict[str, Any] = {
        "personas_sha256": file_sha256(run_dir / "02_personas" / "personas.csv"),
        "questions_sha256": file_sha256(run_dir / "01_brief" / "questions.json"),
        "scale": scores.get("scale"),
        "embedding_model": scores.get("embedding_model"),
        "is_true_ssr": scores.get("is_true_ssr") is True,
        # 与 check_study 同口径：run.json 没写 id 时退到评分时实际用的 id
        "anchor_set_id": str(meta.get("anchor_set_id")
                             or scores.get("anchor_set_id") or ""),
        "anchor_sha256": str(scores.get("anchor_sha256") or ""),
        "guide_sha256": str(meta.get("guide_sha256") or ""),
    }
    if isinstance(models, dict) and models:
        canonical = json.dumps(models, sort_keys=True, ensure_ascii=False)
        contract["models_sha256"] = "sha256:" + hashlib.sha256(
            canonical.encode("utf-8")).hexdigest()
        contract["models"] = {str(k): v for k, v in models.items()}
    else:
        contract["models_sha256"] = None
        contract["models"] = None
    contract["moderator_model"] = str(dialogue.get("moderator_model") or "")
    return contract


def cross_gate(seg_rows: List[Dict[str, Any]], rho: Optional[float]) -> Dict[str, Any]:
    """Three-state cross-model gate. 封闭词表：模型稳健 / 仅方向稳健 / 依赖模型。"""
    if rho is None:
        return {"status": "not_assessable", "verdict": "无法评估",
                "reason": "分群 Spearman 不可计算（分群少于 3 个或某一侧均值全并列），"
                          "本次无法评估模型稳健性。"}
    if rho < CROSS_SPEARMAN_ROBUST:
        return {"status": "model_dependent", "verdict": "依赖模型",
                "reason": f"分群排序 Spearman={rho:.3f} < {CROSS_SPEARMAN_ROBUST}："
                          "排序本身随驱动模型变化。"}
    over = [r for r in seg_rows if abs(r["delta"]) > CROSS_LEVEL_SHIFT]
    if over:
        return {"status": "direction_only", "verdict": "仅方向稳健",
                "reason": f"Spearman={rho:.3f} ≥ {CROSS_SPEARMAN_ROBUST}，排序保持；"
                          f"{len(over)} 个分群均分漂移 > {CROSS_LEVEL_SHIFT}"
                          f"（最大 {max(abs(r['delta']) for r in over):.3f}），"
                          "绝对水平随模型漂移。"}
    return {"status": "model_robust", "verdict": "模型稳健",
            "reason": f"Spearman={rho:.3f} ≥ {CROSS_SPEARMAN_ROBUST} "
                      f"且全部分群漂移 ≤ {CROSS_LEVEL_SHIFT}。"}


def _model_counts(models: Dict[str, Any]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for v in models.values():
        key = str(v) if v else "(null)"
        counts[key] = counts.get(key, 0) + 1
    return counts


def run_cross_model(args: argparse.Namespace) -> int:
    run_a, run_b = Path(args.run_a), Path(args.run_b)
    for tag, d in (("A", run_a), ("B", run_b)):
        if not d.is_dir():
            raise SystemExit(f"--run-{tag.lower()} 目录不存在：{d}")
    ca, cb = run_contract(run_a), run_contract(run_b)

    problems: List[str] = []
    shared: Dict[str, Any] = {}
    for key in CONTRACT_KEYS:
        va, vb = ca[key], cb[key]
        if va != vb:
            problems.append(f"契约不一致[{key}]：A={va} B={vb}——"
                            "两次运行不是同一套设置，跨模型对照不成立。")
        else:
            shared[key] = va
    if ca["models_sha256"] is None or cb["models_sha256"] is None:
        problems.append(
            "至少一次运行没有模型分配记录（manifest.models 为空）："
            "跨模型对照要求两次运行的 models_sha256 都存在且不同；"
            "给 personas.csv 加 model 列并重跑 run_survey.py。")
    elif ca["models_sha256"] == cb["models_sha256"]:
        problems.append(
            "两次运行的模型分配完全相同（models_sha256 一致）："
            "这是同设置复刻，不是跨模型对照。")
    ma, mb = ca["moderator_model"], cb["moderator_model"]
    if ma and mb and ma != mb:
        problems.append(f"主持人模型不一致：A={ma} B={mb}——"
                        "主持人是测量工具的一部分，两臂必须同一主持人模型。")
    if problems:
        print("CROSS BLOCKED: " + " | ".join(problems), file=sys.stderr)
        return 2
    warnings: List[str] = []
    if not ma or not mb:
        warnings.append("至少一次运行未登记主持人模型（--moderator-model）："
                        "无法证明两臂主持人相同。")

    models_a: Dict[str, Any] = ca["models"] or {}
    models_b: Dict[str, Any] = cb["models"] or {}
    cl_a, cl_b = load_clusters(run_a), load_clusters(run_b)
    common = sorted(set(cl_a) & set(cl_b))
    dropped = {"run_a": sorted(set(cl_a) - set(cl_b)),
               "run_b": sorted(set(cl_b) - set(cl_a))}
    if any(dropped.values()):
        warnings.append(
            "有人设只在一次运行里有回答（"
            + "；".join(f"{k} 缺 {len(v)}" for k, v in dropped.items() if v)
            + "），配对与分群只用共有人设。")
    if len(common) < 2:
        print("CROSS BLOCKED: 共同人设不足 2 个，配对差没有可解释的对象。",
              file=sys.stderr)
        return 2

    def pmean(cl: Dict[str, List[float]], pid: str) -> float:
        vals = cl[pid]
        return sum(vals) / len(vals)

    paired: List[Dict[str, Any]] = []
    for pid in common:
        da, db = pmean(cl_a, pid), pmean(cl_b, pid)
        paired.append({"persona_id": pid, "n_a": len(cl_a[pid]),
                       "n_b": len(cl_b[pid]),
                       "mean_a": round(da, 4), "mean_b": round(db, 4),
                       "delta": round(da - db, 4)})
    same_model = sorted(pid for pid in common
                        if (models_a.get(pid) or None) == (models_b.get(pid) or None))
    if same_model:
        warnings.append(
            f"{len(same_model)} 个人设两次运行用了同一个模型（{'、'.join(same_model[:5])}）："
            "这些人对模型差异零信息。")

    abs_deltas = [abs(r["delta"]) for r in paired]
    overall = {
        "n_personas": len(common),
        "mean_a": round(sum(r["mean_a"] for r in paired) / len(paired), 4),
        "mean_b": round(sum(r["mean_b"] for r in paired) / len(paired), 4),
        "mean_delta": round(sum(r["delta"] for r in paired) / len(paired), 4),
        "max_abs_delta": round(max(abs_deltas), 4),
        "n_abs_over_line": sum(1 for d in abs_deltas if d > CROSS_LEVEL_SHIFT),
    }
    overall["share_abs_over_line"] = round(
        overall["n_abs_over_line"] / len(paired), 4)

    personas = load_personas(run_a)
    dims = [d.strip() for d in (args.dims or "").split(",") if d.strip()] or ["archetype"]
    buckets: Dict[str, List[str]] = {}
    for pid in common:
        row = personas.get(pid) or {}
        buckets.setdefault("/".join(bucket_value(d, row) for d in dims),
                           []).append(pid)
    seg_rows: List[Dict[str, Any]] = []
    for key in sorted(buckets):
        pids = buckets[key]
        sa = sum(pmean(cl_a, p) for p in pids) / len(pids)
        sb = sum(pmean(cl_b, p) for p in pids) / len(pids)
        seg_rows.append({"segment": key, "n_personas": len(pids),
                         "mean_a": round(sa, 4), "mean_b": round(sb, 4),
                         "delta": round(sa - sb, 4)})
    rho = spearman([r["mean_a"] for r in seg_rows], [r["mean_b"] for r in seg_rows])
    gate = cross_gate(seg_rows, rho)

    result = {
        "generated_at": now_iso(),
        "mode": "cross_model",
        "unit": "persona",
        "run_a": {"dir": str(run_a), "models_sha256": ca["models_sha256"],
                  "model_counts": _model_counts(models_a)},
        "run_b": {"dir": str(run_b), "models_sha256": cb["models_sha256"],
                  "model_counts": _model_counts(models_b)},
        "moderator_model": {"run_a": ma or None, "run_b": mb or None},
        "contract_shared": shared,
        "paired": paired,
        "unpaired": {k: v for k, v in dropped.items() if v},
        "overall": overall,
        "segments": {"dims": dims, "rows": seg_rows,
                     "spearman": round(rho, 4) if rho is not None else None},
        "gate": gate,
        "warnings": warnings,
        "thresholds": {
            "spearman_robust": CROSS_SPEARMAN_ROBUST,
            "spearman_robust_source": "项目实验拟衡线（2026-12-08 定），非文献值",
            "level_shift": CROSS_LEVEL_SHIFT,
            "level_shift_source": "项目实验线：分群均分漂移超过 0.2 个量表档视为模型效应不可忽略（2026-12-08 定）",
        },
        "note": "配对差与分群均值只覆盖这两次运行、这批人设；不外推到其他模型或人设库。",
    }
    out_path = Path(args.out) if args.out else run_a / "08_compare" / "cross_model.json"
    write_json(out_path, result)
    brief = {
        "status": "ok",
        "out": str(out_path),
        "n_personas": len(common),
        "segments_spearman": result["segments"]["spearman"],
        "overall": overall,
        "gate": gate,
    }
    print(json.dumps(brief, ensure_ascii=False))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Cross-stimulus statistics for one study / cross-model robustness.")
    ap.add_argument("--study-dir",
                    help="Study envelope dir (required without --cross-model)")
    ap.add_argument("--cross-model", action="store_true",
                    help="Compare the SAME setup run twice under different model assignments")
    ap.add_argument("--run-a", help="First run dir (with --cross-model)")
    ap.add_argument("--run-b", help="Second run dir (with --cross-model)")
    ap.add_argument("--dims", default="archetype",
                    help="Persona CSV columns used as segments for Spearman (cross-model only)")
    ap.add_argument("--out", help="Default: <study-dir>/08_compare/compare.json "
                                  "(cross-model: <run-a>/08_compare/cross_model.json)")
    ap.add_argument("--bootstrap", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=20261207)
    args = ap.parse_args()

    if args.cross_model:
        if args.study_dir:
            raise SystemExit("--cross-model 直接比较两个 run，不要与 --study-dir 混用")
        if not (args.run_a and args.run_b):
            raise SystemExit("--cross-model 需要 --run-a 与 --run-b")
        return run_cross_model(args)
    if not args.study_dir:
        raise SystemExit("--study-dir is required (or use --cross-model --run-a --run-b)")

    study_dir = Path(args.study_dir)
    study = read_json(study_dir / "study.json", None)
    if not isinstance(study, dict):
        raise SystemExit(f"study.json missing: {study_dir / 'study.json'}")

    check = check_study(study_dir)
    write_json(study_dir / "08_compare" / "study_check.json", check)
    if check["status"] != "ok":
        print("STUDY BLOCKED: " + " | ".join(check["problems"]), file=sys.stderr)
        return 2

    n_boot = max(int(args.bootstrap), 200)
    clusters: Dict[str, Dict[str, List[float]]] = {}
    stats: List[Dict[str, Any]] = []
    for stim in study.get("stimuli") or []:
        sid = str(stim.get("id") or "").strip()
        run_rel = str(stim.get("run_dir") or "").strip()
        run_dir = Path(run_rel)
        if not run_dir.is_absolute():
            run_dir = study_dir / run_rel
        clusters[sid] = load_clusters(run_dir)
        boot = cluster_bootstrap_ci(clusters[sid], n_boot, seed=args.seed)
        if boot is None:
            # 空方案没有簇可重抽。这里不索引 boot，否则报出来的是 TypeError，
            # 读者看不出"这个方案根本没回答"。
            print(f"STUDY BLOCKED: {sid} 的 scores.json 里没有可用回答，"
                  "没有回答就没有簇，跨方案统计不成立。", file=sys.stderr)
            return 2
        stats.append({
            "id": sid,
            "label": str(stim.get("label") or ""),
            "run_dir": run_rel,
            "n_responses": boot["n"],
            "n_personas": boot["n_clusters"],
            "n_eff": boot["n_eff"],
            "deff": boot["deff"],
            "rho": boot["rho"],
            "rho_source": boot["rho_source"],
            "mean": boot["mean"],
            "sd": boot["sd"],
            "ci95": boot["ci95"],
            "ci95_boot_only": boot["ci95_boot_only"],
            "ci_method": boot["ci_method"],
            "ci_widen_factor": boot["ci_widen_factor"],
            "mdd": boot["mdd"],
            "mdd_z": boot["mdd_z"],
        })

    stability = rank_stability(clusters, n_boot, args.seed)
    if stability.get("available"):
        for s in stats:
            s["p_rank1"] = stability["p_rank1"].get(s["id"])
            s["p_top2"] = stability["p_top2"].get(s["id"])

    # 配对的前提：同一个人设在每个方案里都有回答。少一个人设，配对重抽样就
    # 悄悄只用共有人设，这里的区间/样本量会和单方案 summary 对不上。
    common_ids = set.intersection(*[set(c) for c in clusters.values()]) if clusters else set()
    dropped = {sid: sorted(set(c) - common_ids) for sid, c in clusters.items()}
    pairing = {
        "n_common": len(common_ids),
        "by_stimulus": {s["id"]: s["n_personas"] for s in stats},
        "dropped": {k: len(v) for k, v in dropped.items() if v},
        "complete": not any(dropped.values()),
        "note": "配对只在共有人设上做；掉队的人设不进排名统计。",
    }
    warnings: List[str] = []
    if not pairing["complete"]:
        warnings.append(
            "有方案缺人设回答（" + "、".join(f"{k} 少 {v}" for k, v in pairing["dropped"].items())
            + "），配对排名只用共有人设，区间与单方案表可能不一致。")
    thin = [s["id"] for s in stats if s.get("ci_method") == "no_ci"]
    if thin:
        warnings.append(
            "方案 " + "、".join(thin) + " 只有 1 个独立人设：没有区间可估，"
            "ci95 为 null，这些方案之间不得宣称谁高谁低。")
    widened = [s["id"] for s in stats if s.get("ci_method") == "bootstrap_t_widened"]
    if widened:
        warnings.append(
            "方案 " + "、".join(widened) + " 的人设数少于 10：区间已按 t 分布放大、"
            "mdd 也改用 t 关键值，结论只能落在「同档」。")
    stats.sort(key=lambda s: -(s.get("mean") or 0))
    for i, s in enumerate(stats, start=1):
        s["rank_point"] = i

    pairs: List[Dict[str, Any]] = []
    for i in range(len(stats)):
        for j in range(i + 1, len(stats)):
            a, b = stats[i], stats[j]
            delta = round((a.get("mean") or 0) - (b.get("mean") or 0), 4)
            mdd = pair_mdd(a, b)
            lo1, hi1 = a.get("ci95") or [None, None]
            lo2, hi2 = b.get("ci95") or [None, None]
            overlap = None
            if None not in (lo1, hi1, lo2, hi2):
                overlap = bool(lo1 <= hi2 and lo2 <= hi1)
            distinct = bool(mdd is not None and abs(delta) >= mdd and overlap is False)
            pairs.append({
                "a": a["id"], "b": b["id"], "delta": delta,
                "ci95_overlap": overlap, "mdd": mdd,
                "call": "差异可检出" if distinct else "同档",
                "higher": a["id"] if distinct and delta > 0 else (b["id"] if distinct else None),
            })

    means = [s.get("mean") for s in stats if s.get("mean") is not None]
    spread = round(max(means) - min(means), 4) if len(means) >= 2 else 0.0
    extremes = pair_mdd(stats[0], stats[-1]) if len(stats) >= 2 else None
    gate = decide(stats, stability, spread, extremes)

    result = {
        "generated_at": now_iso(),
        "study_id": study.get("study_id") or study_dir.name,
        "unit": "persona",
        "n_stimuli": len(stats),
        "shared": check.get("shared"),
        "stimuli": stats,
        "rank_stability": stability,
        "pairing": pairing,
        "pairs": pairs,
        "spread": {
            "max_minus_min": spread,
            "threshold_mdd": extremes,
            "distinguishable": bool(extremes is not None and spread > 0 and spread > extremes),
        },
        "gate": gate,
        "warnings": warnings,
        "thresholds": {"rankable": RANK_RANKABLE, "head_only": RANK_HEAD_ONLY,
                       "mdd_z": MDD_Z,
                       "min_personas_for_rank": MIN_PERSONAS_FOR_RANK},
        "note": "配对重抽样：同一批人设同时评价所有方案。区间与 mdd 只覆盖人设间变异，"
                "不含真人抽样误差与锚定误差。",
    }
    out_path = Path(args.out) if args.out else study_dir / "08_compare" / "compare.json"
    write_json(out_path, result)
    brief = {
        "status": "ok",
        "compare": str(out_path),
        "n_stimuli": len(stats),
        "gate": gate,
        "spread": result["spread"],
        "n_eff": {s["id"]: s["n_eff"] for s in stats},
        "p_rank1": (stability or {}).get("p_rank1"),
    }
    print(json.dumps(brief, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
