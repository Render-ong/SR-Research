#!/usr/bin/env python3
"""Synthetic-vs-human calibration: 达成率 / Spearman / KS / MAPE + 偏差方向.

    python calibrate.py --synthetic 08_compare/compare.json --real 00_baseline/real.json \
        --out 09_calibration/calibration.json

只做四件事：把两边的方案配对、算四个指标、标明天花板从哪来、判一个四态结论。
不写「我们的模型很准」，不替报告写措辞。

天花板是这一层的分母：人类自己重测两次的排序相关才是可达上限。没有重测数据时
只能写 assumed，并标「需核实」——把假设写成实测，是整个校准层最容易犯的错。
"""

from __future__ import annotations

import argparse
import bisect
import json
import random
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from run_store import now_iso, read_json, write_json

ASSUMED_CEILING = 0.85
MIN_CONCEPTS = 4
HOLDOUT_MIN_CONCEPTS = 20
HOLDOUT_RATIO = 0.7
SPLIT_HALF_MIN_CONCEPTS = 10
SPLIT_HALF_BOOT = 2000
BIAS_TOLERANCE = 0.05

GATE = ((0.70, "通过"), (0.55, "有条件通过"), (0.40, "降级"), (None, "不通过"))

# 一份真人基准要能追溯到"谁、什么时候、怎么采的、多少人、谁复核过"。
# 缺任何一项，天花板就只能按假设值算——因为没人能证明这个分母是真的。
PROVENANCE_FIELDS = ("source", "method", "n_human", "collected_at", "reviewed_by")
MIN_HUMAN_N = 20


def check_provenance(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Is this human baseline a real one, or a file that merely looks like one?"""
    prov = raw.get("provenance")
    prov = prov if isinstance(prov, dict) else {}
    missing = [f for f in PROVENANCE_FIELDS if prov.get(f) in (None, "", [], {})]
    n_human = prov.get("n_human")
    try:
        n_human = int(n_human) if n_human is not None else None
    except (TypeError, ValueError):
        n_human = None
    return {
        "ok": not missing and n_human is not None and n_human >= MIN_HUMAN_N,
        "missing": missing,
        "n_human": n_human,
        "min_human_n": MIN_HUMAN_N,
        "source": str(prov.get("source") or ""),
        "method": str(prov.get("method") or ""),
        "collected_at": str(prov.get("collected_at") or ""),
        "reviewed_by": str(prov.get("reviewed_by") or ""),
        # 模板文件带这个标记：它可以当格式示例，永远不能当基准。
        "synthetic_example": prov.get("synthetic_example") is True,
        "rule": "source / method / n_human / collected_at / reviewed_by 五项齐全且 "
                f"n_human ≥ {MIN_HUMAN_N}，天花板才允许写成 measured。",
    }


def average_ranks(values: List[float]) -> List[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def pearson(x: List[float], y: List[float]) -> Optional[float]:
    n = len(x)
    if n < 2 or n != len(y):
        return None
    mx, my = sum(x) / n, sum(y) / n
    dx = [v - mx for v in x]
    dy = [v - my for v in y]
    sx = sum(v * v for v in dx) ** 0.5
    sy = sum(v * v for v in dy) ** 0.5
    if sx == 0 or sy == 0:
        return None
    return sum(a * b for a, b in zip(dx, dy)) / (sx * sy)


def spearman(x: List[float], y: List[float]) -> Optional[float]:
    return pearson(average_ranks(x), average_ranks(y))


def ks_statistic(a: List[float], b: List[float]) -> Optional[Dict[str, Any]]:
    """Two-sample KS on concept-level means (not on answer distributions)."""
    if len(a) < 2 or len(b) < 2:
        return None
    a, b = sorted(a), sorted(b)
    n1, n2 = len(a), len(b)
    d = 0.0
    for value in sorted(set(a) | set(b)):
        d = max(d, abs(bisect.bisect_right(a, value) / n1 - bisect.bisect_right(b, value) / n2))
    return {"statistic": round(d, 4), "n_synthetic": n1, "n_real": n2,
            "basis": "concept_mean",
            "note": "概念级均分的 KS，不是个体答案分布的 KS；只能当分布形状的粗检。"}


def split_half_ceiling(first: List[float], second: List[float],
                       seed: int = 20261207) -> Optional[Dict[str, Any]]:
    """Human test-retest ceiling via split-half + Spearman-Brown.

    Correlating two human waves on half the concepts estimates reliability at
    half length; Spearman-Brown lifts it back to full length. Below 10 concepts
    the estimate is too noisy to report, so the caller must use the assumption.
    """
    n = len(first)
    if n < SPLIT_HALF_MIN_CONCEPTS or n != len(second):
        return None
    rng = random.Random(seed)
    half = n // 2
    estimates = []
    for _ in range(SPLIT_HALF_BOOT):
        idx = list(range(n))
        rng.shuffle(idx)
        a, b = idx[:half], idx[half:2 * half]
        r1 = pearson([first[i] for i in a], [second[i] for i in a])
        r2 = pearson([first[i] for i in b], [second[i] for i in b])
        if r1 is not None and r2 is not None:
            estimates.append((r1 + r2) / 2)
    if not estimates:
        return None
    r_half = sum(estimates) / len(estimates)
    if r_half <= -1:
        return None
    full = 2 * r_half / (1 + r_half)
    return {
        "split_half_r": round(r_half, 4),
        "value": round(min(max(full, 0.0), 0.99), 4),
        "n_concepts": n,
        "n_boot": len(estimates),
        "method": "split_half_spearman_brown",
    }


def load_concepts(synthetic: Any) -> Dict[str, Dict[str, float]]:
    stimuli = synthetic.get("stimuli") if isinstance(synthetic, dict) else None
    if not isinstance(stimuli, list) or len(stimuli) < 2:
        raise SystemExit("--synthetic 必须是 compare_stimuli.py 产出的 compare.json（至少 2 个方案）")
    out: Dict[str, Dict[str, float]] = {}
    for stim in stimuli:
        sid = str(stim.get("id") or "")
        if not sid:
            continue
        entry: Dict[str, float] = {}
        # compare.json 里排序叫 rank_point；真人基准里叫 rank。名字不统一，
        # 下游只认 "rank" 的话「只给排序」的基准永远走不通。
        for src, dst in (("mean", "mean"), ("rank_point", "rank")):
            if stim.get(src) is None:
                continue
            try:
                entry[dst] = float(stim[src])
            except (TypeError, ValueError):
                continue
        out[sid] = entry
    return out


def load_real(path: Path) -> Tuple[Dict[str, Dict[str, float]], Dict[str, Dict[str, float]], Dict[str, Any]]:
    obj = read_json(path, None)
    if not isinstance(obj, dict) or not isinstance(obj.get("concepts"), list):
        raise SystemExit(f"--real 必须是 {{concepts:[{{id,mean|rank}}]}}：{path}")
    def index(items: List[Any]) -> Dict[str, Dict[str, float]]:
        out: Dict[str, Dict[str, float]] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            cid = str(item.get("id") or "")
            if not cid:
                continue
            entry = {}
            for key, label in (("mean", "mean"), ("rank", "rank")):
                if item.get(key) is None:
                    continue
                try:
                    entry[label] = float(item[key])
                except (TypeError, ValueError):
                    raise SystemExit(f"--real: concept {cid!r} 的 {key}={item[key]!r} 不是数字")
            out[cid] = entry
        return out
    retest = obj.get("retest")
    return index(obj["concepts"]), index(retest if isinstance(retest, list) else []), obj


def main() -> int:
    ap = argparse.ArgumentParser(description="Calibrate synthetic scores against a human baseline.")
    ap.add_argument("--synthetic", required=True, help="08_compare/compare.json")
    ap.add_argument("--real", required=True, help="Human baseline JSON")
    ap.add_argument("--out", required=True)
    ap.add_argument("--assumed-ceiling", type=float, default=ASSUMED_CEILING)
    ap.add_argument("--seed", type=int, default=20261207)
    args = ap.parse_args()

    synthetic = load_concepts(read_json(args.synthetic, None))
    real, retest, real_raw = load_real(Path(args.real))
    provenance = check_provenance(real_raw)
    if provenance["synthetic_example"]:
        raise SystemExit(
            "--real 是示例文件（provenance.synthetic_example=true）：它能当格式模板，"
            "不能当真人基准。换成真实采集的两波数据再校准。")

    common = sorted(set(synthetic) & set(real))
    missing = ["n_concepts"] if len(common) < MIN_CONCEPTS else []
    syn_values = [synthetic[c]["mean"] for c in common if "mean" in synthetic[c]]
    real_values = [real[c]["mean"] for c in common if "mean" in real[c]]
    use_means = len(syn_values) == len(common) and len(real_values) == len(common)

    if not use_means:
        syn_values = [synthetic[c].get("rank") for c in common]
        real_values = [real[c].get("rank") for c in common]
        if any(v is None for v in syn_values + real_values):
            raise SystemExit("两边都缺少可比的数值（mean 或 rank），无法校准")

    rho = spearman(syn_values, real_values) if len(common) >= 2 else None

    ceiling_detail = None
    retest_ids = [c for c in common if c in retest and "mean" in real[c] and "mean" in retest[c]]
    if provenance["ok"] and len(retest_ids) >= SPLIT_HALF_MIN_CONCEPTS:
        ceiling_detail = split_half_ceiling(
            [real[c]["mean"] for c in retest_ids],
            [retest[c]["mean"] for c in retest_ids], args.seed)
    if ceiling_detail:
        ceiling_value = ceiling_detail["value"]
        ceiling_source = "measured"
        ceiling_note = "由真人重测的对半拆分估计（Spearman-Brown 校正）。"
    elif len(retest_ids) >= SPLIT_HALF_MIN_CONCEPTS and not provenance["ok"]:
        ceiling_value = float(args.assumed_ceiling)
        ceiling_source = f"assumed_{ceiling_value:g}"
        ceiling_note = ("有重测数据，但基准缺来源信息（"
                        + "、".join(provenance["missing"] or ["n_human"])
                        + "），不能当实测天花板用；先补齐 provenance 再说。")
    else:
        ceiling_value = float(args.assumed_ceiling)
        ceiling_source = f"assumed_{ceiling_value:g}"
        ceiling_note = ("没有真人重测数据，按假设天花板计算，需核实。"
                        f"要 ≥{SPLIT_HALF_MIN_CONCEPTS} 个概念的两波真人数据才能改成 measured。")

    attainment = None
    if rho is not None and ceiling_value:
        attainment = round(rho / ceiling_value, 4)

    ks = None
    if use_means and len(common) >= 2:
        ks = ks_statistic([real[c]["mean"] for c in common],
                          [synthetic[c]["mean"] for c in common])

    mape = None
    bias = None
    if use_means:
        diffs = [synthetic[c]["mean"] - real[c]["mean"] for c in common]
        rel = [abs(d) / abs(real[c]["mean"]) for c, d in zip(common, diffs) if real[c]["mean"]]
        if rel:
            mape = round(sum(rel) / len(rel), 4)
        mean_diff = sum(diffs) / len(diffs)
        bias = {
            "mean_signed_error": round(mean_diff, 4),
            "direction": ("偏乐观" if mean_diff > BIAS_TOLERANCE
                          else ("偏悲观" if mean_diff < -BIAS_TOLERANCE else "无明显方向")),
            "tolerance": BIAS_TOLERANCE,
        }

    holdout: Dict[str, Any] = {"done": False, "note": "未做留出，样本内估计"}
    if use_means and len(common) >= HOLDOUT_MIN_CONCEPTS:
        rng = random.Random(args.seed)
        idx = list(range(len(common)))
        rng.shuffle(idx)
        cut = max(1, int(round(len(common) * HOLDOUT_RATIO)))
        train, test = idx[:cut], idx[cut:]
        rho_train = spearman([syn_values[i] for i in train], [real_values[i] for i in train])
        rho_test = spearman([syn_values[i] for i in test], [real_values[i] for i in test])
        holdout = {
            "done": True,
            "n_train": len(train), "n_test": len(test),
            "rho_train": round(rho_train, 4) if rho_train is not None else None,
            "rho_test": round(rho_test, 4) if rho_test is not None else None,
            "attainment_test": (round(rho_test / ceiling_value, 4)
                                if rho_test is not None and ceiling_value else None),
            "note": "结论以留出集为准；样本内 ρ 只是上界。",
        }

    missing_metrics = []
    if attainment is None:
        missing_metrics.append("attainment")
    if ks is None:
        missing_metrics.append("ks")
    if mape is None:
        missing_metrics.append("mape")
    if bias is None:
        missing_metrics.append("bias_direction")
    missing_metrics += [f"provenance.{field}" for field in provenance["missing"]]

    # 有留出就用留出判，样本内 ρ 只是上界；这条不写清，报告会拿上界当验收。
    gate_value = attainment
    gate_basis = "attainment"
    if holdout.get("done") and holdout.get("attainment_test") is not None:
        gate_value = holdout["attainment_test"]
        gate_basis = "attainment_holdout"

    gate_status = "未校准"
    gate_reason = ""
    if len(common) < MIN_CONCEPTS:
        gate_reason = f"可配对的概念只有 {len(common)} 个，少于 {MIN_CONCEPTS} 个，算不出可解释的排序相关。"
    elif gate_value is None:
        gate_reason = "Spearman 不可计算（一侧没有方差，或数值缺失），无法给出达成率。"
    elif gate_value > 1.0:
        # attainment > 1 不是好消息：它说明分母（天花板）估低了，或者过拟合。
        gate_status = "降级"
        gate_reason = (f"达成率 {gate_value:.2f} > 1（{gate_basis}）：分子超过了天花板本身，"
                       "说明天花板不可信（假设偏低或概念太少），不能按「通过」引用。")
    else:
        for threshold, label in GATE:
            if threshold is None or gate_value >= threshold:
                gate_status = label
                break
        gate_reason = (f"达成率 {gate_value:.2f}（{gate_basis}；ρ {rho:.2f} / "
                       f"天花板 {ceiling_value:.2f}）")

    warnings = []
    if MIN_CONCEPTS <= len(common) < 10:
        warnings.append(f"只用 {len(common)} 个概念配对，ρ 与达成率只能当方向参考，不能当验收结论。")
    if not provenance["ok"]:
        warnings.append("真人基准缺来源信息（缺 "
                        + "、".join(provenance["missing"] or ["n_human"])
                        + "）：既算不出实测天花板，也无法追溯，这份校准只能当内部参考。")
    if attainment is not None and attainment > 1.0:
        warnings.append(f"达成率 {attainment:.2f} > 1：合成排序比假设天花板还准，"
                        "说明天花板假设偏低、概念数太少或存在过拟合；先补真人重测再引用。")
    if holdout.get("done") and holdout.get("rho_test") is not None \
            and rho is not None and holdout["rho_test"] < rho - 0.15:
        warnings.append(f"留出 ρ {holdout['rho_test']:.2f} 比样本内 ρ {rho:.2f} 低 0.15 以上："
                        "存在过拟合，验收看留出值。")
    if bias and bias["direction"] != "无明显方向":
        warnings.append(f"合成分值整体{bias['direction']}（均值差 {bias['mean_signed_error']:+.2f}），"
                        "水平不可直接引用，只能用于排序。")

    result = {
        "generated_at": now_iso(),
        "study_id": (read_json(Path(args.synthetic), {}) or {}).get("study_id"),
        "real_source": str(real_raw.get("source") or provenance["source"] or args.real),
        "n_concepts": len(common),
        "concepts_dropped": sorted(set(synthetic) - set(real)),
        "metrics": {
            "spearman_rho": round(rho, 4) if rho is not None else None,
            "attainment": attainment,
            "ks": ks,
            "mape": mape,
            "bias": bias,
        },
        "ceiling": {"source": ceiling_source, "value": round(ceiling_value, 4),
                    "detail": ceiling_detail, "note": ceiling_note},
        "holdout": holdout,
        "completeness": {"complete": not missing_metrics and len(common) >= MIN_CONCEPTS,
                         "missing": missing_metrics + missing,
                         "rule": "四个指标缺一不完整：达成率 / Spearman / KS / MAPE+偏差方向"},
        "gate": {"status": gate_status, "basis": "attainment", "reason": gate_reason,
                 "thresholds": {"通过": 0.70, "有条件通过": 0.55, "降级": 0.40}},
        "calibration_status": "measured" if ceiling_source == "measured" else "assumed",
        "must_state_in_report": (
            ["本报告未做真人校准，达成率按假设天花板计算，需核实。"]
            if ceiling_source != "measured" else
            ["达成率的分母是真人重测的对半拆分天花板，不是 100%。"]
        ) + (["本次只做了样本内估计，未做留出。"] if not holdout["done"]
             else ["验收结论以留出集达成率为准，样本内 ρ 只是上界。"]),
        "warnings": warnings,
        "note": "校准只回答「合成排序与真人排序有多接近」；不回答「分值绝对值是否可信」。",
    }
    if not provenance["ok"]:
        result["must_state_in_report"].append(
            "真人基准缺来源信息，本报告的天花板按假设值计算，未做真实校准。")
    result["baseline_provenance"] = provenance
    result["gate"]["basis"] = gate_basis
    result["gate"]["value"] = (round(gate_value, 4) if gate_value is not None else None)
    result["gate"]["in_sample"] = attainment
    write_json(Path(args.out), result)
    brief = {k: result[k] for k in ("n_concepts", "metrics", "ceiling", "completeness", "gate")}
    brief["calibration"] = args.out
    print(json.dumps(brief, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
