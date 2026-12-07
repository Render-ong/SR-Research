#!/usr/bin/env python3
"""Cross-stimulus statistics for ONE study.

    python compare_stimuli.py --study-dir output/studies/<study_id>
    -> <study-dir>/08_compare/compare.json

只做：按人设整簇配对重抽样、每方案均值与区间、P(rank1)、可检测差异 mdd、
排名三态判定。不写结论、不写措辞、不写建议。

Why this is not `validate.py compare` or a for-loop over `run_store.py analyze`:
neither has the object "these N stimuli are one study", so neither can resample
the same personas across stimuli. Resampling independently would ignore the
pairing and make the rank-stability number meaningless.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from run_store import (
    MDD_Z,
    check_study,
    cluster_bootstrap_ci,
    clusters_from,
    critical_value,
    now_iso,
    read_json,
    write_json,
)

RANK_RANKABLE = 0.90
RANK_HEAD_ONLY = 0.70
MIN_PERSONAS_FOR_RANK = 10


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


def main() -> int:
    ap = argparse.ArgumentParser(description="Cross-stimulus statistics for one study.")
    ap.add_argument("--study-dir", required=True)
    ap.add_argument("--out", help="Default: <study-dir>/08_compare/compare.json")
    ap.add_argument("--bootstrap", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=20261207)
    args = ap.parse_args()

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
