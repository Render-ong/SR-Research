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
import hashlib
import json
import re
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

NUMERIC_ONLY = re.compile(r"^\s*[1-5]\s*(?:/\s*5|分)?\s*$")
WEB_MARK = "【核实过】"
DOMAIN_RE = re.compile(r"(?:https?://)?(?:www\.)?([a-z0-9][a-z0-9.-]+\.[a-z]{2,})", re.I)
MODE_LABELS = {
    "deliberate": "认真算账", "affective": "凭感觉", "herd": "跟风",
    "habit": "习惯", "constrained": "受限", "perfunctory": "敷衍",
    "refusing": "拒答",
}
# 必须与 run_survey.py 的 REFUSAL_CAP 一致（tests/test_pipeline.py 有断言）。
# 这里只用它来数"谁拒超了"，不判对错：真拒了是事实，不该被脚本抹平。
REFUSAL_CAP = 2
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
    "answer", "answer_chars", "answer_mode", "joint_members", "probe_level",
]
LEGACY_QUESTION = "（未按题拆分，整段回答）"

# ---------------------------------------------------------------------------
# 对话模式：transcript 封存、响应派生、探测账本
#
# 主持人写 transcript 时不写 prev——LLM 算不出 sha256，手写的链必然对不上。
# 所以链由这里封存：第一次 collect 时按实际行内容补齐 prev 并原地重写，
# 之后任何手改都会让链断掉（validate.py interview 会拦）。
# 代价要写清：封存之前的历史无法回溯发现（那时还没有链）。
# ---------------------------------------------------------------------------

TRANSCRIPT_NAME = re.compile(r"^(?P<pid>.+?)__w(?P<wave>\d+)\.jsonl$")
# 一份 turn 应有的字段。封存不再按这份白名单挑（那会抹掉主持人多写的字段），
# 这里只作为契约留档；缺字段由 validate.py interview 判枚举与映射时报出来。
TRANSCRIPT_FIELDS = ("speaker", "kind", "ask_id", "qid", "topic_id",
                     "probe_level", "refused", "text")


def _sha_line(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _seal_line(row: Dict[str, Any], prev: str) -> str:
    """sort_keys：同一内容永远序列化成同一串，哈希才可复现。

    除了 `prev` 之外**保留所有键**。早期版本按白名单挑字段，结果主持人多写的
    一个 `note`/`ts` 会在封存时被静默抹掉——封存是给记录加锁，不是改记录。
    """
    payload = {k: v for k, v in row.items() if k != "prev"}
    payload["prev"] = prev
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def seal_transcript(path: Path) -> Dict[str, Any]:
    """读一份 transcript，必要时补哈希链并写回。

    四态：
    - already_sealed：每行 prev 都与上一行实际哈希一致，不动文件；
    - sealed：所有行都没有 prev（主持人按任务卡写的），补齐并重写；
    - sealed（续写）：前缀已封存且自洽、尾部没有 prev——访谈中途跑过一次
      collect，主持人又接着往下写。只给尾部补链，已封存的行一个字节都不动；
    - broken：已封存段对不上，或"有 prev、无 prev"交替出现——有人改过，不猜。

    续写这一态不是为了宽容，是为了不毁档案：中途 collect 一次就把整场判死，
    等于这套管线只能一次跑完，断点续跑（run_survey 本来就支持）直接作废。
    """
    raw_lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    rows: List[Dict[str, Any]] = []
    parse_errors: List[str] = []
    for lineno, raw in enumerate(raw_lines, start=1):
        try:
            row = json.loads(raw)
        except json.JSONDecodeError as exc:
            parse_errors.append(f"{path.name}:{lineno}: {exc}")
            continue
        if not isinstance(row, dict):
            parse_errors.append(f"{path.name}:{lineno}: 不是对象")
            continue
        rows.append(row)
    result: Dict[str, Any] = {"file": path.name, "rows": rows, "parse_errors": parse_errors}
    if parse_errors:
        result["status"] = "broken"
        result["reason"] = "有行无法解析"
        return result
    if not rows:
        result["status"] = "broken"
        result["reason"] = "空文件"
        return result

    # 判"有没有写过 prev"看键在不在，不看值真不真：链的第一行 prev 本来就是空串，
    # 按真值数会把它当成"没写"，于是已封存的档案再跑一次 collect 就报 broken——
    # 那等于每次重跑都必须先删档案，断点续跑直接失效。
    unsealed_at = [idx for idx, row in enumerate(rows) if "prev" not in row]
    if not unsealed_at:
        prev = ""
        for idx, row in enumerate(rows, start=1):
            if str(row.get("prev") or "") != prev:
                result["status"] = "broken"
                result["reason"] = f"第 {idx} 行 prev 与上一行实际哈希不符"
                return result
            prev = _sha_line(raw_lines[idx - 1])
        result.update({"status": "already_sealed",
                       "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
        return result

    sealed_prefix = unsealed_at[0]
    if sealed_prefix == 0:
        # 整份都没封存：从空串开始，全量封存。
        tail = rows
        prev = ""
        prefix_raw: List[str] = []
    else:
        # 一有"后面又出现 prev"就是插入/删行，不是续写，不猜。
        if any("prev" in row for row in rows[sealed_prefix:]):
            result["status"] = "broken"
            result["reason"] = (f"第 {sealed_prefix + 1} 行没有 prev，但它后面又有："
                                "封存后被插入或删改过")
            return result
        prev = ""
        for idx, row in enumerate(rows[:sealed_prefix], start=1):
            if str(row.get("prev") or "") != prev:
                result["status"] = "broken"
                result["reason"] = f"第 {idx} 行 prev 与上一行实际哈希不符"
                return result
            prev = _sha_line(raw_lines[idx - 1])
        tail = rows[sealed_prefix:]
        # 已封存的前缀按原字节保留：封存是加锁，不改历史。
        prefix_raw = raw_lines[:sealed_prefix]

    appended: List[str] = []
    for row in tail:
        raw = _seal_line(row, prev)
        appended.append(raw)
        prev = _sha_line(raw)
    # newline="\n"：Windows 上 write_text 默认把 \n 翻成 \r\n。链本身按行内容算（读时
    # 通用换行会归一），所以 CRLF 不会断链；但文件级 sha256 会随平台变，同一份档案
    # 在 Windows 封存、在 Linux 校验就会出现两个不同的指纹。档案是要跨机器看的证据。
    path.write_text("\n".join(prefix_raw + appended) + "\n", encoding="utf-8", newline="\n")
    for row, raw in zip(tail, appended):
        row.update(json.loads(raw))
    result.update({"status": "sealed", "appended": len(appended),
                   "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    return result


def derive_from_transcript(rows: List[Dict[str, Any]],
                           question_items: List[Dict[str, str]]) -> Dict[str, Any]:
    """把一场对话折成 response + 逐题 qa。

    一个 qid 的所有追问并入同一题（qa 是按题对齐的），response 是全部
    respondent 原话按 turn 顺序拼接——两处都不改写一个字，评分口径不变。
    """
    qid_order = [str(it["qid"]) for it in question_items]
    text_by_qid: Dict[str, List[str]] = {}
    level_by_qid: Dict[str, int] = {}
    refused_qids: set = set()
    said: List[str] = []
    for row in sorted(rows, key=lambda r: r.get("turn") or 0):
        if str(row.get("speaker")) != "respondent":
            continue
        qid = str(row.get("qid") or "")
        text = str(row.get("text") or "").strip()
        if row.get("refused") is True:
            if qid:
                refused_qids.add(qid)
            continue
        if not text:
            continue
        said.append(text)
        if qid:
            text_by_qid.setdefault(qid, []).append(text)
            level = row.get("probe_level")
            level_by_qid[qid] = max(level_by_qid.get(qid, 0),
                                    level if isinstance(level, int) else 0)
    qa: List[Dict[str, Any]] = []
    for item in question_items:
        qid = str(item["qid"])
        joined = "\n".join(text_by_qid.get(qid) or [])
        entry: Dict[str, Any] = {"qid": qid, "question": item.get("text", ""), "answer": joined}
        if qid in level_by_qid:
            entry["probe_level"] = level_by_qid[qid]
        qa.append(entry)
    return {
        "response": "\n\n".join(said),
        "qa": qa,
        "refused_qids": sorted(refused_qids),
        "probe_level": level_by_qid,
    }


def build_coverage(guide: Optional[Dict[str, Any]],
                   per_persona: Dict[str, Dict[str, Any]],
                   min_chars_by_persona: Dict[str, int],
                   chain_files: Dict[str, str],
                   chain_ok: bool) -> Dict[str, Any]:
    """探测账本：by_topic 四态 + totals + 逐文件哈希链。

    status 的判据全部是机械的：没有 respondent turn → unasked；有 refused 标记且
    整题没有内容 → refused；净字数低于该人设的门槛、或有长回答却零追问 → thin；
    其余 covered。'问得好不好'不在这里。
    """
    topic_ids: List[str] = []
    topic_label: Dict[str, str] = {}
    qid_topic: Dict[str, str] = {}
    if guide:
        for topic in guide.get("topics") or []:
            tid = str(topic.get("topic_id") or "")
            if not tid:
                continue
            topic_ids.append(tid)
            topic_label[tid] = str(topic.get("label") or "")
            for qid in topic.get("main_qids") or []:
                qid_topic[str(qid)] = tid

    by_topic: Dict[str, Any] = {
        tid: {"asked": False, "main_turns": 0, "probe_level_reached": 0,
              "respondent_chars": 0, "status": "unasked", "refusal_turns": [],
              "persona_status": {}, "thin_personas": [], "refused_personas": [],
              "label": topic_label.get(tid, "")}
        for tid in topic_ids
    }
    # 每个 topic 下每题各判一次，最后取"最差"的那题作为 topic 状态：
    # 一问答得好、另一问被敷衍，折成 covered 就是骗人。
    topic_status: Dict[str, List[str]] = {tid: [] for tid in topic_ids}
    totals = {"turns": 0, "exchanges": 0, "probes": 0, "refusals": 0,
              "topics_total": 0, "topics_with_gap": 0,
              "topics_covered": 0, "topics_thin": 0, "topics_refused": 0,
              "topics_unasked": 0}
    derived_from: List[str] = []
    rank = {"covered": 0, "thin": 1, "refused": 2, "unasked": 3}

    for pid, info in sorted(per_persona.items()):
        derived_from.append(f"transcripts/{info['file']}")
        # 账本里写人设 id（p002），不写 transcript 主名（p002__w1）：
        # 前者的读者是"这个人"，后者的读者是文件，混用会让下游按 pid 过滤时全部落空。
        pid_label = str(info.get("persona_id") or pid)
        floor = min_chars_by_persona.get(pid, 350)
        per_qid_chars: Dict[str, int] = {}
        per_qid_level: Dict[str, int] = {}
        per_qid_refused: Dict[str, int] = {}
        for row in sorted(info["rows"], key=lambda r: r.get("turn") or 0):
            speaker = str(row.get("speaker"))
            qid = str(row.get("qid") or "")
            tid = str(row.get("topic_id") or "") or qid_topic.get(qid, "")
            if not tid:
                continue
            bucket = by_topic.setdefault(tid, {
                "asked": False, "main_turns": 0, "probe_level_reached": 0,
                "respondent_chars": 0, "status": "unasked", "refusal_turns": [],
                "persona_status": {}, "thin_personas": [], "refused_personas": [],
                "label": ""})
            totals["turns"] += 1
            level = row.get("probe_level") if isinstance(row.get("probe_level"), int) else 0
            if speaker == "interviewer":
                # 预算按"轮问答"算（主问数 + 追问层数），账本按"行"记。
                # 两个数都报出来，否则 12 轮的访谈在这里会显示成 24，看起来像超支。
                totals["exchanges"] += 1
                if str(row.get("kind")) == "probe":
                    totals["probes"] += 1
                else:
                    bucket["main_turns"] += 1
                continue
            if row.get("refused") is True:
                bucket["refusal_turns"].append(row.get("turn"))
                per_qid_refused[qid] = per_qid_refused.get(qid, 0) + 1
                totals["refusals"] += 1
                continue
            text = re.sub(r"[\s\W_]+", "", str(row.get("text") or ""), flags=re.UNICODE)
            bucket["asked"] = True
            bucket["respondent_chars"] += len(text)
            bucket["probe_level_reached"] = max(bucket["probe_level_reached"], level)
            per_qid_chars[qid] = per_qid_chars.get(qid, 0) + len(text)
            per_qid_level[qid] = max(per_qid_level.get(qid, 0), level)

        # 逐题判四态，再折回 topic。
        persona_topic: Dict[str, List[str]] = {}
        for qid in {q for q in list(per_qid_chars) + list(per_qid_refused)}:
            tid = qid_topic.get(qid)
            if not tid or tid not in by_topic:
                continue
            chars = per_qid_chars.get(qid, 0)
            refused = per_qid_refused.get(qid, 0)
            if not chars:
                status = "refused" if refused else "unasked"
            elif chars < floor or (per_qid_level.get(qid, 0) == 0 and chars >= 2 * floor):
                status = "thin"
            else:
                status = "covered"
            persona_topic.setdefault(tid, []).append(status)

        # 同一人设下多题 → 先在这个人身上折成一个 topic 判定（题级好坏不能互相抵消），
        # 再跨人设计数。此前是把每题直接 append 进 topic_status，两个人设两题就会
        # 得到 4 个判定，"12 人里有几个薄"根本数不出来。
        for tid, seen in sorted(persona_topic.items()):
            verdict = max(seen, key=lambda s: rank[s])
            bucket = by_topic[tid]
            topic_status[tid].append(verdict)
            tally = bucket["persona_status"]
            tally[verdict] = tally.get(verdict, 0) + 1
            if verdict == "thin":
                bucket["thin_personas"].append(pid_label)
            elif verdict == "refused":
                bucket["refused_personas"].append(pid_label)

    for tid, bucket in by_topic.items():
        seen = topic_status.get(tid) or []
        if not seen:
            bucket["status"] = "unasked" if not (bucket["asked"] or bucket["refusal_turns"]) else "thin"
        else:
            # 多数判定，平票取更差的那个（宁可说不够，不说过关）。
            #
            # 为什么不取"最差"：账本的单位是人设，12 个人里只要有 1 个 perfunctory
            # 短答，取最差就会把 6 个 topic 全判成 thin，下游 run_store.py verify 的
            # 「topics_covered == 0 就阻断」随之触发——一场 11/12 答得饱满的访谈会被
            # 判成"没问出可用内容"。那不是严格，是量错了对象。
            # 少数派的缺口不靠 status 表达，靠 topics_with_gap 和 persona_status。
            counts: Dict[str, int] = {}
            for verdict in seen:
                counts[verdict] = counts.get(verdict, 0) + 1
            bucket["status"] = max(counts.items(), key=lambda kv: (kv[1], rank[kv[0]]))[0]
        bucket["thin_personas"].sort()
        bucket["refused_personas"].sort()
        if any(v != "covered" for v in seen):
            totals["topics_with_gap"] += 1
        totals["topics_covered"] += 1 if bucket["status"] == "covered" else 0
        totals["topics_thin"] += 1 if bucket["status"] == "thin" else 0
        totals["topics_refused"] += 1 if bucket["status"] == "refused" else 0
        totals["topics_unasked"] += 1 if bucket["status"] == "unasked" else 0
    # 数 by_topic 而不是数提纲：没给提纲时 by_topic 仍会从行里的 topic_id 长出来，
    # 按提纲数会得到 0，而账本里明明有 topic——两个数打架，下游没法判断到底空不空。
    totals["topics_total"] = len(by_topic)

    return {
        "by_topic": by_topic,
        "totals": totals,
        "guide_given": bool(guide),
        "chain": {"ok": chain_ok, "files": chain_files},
        "derived_from": derived_from,
        "note": "由 transcript 机械推导：turn 数、追问层数、拒答与字数都数出来的，"
                "不是主持人自报的。status 的四态判据见 docs/ARCHITECTURE_PLAN.md §12.2。",
    }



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
                    # probe_level：这一题被追问到第几层。对话模式下由 transcript
                    # 数出来，问卷模式留空——两种模式的矩阵共用一张表。
                    level = row.get("probe_level")
                    writer.writerow([
                        pid, rep, qid, str(row.get("question") or ""),
                        criteria.get(qid, ""), flat,
                        len(flat), mode, members,
                        "" if level is None else level,
                    ])
                    rows += 1
                continue
            text = str(item.get("response") or "").strip()
            if text:
                flat = " ".join(text.split())
                writer.writerow([
                    pid, rep, "legacy", LEGACY_QUESTION, "",
                    flat, len(flat), mode, members, "",
                ])
                rows += 1
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description="Collect per-persona interviews into responses.json.")
    parser.add_argument("--responses", required=True, help="Responses skeleton JSON from run_survey.py")
    parser.add_argument("--results-dir", help="Directory holding one result JSON per persona "
                                              "(not needed in --transcripts dialogue mode)")
    parser.add_argument("--transcripts", help="Dialogue mode: directory of <pid>__w<n>.jsonl; "
                                              "response and qa are derived from them, not from results/")
    parser.add_argument("--guide", help="01_brief/guide.json: topic list for coverage.json "
                                        "(unasked topics only show up if the guide is given)")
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
    results_dir = Path(args.results_dir) if args.results_dir else None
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

    # 对话模式的骨架带 interview_mode=true：它的原始记录是 transcript，
    # results/*.json 根本不存在。两种模式可以混在一个骨架里（对话层是后加的），
    # 所以按 key 分流，而不是整份文件二选一。
    dialogue_keys = {key for key, item in expected.items() if item.get("interview_mode") is True}
    transcripts_dir = Path(args.transcripts) if args.transcripts else None
    if transcripts_dir is None and dialogue_keys:
        transcripts_dir = out_path.parent / "transcripts"
    dialogue_only = bool(dialogue_keys) and len(dialogue_keys) == len(expected)

    files: List[Path] = []
    if dialogue_only and transcripts_dir is not None:
        if not transcripts_dir.is_dir():
            raise SystemExit(f"transcripts directory not found: {transcripts_dir}")
    else:
        if results_dir is None:
            raise SystemExit(
                "--results-dir is required unless every skeleton entry has interview_mode=true")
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

    # --- 对话模式：从 transcript 派生，不读 results/ -----------------------
    derived_qa: Dict[Tuple[str, int], List[Dict[str, Any]]] = {}
    refused_by_key: Dict[Tuple[str, int], List[str]] = {}
    dialogue_files: Dict[str, Dict[str, Any]] = {}
    chain_files: Dict[str, str] = {}
    chain_ok = True
    seal_report: List[Dict[str, Any]] = []
    if dialogue_keys and transcripts_dir is not None:
        for key in sorted(dialogue_keys):
            item = expected[key]
            # wave 从骨架取，不从 key 取：key 的第二位是 replicate（对话模式下恒为 1），
            # 拿它当波次会让第 2 波的账本记成第 1 波，前后测就分不开了。
            try:
                wave = int(item.get("wave") or key[1])
            except (TypeError, ValueError):
                wave = key[1]
            rel = str(item.get("transcript") or "")
            name = Path(rel).name if rel else f"{key[0]}__w{wave}.jsonl"
            path = transcripts_dir / name
            if not path.is_file():
                # 没有 transcript 就是没做这场访谈：交给 missing 报，不在这里猜。
                continue
            sealed = seal_transcript(path)
            seal_report.append({"file": name, "status": sealed["status"],
                                "reason": sealed.get("reason", ""),
                                "appended": sealed.get("appended", 0)})
            chain_files[path.stem] = f"sha256:{sealed.get('sha256') or ''}"
            if sealed["status"] == "broken":
                chain_ok = False
                unparsable.append(f"{name}: {sealed.get('reason') or '哈希链不成立'}")
                continue
            derived = derive_from_transcript(sealed["rows"], normalize_question_items(item))
            filled[key] = derived["response"]
            sources[key] = name
            refused_by_key[key] = derived["refused_qids"]
            # 拒答的题不写进 qa：那不是"未答"，是明确拒绝，记在 coverage 里。
            derived_qa[key] = [row for row in derived["qa"] if str(row.get("answer") or "").strip()]
            dialogue_files[name] = {"persona_id": key[0], "wave": wave,
                                    "turns": len(sealed["rows"]),
                                    "floor": floor_by_key.get(key, args.min_chars),
                                    "rows": sealed["rows"],
                                    "refused_qids": derived["refused_qids"]}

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
        if key in dialogue_keys:
            # 对话模式的 response 是整场拼接，拿它比"单次回答下限"永远过关——
            # 报一条空警告等于给了一张假保单。逐题净字数由 coverage 的四态判。
            pass
        elif len(stripped) < floor:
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
    # 对话模式的 qa 在 derived_qa 里，不在 qa_by_key 里；漏算会把逐题记录齐备的
    # 访谈误报成"没有按题拆分"。
    n_with_qa = sum(1 for key in (set(qa_by_key) | set(derived_qa)) if key in expected)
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
        if key in dialogue_keys:
            # 对话模式：qa 由 transcript 派生成，不再走 canonical_qa——那会把
            # 拒答的题补成空 answer，看起来像"问了没答"。
            item["qa"] = derived_qa.get(key, [])
            item["refused_qids"] = refused_by_key.get(key, [])
        else:
            raw_qa = qa_by_key.get(key)
            # Unconditional assignment: on a re-run, leaving the previous run's qa
            # in place makes the matrix disagree with the new response.
            item["qa"] = canonical_qa(normalize_question_items(item), raw_qa) if raw_qa else []
        if text:
            prefix = "dialogue" if key in dialogue_keys else "subagent"
            item["interview_source"] = f"{prefix}:{sources.get(key, '')}"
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
        # 骨架里的 answer_mode 是手写字段：写成未知值时，按 MODE_LABELS 取键会 KeyError，
        # 而按 MODE_LABELS 枚举统计又会把它整条漏掉（少一个人也不报错）。两种都不该发生。
        assigned: Dict[str, int] = defaultdict(int)
        for value in mode_by_key.values():
            assigned[value] += 1
        modes_report.update({
            "n_with_answer": sum(counts.values()),
            "assigned": {MODE_LABELS.get(k, k): v for k, v in assigned.items() if v},
            "answered": {MODE_LABELS.get(k, k): v for k, v in counts.items()},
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

    # --- 探测账本：只在对话模式产出 --------------------------------------
    coverage_report: Dict[str, Any] = {"enabled": bool(dialogue_keys)}
    coverage_path: Optional[Path] = None
    if dialogue_keys:
        guide_obj: Dict[str, Any] = {}
        if args.guide:
            guide_path = Path(args.guide)
            if guide_path.is_file():
                guide_obj = json.loads(guide_path.read_text(encoding="utf-8"))
        else:
            # 骨架里没有提纲路径，但档案结构是固定的：能自己找到就别让账本变成空账。
            # 先按骨架（04_interviews/responses.json）往上两级找，再按输出位置找——
            # --out 指到档案外面时，只有前者是对的。
            for base in (responses_path.parent.parent, out_path.parent.parent):
                candidate = base / "01_brief" / "guide.json"
                if candidate.is_file():
                    guide_obj = json.loads(candidate.read_text(encoding="utf-8"))
                    break
        per_persona: Dict[str, Dict[str, Any]] = {}
        floors: Dict[str, int] = {}
        for name, info in dialogue_files.items():
            stamp = name[:-len(".jsonl")] if name.endswith(".jsonl") else name
            per_persona[stamp] = {"file": name, "rows": info["rows"],
                                  "persona_id": info["persona_id"]}
            floors[stamp] = info["floor"]
        coverage = build_coverage(guide_obj or None, per_persona, floors, chain_files, chain_ok)
        coverage["seal"] = seal_report
        coverage["personas"] = {
            (n[:-len(".jsonl")] if n.endswith(".jsonl") else n): {
                "persona_id": i["persona_id"], "wave": i["wave"],
                "turns": i["turns"], "refused_qids": i["refused_qids"]}
            for n, i in dialogue_files.items()}
        coverage_path = out_path.parent / "coverage.json"
        coverage_path.parent.mkdir(parents=True, exist_ok=True)
        coverage_path.write_text(json.dumps(coverage, ensure_ascii=False, indent=2), encoding="utf-8")
        totals = coverage["totals"]
        coverage_report.update({
            "path": str(coverage_path),
            **totals,
            "chain_ok": chain_ok,
            "sealed": sum(1 for r in seal_report if r["status"] == "sealed"),
            "already_sealed": sum(1 for r in seal_report if r["status"] == "already_sealed"),
            "broken": sum(1 for r in seal_report if r["status"] == "broken"),
        })
        if not chain_ok:
            # 链断了不是"完成度不足"，是记录被改过：整份访谈不可信。
            blocking = True
            warnings.append("transcript 哈希链不成立：有人改过已封存的对话，整份访谈不可信。")
        if not coverage["guide_given"]:
            # 没有提纲就没有 qid→topic 映射：四态判据全部退化，账本照样写得出来，
            # 但写出来的是空账。这里只告警，verify 会按 guide_given 直接阻断。
            warnings.append(
                "没有对照提纲生成账本（--guide 未给且 01_brief/guide.json 不存在）："
                "topic 覆盖与追问层数都判不出来，verify 会阻断。")
        if totals["topics_unasked"]:
            warnings.append(f"{totals['topics_unasked']} 个 topic 没有任何回答（unasked）")
        if totals["topics_refused"]:
            warnings.append(
                f"{totals['topics_refused']} 个 topic 被明确拒答（refused），已记进 coverage，"
                "不进 qa_matrix 的「未答」——拒答不是缺失。")
        # 拒答上限：refusing 人设最多推掉 REFUSAL_CAP 个 topic。超了照样记（真拒了是事实），
        # 但要让人看见——"8% 的人拒完全部"在账本里和"8% 的人各拒两个"长得一模一样。
        refuse_topics: Dict[str, int] = {}
        for topic in (coverage.get("by_topic") or {}).values():
            for who_pid in topic.get("refused_personas") or []:
                refuse_topics[who_pid] = refuse_topics.get(who_pid, 0) + 1
        over_cap = {pid: n for pid, n in sorted(refuse_topics.items()) if n > REFUSAL_CAP}
        if refuse_topics:
            coverage_report["refusal_topics"] = dict(sorted(refuse_topics.items()))
        if over_cap:
            coverage_report["refusal_over_cap"] = over_cap
            detail = "、".join(f"{pid} 拒了 {n} 个" for pid, n in over_cap.items())
            warnings.append(
                f"{len(over_cap)} 个人设拒答超过上限 {REFUSAL_CAP} 个 topic（{detail}）："
                "拒答要留，但不能一个人把整场推光，重问时按任务卡把剩下的答完。")
        if totals["topics_thin"] or totals["topics_with_gap"]:
            # 只报"6 个 topic 薄"会让人以为整批访谈废了。真正要回答的是：
            # 问题出在提纲设计上（人人都薄），还是出在某一个人身上（一个人薄）。
            thin_pids = sorted({pid for t in coverage["by_topic"].values()
                                for pid in (t.get("thin_personas") or [])})
            n_personas = len(expected_pids) or 0
            if n_personas <= 1 and thin_pids:
                # 一个人的档案没有"其余人"可比，别写出"其余 0 人达标"这种话。
                who = f"（{thin_pids[0]} 一个人薄，没有第二个人可对照）"
            elif n_personas and len(thin_pids) == 1:
                who = f"（只有 {thin_pids[0]} 一个人薄，其余 {n_personas - 1} 人达标）"
            elif thin_pids:
                who = f"（涉及 {len(thin_pids)}/{n_personas} 人：{'、'.join(thin_pids[:6])}）"
            else:
                who = ""
            warnings.append(
                f"{totals['topics_with_gap']}/{totals['topics_total']} 个 topic 有人设没达标，"
                f"其中 {totals['topics_thin']} 个连多数人都只到 thin{who}："
                "只能作方向提示；谁薄、几比几，看 coverage.json 的 persona_status。")

    status = "ok"
    if blocking:
        status = "incomplete" if (missing or empty) else "invalid"
    if not chain_ok:
        # 链断了补不回来：重跑只会把改动当成新事实再封一次。这不是"还没做完"，
        # 是这批记录已经不可信，所以判 invalid 而不是 incomplete。
        status = "invalid"

    audit = {
        "status": status,
        "n_expected": len(expected),
        "n_filled": len([k for k in filled if k in expected]),
        "n_personas": len(expected_pids),
        "results_dir": str(results_dir) if results_dir else None,
        "files": [p.name for p in files],
        "missing": missing,
        "empty": empty,
        "numeric_only": numeric_only,
        "placeholders": placeholders,
        "too_short": too_short,
        "too_short_note": ("对话模式下不按整场拼接长度判短（一定过），"
                           "逐题净字数看 coverage.by_topic 的四态" if dialogue_keys else ""),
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
        "coverage": coverage_report,
        "warnings": warnings,
        "note": "每条回答都由一个独立子代理单独产出；这里只做汇总与体检，不改写任何回答内容。",
    }
    if dialogue_keys:
        audit["dialogue"] = {
            "transcripts_dir": str(transcripts_dir),
            "n_transcripts": len(dialogue_files),
            "personas": {n: {"persona_id": i["persona_id"], "wave": i["wave"],
                             "turns": i["turns"]}
                         for n, i in dialogue_files.items()},
            "note": "对话模式：response 与 qa 由 transcript 派生，results/*.json 不参与。",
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
