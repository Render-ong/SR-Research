#!/usr/bin/env python3
"""Merge per-persona subagent results into one responses.json and audit them.

`run_survey.py` writes ONE task file per persona and tells each subagent to
save exactly one result file:

    {"persona_id": "p001",
     "answers": [{"replicate": 1,
                  "qa": [{"qid": "q1", "answer": "..."}, {"qid": "q2", "answer": "..."}],
                  "response": "..."}]}

`qa` is the per-question answer list; `response` is what the scorer reads.
When a subagent fills `qa` but no `response`, the response is spliced from the
canonical question order (never from the order the subagent happened to write).
A legacy result with only `response` is still accepted and simply produces one
`legacy` row in the QA matrix.

This script is the only merge point. It refuses to hand obviously broken or
contaminated answers to the SSR scorer:

  blocking (exit 2 with --strict): missing, empty, bare numeric rating,
                                   placeholder text
  warnings: too short/long, duplicate contributions, unknown persona,
            identical answers across personas, identical or near-duplicate
            replicates (same answer lightly reworded), answers not split by
            question, unknown or missing qid

The near-duplicate check uses character 3-gram Jaccard, which is cheap and
language-agnostic. It is a warning by default; --strict-diversity makes it
blocking as well.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Tuple

NUMERIC_ONLY = re.compile(r"^\s*[1-5]\s*(?:/\s*5|分)?\s*$")
WEB_MARK = "【核实过】"
DOMAIN_RE = re.compile(r"(?:https?://)?(?:www\.)?([a-z0-9][a-z0-9.-]+\.[a-z]{2,})", re.I)
MODE_LABELS = {
    "deliberate": "认真算账", "affective": "凭感觉", "herd": "跟风",
    "habit": "习惯", "constrained": "受限", "perfunctory": "敷衍",
}
UNCERTAIN_MARKS = ("未查到", "未联网")
# Same list as validate.py's weak_terms: generic words make "covered" always true.
GENERIC_TERMS = {"现在", "怎么", "什么", "这个", "那个", "多少", "事情", "东西", "情况",
                 "问题", "考虑", "觉得", "他们", "我们", "可以", "一个", "如果"}
PLACEHOLDERS = (
    "TODO", "todo", "待填", "待补充", "待完成", "placeholder", "PLACEHOLDER",
    "示例回答", "这里填写", "<response>", "...",
)


def norm_qid(value: Any) -> str:
    """Comparison key for a question id.

    Subagents routinely return `Q1`, `q 1`, `[q1]` or full-width `ｑ１` while the
    task file says `q1`. Comparing raw strings silently drops those answers
    (the slot becomes "missing", the answer becomes "unknown qid"), so every
    comparison goes through this key. The reported/canonical qid is always the
    skeleton's, never the normalised one.
    """
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return re.sub(r"[\s\u3000]+", "", text).strip("-_")


def text_of(value: Any) -> str:
    """Coerce a subagent field to text without inventing content.

    `str(None)` is "None" and `str({"a": 1})` is a Python repr; both used to
    pass the "answered" checks. Anything that is not a string/number means the
    field was not filled, so it becomes an empty string.
    """
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, (str, int, float)):
        return str(value)
    return ""


def normalize(text: str) -> str:
    """Whitespace/punctuation-insensitive form used for duplicate detection."""
    return re.sub(r"[\s\u3000，。、；：！？,.;:!?\"'“”‘’（）()【】\[\]…—-]+", "", text)


def shingles(text: str, size: int = 3) -> set:
    norm = normalize(text)
    if len(norm) < size:
        return {norm} if norm else set()
    return {norm[i:i + size] for i in range(len(norm) - size + 1)}


def overlap_ratio(a: str, b: str) -> float:
    sa, sb = shingles(a), shingles(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def load_skeleton(path: Path) -> List[Dict[str, Any]]:
    obj = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(obj, list) or not obj:
        raise SystemExit("responses skeleton must be a non-empty JSON array from run_survey.py")
    return obj


def answers_to_map(answers: Any) -> Dict[int, str]:
    """Normalise the answers field to {replicate: text}.

    `{"1": {"qa": [...], "response": "..."}}` is accepted too: the round is a
    dict, and scoring must read its `response`, not `str(dict)` (which used to
    send a Python repr to the scorer and still look "non-empty").
    """
    mapping: Dict[int, str] = {}
    if isinstance(answers, dict):
        for key, value in answers.items():
            try:
                rep = int(str(key))
            except (TypeError, ValueError):
                continue
            if isinstance(value, dict):
                mapping[rep] = text_of(value.get("response") or value.get("text"))
            else:
                mapping[rep] = text_of(value)
    elif isinstance(answers, list):
        for idx, entry in enumerate(answers, start=1):
            if isinstance(entry, dict):
                try:
                    rep = int(entry.get("replicate") or idx)
                except (TypeError, ValueError):
                    rep = idx
                mapping[rep] = text_of(entry.get("response") or entry.get("text"))
            else:
                mapping[idx] = text_of(entry)
    elif isinstance(answers, str):
        mapping[1] = answers
    return mapping


def extract_qa(entry: Any) -> List[Dict[str, str]]:
    """Normalise one round's per-question answers to [{qid, answer}].

    Tolerates a list of {qid, answer} objects, a plain {"q1": "..."} mapping,
    and a list of bare strings (which get positional ids). Never raises: a
    subagent that ignores the schema is a warning, not a crash.
    """
    if not isinstance(entry, dict):
        return []
    raw = entry.get("qa")
    if raw is None:
        raw = entry.get("questions_answers") or entry.get("per_question")
    rows: List[Dict[str, str]] = []
    if isinstance(raw, dict):
        for key, value in raw.items():
            qid = str(key).strip()
            if isinstance(value, dict):
                answer = value.get("answer") or value.get("text") or value.get("response")
            else:
                answer = value
            if qid:
                rows.append({"qid": qid, "answer": text_of(answer)})
    elif isinstance(raw, list):
        for idx, row in enumerate(raw, start=1):
            if isinstance(row, dict):
                qid = str(row.get("qid") or row.get("id") or row.get("question_id") or f"q{idx}").strip()
                answer = row.get("answer") or row.get("text") or row.get("response")
                if qid:
                    rows.append({"qid": qid, "answer": text_of(answer)})
            else:
                rows.append({"qid": f"q{idx}", "answer": text_of(row)})
    return rows


def qa_to_map(answers: Any) -> Dict[int, List[Dict[str, str]]]:
    """{replicate: [{qid, answer}]} for whichever shapes answers_to_map accepts."""
    mapping: Dict[int, List[Dict[str, str]]] = {}
    if isinstance(answers, dict):
        for key, value in answers.items():
            try:
                rep = int(str(key))
            except (TypeError, ValueError):
                continue
            rows = extract_qa(value)
            if rows:
                mapping[rep] = rows
    elif isinstance(answers, list):
        for idx, entry in enumerate(answers, start=1):
            if not isinstance(entry, dict):
                continue
            try:
                rep = int(entry.get("replicate") or idx)
            except (TypeError, ValueError):
                rep = idx
            rows = extract_qa(entry)
            if rows:
                mapping[rep] = rows
    return mapping


def parse_result(
    path: Path, expected_pids: set
) -> Tuple[str, Dict[int, str], Dict[int, List[Dict[str, str]]]]:
    """Return (persona_id, answers, qa) or raise ValueError with a readable reason."""
    obj = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(obj, dict):
        pid = str(obj.get("persona_id") or obj.get("id") or "").strip()
        if pid and "answers" in obj:
            return pid, answers_to_map(obj.get("answers")), qa_to_map(obj.get("answers"))
        if pid and "response" in obj:
            try:
                rep = int(obj.get("replicate") or 1)
            except (TypeError, ValueError):
                rep = 1
            return pid, {rep: str(obj.get("response") or "")}, {}
        if path.stem in expected_pids:
            return path.stem, answers_to_map(obj.get("answers", obj)), qa_to_map(obj.get("answers", obj))
        raise ValueError("no persona_id/answers field")
    if path.stem in expected_pids:
        return path.stem, answers_to_map(obj), qa_to_map(obj)
    raise ValueError("no persona_id/answers field")


def normalize_question_items(item: Dict[str, Any]) -> List[Dict[str, str]]:
    """The canonical question list for one skeleton entry (qid / text / criterion)."""
    raw = item.get("questions") or []
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    rows: List[Dict[str, str]] = []
    for idx, q in enumerate(raw, start=1):
        if isinstance(q, dict):
            qid = str(q.get("qid") or q.get("id") or f"q{idx}").strip()
            text = str(q.get("text") or q.get("question") or q.get("q") or "").strip()
            criterion = str(q.get("criterion") or q.get("cid") or "").strip()
        else:
            qid, text, criterion = f"q{idx}", str(q or "").strip(), ""
        if qid:
            rows.append({"qid": qid, "text": text, "criterion": criterion})
    return rows


def canonical_qa(items: List[Dict[str, str]], raw: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """Align a subagent's per-question answers to the canonical question list.

    Order and wording come from the skeleton, never from the subagent: that is
    what keeps the report appendix and the QA matrix comparable across 50
    personas. Missing questions keep an empty answer instead of vanishing, and
    qids are matched through norm_qid so `Q1`/`q 1`/`ｑ１` still land in q1.
    Only the skeleton's qid is written back.
    """
    if not items:
        return [{"qid": r["qid"], "question": "", "answer": r["answer"]} for r in raw]
    by_qid: Dict[str, str] = {}
    for row in raw:
        by_qid.setdefault(norm_qid(row["qid"]), row["answer"])
    return [
        {"qid": it["qid"], "question": it["text"], "answer": by_qid.get(norm_qid(it["qid"]), "")}
        for it in items
    ]


CSV_HEADER = [
    "persona_id", "replicate", "qid", "question", "criterion",
    "answer", "answer_chars", "answer_mode", "joint_members",
]
LEGACY_QUESTION = "（未按题拆分，整段回答）"


def write_qa_matrix(path: Path, skeleton: List[Dict[str, Any]]) -> int:
    """Write the per-question matrix (one row per question) and return its row count.

    Deterministic projection of responses.json, nothing computed here: the
    report appendix and Excel readers both need answers aligned by qid, and
    asking the model to retype hundreds of rows is how tables get corrupted.
    utf-8-sig so Excel opens Chinese without a manual import step.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = 0
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(CSV_HEADER)
        for item in skeleton:
            persona = item.get("persona") or {}
            pid = str(persona.get("id") or "?")
            try:
                rep = int(item.get("replicate") or 1)
            except (TypeError, ValueError):
                rep = 1
            mode = str(item.get("answer_mode") or "deliberate")
            members = ""
            if persona.get("joint"):
                members = "+".join(str(m) for m in (persona.get("members") or []))
            criteria = {q["qid"]: q["criterion"] for q in normalize_question_items(item)}
            qa = item.get("qa") or []
            if qa:
                for row in qa:
                    answer = text_of(row.get("answer"))
                    qid = str(row.get("qid") or "")
                    flat = " ".join(answer.split())
                    writer.writerow([
                        pid, rep, qid, str(row.get("question") or ""),
                        criteria.get(qid, ""), flat,
                        len(flat), mode, members,
                    ])
                    rows += 1
                continue
            text = str(item.get("response") or "").strip()
            if text:
                flat = " ".join(text.split())
                writer.writerow([
                    pid, rep, "legacy", LEGACY_QUESTION, "",
                    flat, len(flat), mode, members,
                ])
                rows += 1
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description="Collect per-persona interviews into responses.json.")
    parser.add_argument("--responses", required=True, help="Responses skeleton JSON from run_survey.py")
    parser.add_argument("--results-dir", required=True, help="Directory holding one result JSON per persona")
    parser.add_argument("--out", help="Merged responses JSON (default: overwrite --responses)")
    parser.add_argument("--audit-out", help="Optional path for the collection audit JSON")
    parser.add_argument("--plan", help="plan.json: adds criteria coverage, answer-mode and web-evidence checks")
    parser.add_argument("--min-chars", type=int, default=350, help="Minimum characters per answer")
    parser.add_argument("--max-chars", type=int, default=6000, help="Soft upper bound per answer")
    parser.add_argument("--max-replicate-overlap", type=float, default=0.75,
                        help="Flag a persona whose rounds share more than this share of 3-grams "
                             "(same answer lightly reworded). Set 1.01 to disable.")
    parser.add_argument("--strict-diversity", action="store_true",
                        help="Treat near-duplicate rounds as blocking (exit 2)")
    parser.add_argument("--strict", action="store_true", help="Exit 2 when any blocking problem is found")
    args = parser.parse_args()

    responses_path = Path(args.responses)
    results_dir = Path(args.results_dir)
    out_path = Path(args.out) if args.out else responses_path

    skeleton = load_skeleton(responses_path)

    plan: Dict[str, Any] = {}
    if args.plan:
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    criteria = ((plan.get("decision") or {}).get("criteria") or []) if plan else []
    web_required = bool((plan.get("answers") or {}).get("web_check")) if plan else False
    mode_by_key: Dict[Tuple[str, int], str] = {}
    floor_by_key: Dict[Tuple[str, int], int] = {}
    expected: Dict[Tuple[str, int], Dict[str, Any]] = {}
    for idx, item in enumerate(skeleton, start=1):
        pid = str((item.get("persona") or {}).get("id") or f"p{idx:03d}")
        try:
            rep = int(item.get("replicate") or 1)
        except (TypeError, ValueError):
            rep = 1
        expected[(pid, rep)] = item
        mode = str(item.get("answer_mode") or "deliberate")
        mode_by_key[(pid, rep)] = mode
        floor_by_key[(pid, rep)] = int(item.get("min_answer_chars") or args.min_chars)
    expected_pids = {pid for pid, _ in expected}

    if not results_dir.is_dir():
        raise SystemExit(f"results directory not found: {results_dir}")
    files = sorted(p for p in results_dir.glob("*.json") if p.is_file())
    if not files:
        raise SystemExit(f"no result files in {results_dir}; each subagent must write results/<persona_id>.json")

    filled: Dict[Tuple[str, int], str] = {}
    qa_by_key: Dict[Tuple[str, int], List[Dict[str, str]]] = {}
    sources: Dict[Tuple[str, int], str] = {}
    duplicate_keys: List[str] = []
    unknown_personas: List[str] = []
    unparsable: List[str] = []
    mismatched_files: List[str] = []
    qa_unknown_qid: List[str] = []
    qa_incomplete: List[str] = []

    known_qids: Dict[Tuple[str, int], List[str]] = {
        key: [norm_qid(q["qid"]) for q in normalize_question_items(item)]
        for key, item in expected.items()
    }
    qa_duplicate_qid = 0

    for path in files:
        try:
            pid, answers, qa_map = parse_result(path, expected_pids)
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError, OSError) as exc:
            unparsable.append(f"{path.name}: {exc}")
            continue
        if pid not in expected_pids:
            unknown_personas.append(f"{path.name}: {pid}")
            continue
        if path.stem in expected_pids and path.stem != pid:
            mismatched_files.append(f"{path.name}: declares {pid}")
        for rep, text in answers.items():
            key = (pid, rep)
            if key not in expected:
                unknown_personas.append(f"{path.name}: unknown replicate {pid}#{rep}")
                continue
            if key in filled:
                duplicate_keys.append(f"{pid}#{rep} also in {path.name}")
                continue
            rows = qa_map.get(rep) or []
            if rows:
                # Same question twice: keep the first answer, count the rest.
                qa_duplicate_qid += len(rows) - len({norm_qid(r["qid"]) for r in rows})
                if not (text or "").strip():
                    # A subagent that only filled qa still gets scored. Splice in
                    # SKELETON order through canonical_qa: joining the raw rows
                    # used to let unknown qids into the scored text and let a
                    # shuffled list change what the scorer saw.
                    aligned = canonical_qa(normalize_question_items(expected[key]), rows)
                    text = "\n\n".join(q["answer"] for q in aligned if q["answer"].strip())
            filled[key] = text
            sources[key] = path.name
            if not rows:
                continue
            qa_by_key[key] = rows
            canonical = known_qids.get(key) or []
            for row in rows:
                if canonical and norm_qid(row["qid"]) not in canonical:
                    qa_unknown_qid.append(f"{pid}#{rep}: {row['qid']}")
            if canonical:
                answered = {norm_qid(r["qid"]) for r in rows if r["answer"].strip()}
                for qid in canonical:
                    if qid not in answered:
                        qa_incomplete.append(f"{pid}#{rep}: {qid}")

    missing = [f"{pid}#{rep}" for (pid, rep) in sorted(expected) if (pid, rep) not in filled]
    empty: List[str] = []
    too_short: List[str] = []
    too_long: List[str] = []
    numeric_only: List[str] = []
    placeholders: List[str] = []

    for key, text in sorted(filled.items()):
        label = f"{key[0]}#{key[1]}"
        stripped = (text or "").strip()
        if not stripped:
            empty.append(label)
            continue
        if NUMERIC_ONLY.match(stripped):
            numeric_only.append(label)
            continue
        if any(marker in stripped for marker in PLACEHOLDERS) and len(stripped) < 200:
            placeholders.append(label)
            continue
        # run_survey 已把 perfunctory 的三分之一下限算进骨架的 min_answer_chars，
        # 这里直接用，不能再除一次（否则 900 字下限会被按 120 字放过）。
        floor = floor_by_key.get(key, args.min_chars)
        if len(stripped) < floor:
            too_short.append(f"{label} ({len(stripped)} chars / floor {floor})")
        if len(stripped) > args.max_chars:
            too_long.append(f"{label} ({len(stripped)} chars)")

    # Copy-paste leakage across personas. Joint-group entries are exempt: their
    # members also answer solo tasks, so overlap is expected, not leakage.
    # The exemption keys off the task entry's joint flag (written by
    # run_survey --joint-groups); a persona column named "joint" cannot fake it.
    joint_keys = {
        (pid, rep) for (pid, rep), item in expected.items()
        if item.get("joint") is True or (item.get("persona") or {}).get("joint") is True
    }
    joint_pids = {pid for pid, _ in joint_keys}
    by_text: Dict[str, List[str]] = defaultdict(list)
    for key, text in filled.items():
        if key in joint_keys:
            continue
        norm = normalize(text)
        if len(norm) >= 40:
            by_text[norm].append(f"{key[0]}#{key[1]}")
    duplicated_across: List[List[str]] = []
    for labels in by_text.values():
        if len({label.split("#")[0] for label in labels}) > 1:
            duplicated_across.append(sorted(labels))

    # Joint entries are exempt from the cross-persona check, but a joint answer
    # that is a verbatim copy of one member's solo answer is still a red flag.
    joint_member_overlap: List[str] = []
    for key in sorted(joint_keys):
        joint_text = filled.get(key, "")
        if len(normalize(joint_text)) < 80:
            continue
        for (pid, rep), text in filled.items():
            if pid in joint_pids or len(normalize(text)) < 80:
                continue
            ratio = overlap_ratio(joint_text, text)
            if ratio >= 0.95:
                joint_member_overlap.append(f"{key[0]}#{key[1]} ~ {pid}#{rep} ({ratio:.0%})")

    # Zero-variance and near-duplicate replicates.
    identical_replicates: List[str] = []
    replicate_overlaps: List[Tuple[str, int, int, float]] = []
    for pid in sorted(expected_pids):
        reps = sorted(rep for (p, rep) in filled if p == pid)
        if len(reps) < 2:
            continue
        norms = {normalize(filled[(pid, rep)]) for rep in reps}
        if len(norms) == 1:
            identical_replicates.append(pid)
        for i, rep_a in enumerate(reps):
            for rep_b in reps[i + 1:]:
                text_a, text_b = filled[(pid, rep_a)], filled[(pid, rep_b)]
                if len(normalize(text_a)) < 80 or len(normalize(text_b)) < 80:
                    continue
                replicate_overlaps.append((pid, rep_a, rep_b, overlap_ratio(text_a, text_b)))

    near_duplicate_replicates = [
        f"{pid}#{a}~{b} ({ratio:.0%})"
        for pid, a, b, ratio in replicate_overlaps
        if ratio >= args.max_replicate_overlap
    ]
    diversity = {
        "n_pairs_checked": len(replicate_overlaps),
        "mean_replicate_overlap": round(
            sum(r for _, _, _, r in replicate_overlaps) / len(replicate_overlaps), 4
        ) if replicate_overlaps else None,
        "max_replicate_overlap": round(
            max((r for _, _, _, r in replicate_overlaps), default=0.0), 4
        ) if replicate_overlaps else None,
        "near_duplicate_replicates": near_duplicate_replicates,
        "threshold": args.max_replicate_overlap,
        "note": "3-gram Jaccard 重合度；越接近 1 说明多轮回答只是换了措辞，稳定性会被高估。",
    }

    blocking = bool(missing or empty or numeric_only or placeholders)
    # 这些是"管线之外的数据"：未知人设/未知轮次（典型是带 --joint-groups 跑完、
    # --resume 时忘了再带，整组被静默丢掉）、无法解析的结果文件、跨人设逐字复制。
    # 都只在 --strict 下阻断，否则只告警，避免历史档案被追溯性判死。
    strict_issues = {
        "unknown_personas": unknown_personas,
        "unparsable": unparsable,
        "duplicated_across_personas": duplicated_across,
    }
    if args.strict and any(strict_issues.values()):
        blocking = True
    warnings: List[str] = []
    if too_short:
        warnings.append(
            f"{len(too_short)} 条回答低于各自字数下限，信息量可能不足："
            + "；".join(too_short[:3]))
    if too_long:
        warnings.append(f"{len(too_long)} 条回答超过 {args.max_chars} 字，可能夹带无关内容。")
    if duplicated_across:
        warnings.append(
            f"{len(duplicated_across)} 组不同人设的回答文本完全相同，疑似复制/串扰；"
            "这几个人不得进入结论引用（--strict 会直接阻断）。")
    if identical_replicates:
        warnings.append(f"{len(identical_replicates)} 个人设的多轮回答完全一致，稳定性指标会失真。")
    if near_duplicate_replicates:
        warnings.append(
            f"{len(near_duplicate_replicates)} 组多轮回答高度雷同（3-gram 重合 ≥ "
            f"{args.max_replicate_overlap:.0%}），说明这几个人设换了措辞但没换视角，建议重跑。"
        )
        if args.strict_diversity:
            blocking = True
    if joint_member_overlap:
        warnings.append(
            f"{len(joint_member_overlap)} 处联合组回答与某个成员的单独回答几乎逐字相同："
            + "；".join(joint_member_overlap[:3])
            + "。联合访谈应该是协商后的新文本，不是复制成员原话。")
    if duplicate_keys:
        warnings.append(f"{len(duplicate_keys)} 个 persona×replicate 被多个文件重复提供，已保留第一份。")
    if unknown_personas:
        warnings.append(
            f"{len(unknown_personas)} 条记录不属于本次骨架，已忽略："
            + "；".join(unknown_personas[:3])
            + "。若这是联合组（J*），说明本轮骨架没带 --joint-groups，整组分数会丢失。")
    if mismatched_files:
        warnings.append(f"{len(mismatched_files)} 个结果文件名与内部 persona_id 不一致。")
    n_with_qa = sum(1 for key in qa_by_key if key in expected)
    n_missing_qa = len([key for key in expected if key in filled]) - n_with_qa
    if n_missing_qa > 0:
        warnings.append(
            f"{n_missing_qa} 条回答没有按题拆分（只给了整段 response），"
            "问答矩阵已回落到 legacy 行；要让附录按题展开，需让子代理按任务文件写 qa[]。")
    if qa_incomplete:
        warnings.append(
            f"{len(qa_incomplete)} 个题目没有作答（已是空 answer，不是缺失）："
            + "；".join(qa_incomplete[:5]))
    if qa_unknown_qid:
        warnings.append(
            f"{len(qa_unknown_qid)} 条 qa 的题号不在问题清单里，已丢弃："
            + "；".join(qa_unknown_qid[:5]))
    if qa_duplicate_qid:
        warnings.append(
            f"{qa_duplicate_qid} 条 qa 用了重复题号，只保留第一条答案。")
    if unparsable:
        warnings.append(
            f"{len(unparsable)} 个结果文件无法解析，已跳过：" + "；".join(unparsable[:3]))

    for item in skeleton:
        pid = str((item.get("persona") or {}).get("id") or "?")
        try:
            rep = int(item.get("replicate") or 1)
        except (TypeError, ValueError):
            rep = 1
        key = (pid, rep)
        text = filled.get(key, "")
        item["response"] = text
        raw_qa = qa_by_key.get(key)
        # Unconditional assignment: on a re-run, leaving the previous run's qa
        # in place makes the matrix disagree with the new response.
        item["qa"] = canonical_qa(normalize_question_items(item), raw_qa) if raw_qa else []
        if text:
            item["interview_source"] = f"subagent:{sources.get(key, '')}"
        else:
            item.pop("interview_source", None)

    # --- plan-bound checks: criteria / response modes / web evidence -------
    criteria_report: Dict[str, Any] = {"enabled": bool(criteria)}
    if criteria:
        rows: List[Dict[str, Any]] = []
        for c in criteria:
            cid = str(c.get("id") or "")
            label = str(c.get("label") or cid)
            # 通用词会让"覆盖"永远为真，和 validate.weak_terms 保持同一口径：
            # 只保留这期材料里才会出现的词。
            terms = [str(t) for t in (c.get("terms") or [])
                     if len(str(t)) >= 2 and str(t) not in GENERIC_TERMS]
            if not terms:
                rows.append({"id": cid, "label": label, "n_answers": 0,
                             "covered": False,
                             "note": "terms 为空或全是通用词，无法做覆盖检查",
                             "answers": []})
                continue
            touched = [f"{pid}#{rep}" for (pid, rep), text in sorted(filled.items())
                       if any(t in text for t in terms)]
            rows.append({"id": cid, "label": label, "n_answers": len(touched),
                         "covered": bool(touched), "answers": touched[:8]})
        criteria_report.update({
            "items": rows,
            "n_covered": sum(1 for r in rows if r["covered"]),
            "n_total": len(rows),
            "uncovered": [r["label"] for r in rows if not r["covered"]],
        })
        if criteria_report["uncovered"]:
            warnings.append("判据没人谈到：" + "、".join(criteria_report["uncovered"]))

    modes_report: Dict[str, Any] = {"enabled": bool(plan)}
    if plan:
        counts: Dict[str, int] = defaultdict(int)
        for (pid, rep), text in filled.items():
            if not text.strip():
                continue
            counts[mode_by_key.get((pid, rep), "deliberate")] += 1
        assigned = {m: sum(1 for v in mode_by_key.values() if v == m) for m in MODE_LABELS}
        modes_report.update({
            "n_with_answer": sum(counts.values()),
            "assigned": {MODE_LABELS[k]: v for k, v in assigned.items() if v},
            "answered": {MODE_LABELS[k]: v for k, v in counts.items()},
            "perfunctory": counts.get("perfunctory", 0),
        })
        if counts and not any(m != "deliberate" for m in counts):
            warnings.append("计划要求非理性作答，但实际全部是认真算账型；检查模式是否注入任务文件")

    web_report: Dict[str, Any] = {"enabled": web_required}
    if web_required:
        checked = not_found = no_tool = unverified = missing = 0
        unverified_rows: List[str] = []
        for (pid, rep), text in sorted(filled.items()):
            if not text.strip():
                continue
            if WEB_MARK in text:
                checked += 1
                tail = text.split(WEB_MARK, 1)[1].split("\n", 1)[0]
                if not DOMAIN_RE.search(tail):
                    unverified += 1
                    unverified_rows.append(f"{pid}#{rep}")
            elif any(m in text for m in UNCERTAIN_MARKS):
                not_found += 1
            elif "联网" in text or "搜索" in text:
                no_tool += 1
            else:
                missing += 1
        web_report.update({
            "n_checked": checked, "n_not_found": not_found, "n_no_tool": no_tool,
            "n_claimed_unverified": unverified, "n_missing_marker": missing,
            "unverified": unverified_rows,
            "note": "【核实过】必须带来源域名，否则单列为疑似编造；未查到/未联网是诚实答案，不算失败。",
        })
        if unverified:
            warnings.append(f"{unverified} 条回答声称核实却给不出来源，已单列")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(skeleton, ensure_ascii=False, indent=2), encoding="utf-8")

    # One path, always written: verify checks this file against responses.json,
    # so an "off" switch could only produce archives that can never pass.
    qa_path = out_path.parent / "qa_matrix.csv"
    qa_rows = write_qa_matrix(qa_path, skeleton)

    first_item = next(iter(expected.values()), {})
    qa_report = {
        "enabled": n_with_qa > 0,
        "n_entries_with_qa": n_with_qa,
        "n_entries_missing_qa": n_missing_qa,
        "n_questions": len(normalize_question_items(first_item)),
        "csv": str(qa_path),
        "rows": qa_rows,
        "qa_incomplete": qa_incomplete,
        "qa_unknown_qid": qa_unknown_qid,
        "n_duplicate_qid": qa_duplicate_qid,
        "note": "qa 是逐题回答；response 是评分输入，子代理没给时脚本按骨架题序拼接。",
    }

    status = "ok"
    if blocking:
        status = "incomplete" if (missing or empty) else "invalid"

    audit = {
        "status": status,
        "n_expected": len(expected),
        "n_filled": len([k for k in filled if k in expected]),
        "n_personas": len(expected_pids),
        "results_dir": str(results_dir),
        "files": [p.name for p in files],
        "missing": missing,
        "empty": empty,
        "numeric_only": numeric_only,
        "placeholders": placeholders,
        "too_short": too_short,
        "too_long": too_long,
        "duplicate_keys": duplicate_keys,
        "unknown_personas": unknown_personas,
        "mismatched_files": mismatched_files,
        "unparsable": unparsable,
        "duplicated_across_personas": duplicated_across,
        "joint_member_overlap": joint_member_overlap,
        "strict_issues": {k: v for k, v in strict_issues.items() if v},
        "identical_replicates": identical_replicates,
        "near_duplicate_replicates": near_duplicate_replicates,
        "diversity": diversity,
        "criteria": criteria_report,
        "response_modes": modes_report,
        "web_check": web_report,
        "qa": qa_report,
        "warnings": warnings,
        "note": "每条回答都由一个独立子代理单独产出；这里只做汇总与体检，不改写任何回答内容。",
    }

    if args.audit_out:
        audit_path = Path(args.audit_out)
        audit_path.parent.mkdir(parents=True, exist_ok=True)
        audit_path.write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(audit, ensure_ascii=False))
    if blocking and args.strict:
        print(
            "collection failed: fix missing/empty/numeric/placeholder answers, "
            "results that do not belong to this skeleton (unknown persona id or replicate; "
            "missing --joint-groups?), unparsable files, and verbatim copies across personas "
            "(near-duplicate rounds additionally require --strict-diversity) before scoring",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
