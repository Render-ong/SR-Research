#!/usr/bin/env python3
"""Write ONE self-contained interview task file per persona.

This script only does the deterministic fan-out:

    brief + personas.csv + questions.json + research pack
        -> tasks/<pid>.md (one persona, one file)
        -> results/ directory
        -> responses skeleton + manifest

It does NOT design questions, invent personas or write research briefs; the
agent does those. The fan-out stays in code because with 50-100 personas an
LLM reliably skips files or lets one persona's material leak into another's
task. Isolation is the constraint this script exists to enforce.

Isolation model
---------------
No task file ever contains another persona's identity or research. A subagent
reads exactly one task file, answers, and writes results/<persona_id>.json.
collect_interviews.py is the only merge point and audits the answers before
scoring.

Multi-round model
-----------------
One task file lists every round with a concrete, different starting situation
(today's mood / a recent small event). The subagent writes all rounds itself.
The instruction is a rule plus an example, not a pool of canned situations.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ANSWER_MODES = ("deliberate", "affective", "herd", "habit", "constrained", "perfunctory")
DEFAULT_MODE_SHARES = {
    "deliberate": 0.60, "affective": 0.12, "herd": 0.10,
    "habit": 0.08, "constrained": 0.05, "perfunctory": 0.05,
}
# One line each: a nudge, never a script. The persona may override by situation.
MODE_HINTS = {
    "deliberate": "把账算清楚再说：现状花多少、拿什么比、上限在哪。",
    "affective": "先说喜不喜欢、顺不顺眼，感觉先行，理由可以后补甚至讲不清。",
    "herd": "先看身边人怎么做，别人都在用/在换，你也容易跟着走。",
    "habit": "懒得改，沿用现在的办法，除非被迫才重新考虑。",
    "constrained": "其实没多少选择：预算、条件、时间卡着，谈不上喜欢不喜欢。",
    "perfunctory": "懒得细想，简短应付两句就行，别写成长篇分析。",
}
MODE_LABELS = {
    "deliberate": "认真算账", "affective": "凭感觉", "herd": "跟风",
    "habit": "习惯", "constrained": "受限", "perfunctory": "敷衍",
}

SYSTEM_PROMPT = (
    "你是一位合成受访者模拟器，不是真人。请基于给定人设、本次研究材料和仅提供给你本人的背景资料作答。"
    "不要编造未提供的经历，不要引用其他受访者的观点，不要输出数字评分。"
    "本次研究的主题由材料决定，可能是产品、价格、文案、流程、政策或内部方案，不要假设一定是买东西。"
    "请用中文自然语言回答。"
)

# Each subagent reloads its own system prompt, tool definitions and instructions.
SUBAGENT_OVERHEAD_TOKENS = 1200

# Standard persona columns get a Chinese label; any extra column is rendered
# with its own key. This is a rendering convenience, not a closed schema:
# add purchase_authority / stakeholder_role / tenure and it shows up as-is.
PERSONA_LABELS = [
    ("archetype", "客户原型"), ("age", "年龄"), ("income", "收入"),
    ("location", "地区"), ("occupation", "职业"), ("role", "决策角色"),
    ("budget", "预算"), ("scenario", "使用场景"), ("pain_point", "主要痛点"),
    ("info_source", "信息来源"), ("research_angle", "检索角度"),
]

# Only used when --questions is omitted. An example set, not a menu: the
# agent should normally write a study-specific list and pass --questions.
FALLBACK_QUESTIONS = [
    "你的第一反应是什么？先说直觉。",
    "这个东西和你实际生活/工作里的哪件具体的事有关？",
    "它对你有多大吸引力？为什么？",
    "哪些地方让你犹豫或不信任？需要什么证据才信？",
    "什么情况下你会接受，什么情况下会放弃？",
    "你会怎么跟身边的人描述它？",
]

USER_TEMPLATE = """【人设】
{persona_block}
{research_block}
【研究材料】
{concept}
{price_block}
{criteria_block}
{style_block}
【怎么回答】
请按顺序回答下面的问题，使用自然语言，不要直接给数字分数：
{questions_block}
{web_block}
"""

NO_RESEARCH_BLOCK = """【背景资料】
本次没有为你检索到额外资料。请仅依据上面的人设与研究材料作答，不要编造外部数据或案例。"""

# From plan.json: what the decision hinges on. Kept as a short list of tests,
# not a lecture — the subagent still answers in its own voice.
CRITERIA_TEMPLATE = """【这次判断要看的几件事】
回答里尽量谈到下面每一点；谈不到就在那一点上说清为什么（例如你根本不考虑它）：
{criteria_list}
"""

# Per-persona answer nudge. One line + one example, never a fixed script.
STYLE_TEMPLATE = """【你这一轮的说话方式】
{mode_label}：{mode_hint}
这只是倾向。如果此刻的情境明显不是这样（例如你今天就是认真算了账），按情境走，不用硬演。
"""

# Web verification protocol. A rule + a marker example; no canned fact list.
WEB_BLOCK = """【需要核实的事实】
如果某个回答要靠外部事实（价格、政策、条款、行情）才站得住，先用你自己的联网工具查一下：
- 最多查 3 次，只查会真正改变判断的事实；查不到就写查不到，不要编。
- 每一轮回答的最后单独写一行，格式二选一：
  【核实过】<事实一句>｜来源 <域名>
  未查到 / 未联网
- 这一行不算进回答字数，也不要写进 JSON 以外的任何地方。
"""


def render_persona_block(persona: Dict[str, str]) -> str:
    """Render every persona field; extra columns keep their own key."""
    lines: List[str] = []
    known = {key for key, _ in PERSONA_LABELS} | {"id"}
    for key, label in PERSONA_LABELS:
        value = str(persona.get(key) or "").strip()
        if value:
            lines.append(f"{label}：{value}")
    for key, value in persona.items():
        if key in known:
            continue
        text = str(value or "").strip()
        if text:
            lines.append(f"{str(key).replace('_', ' ')}：{text}")
    return "\n".join(lines)


QID_CLEAN = re.compile(r"[^A-Za-z0-9_-]+")


def clean_qid(value: Any) -> str:
    """Keep a qid usable in JSON keys, markdown tables and CSV: [A-Za-z0-9_-], max 12."""
    return QID_CLEAN.sub("-", str(value or "").strip()).strip("-_")[:12]


def assign_qids(items: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """Give every question a unique, stable qid.

    Explicit qids are kept as written (they may skip numbers); missing or
    duplicate ones fall back to q1..qN by position, then q1-2, q1-3 on
    collision. Deterministic: same input file, same output, every run.
    """
    taken = {it["qid"] for it in items if it["qid"]}
    seen: set = set()
    for idx, item in enumerate(items, start=1):
        qid = item.get("qid") or ""
        if qid and qid not in seen:
            seen.add(qid)
            continue
        base = f"q{idx}"
        candidate = base
        suffix = 2
        while candidate in taken or candidate in seen:
            candidate = f"{base}-{suffix}"
            suffix += 1
        item["qid"] = candidate
        seen.add(candidate)
    return items


def load_question_items(path: Optional[str],
                        dropped: Optional[List[str]] = None) -> List[Dict[str, str]]:
    """Read a question set and give every question a stable qid.

    Accepts {"core": [...]} / {"questions": [...]} / a bare JSON array / one
    question per line. Items may be plain strings or objects with
    text (or question/q) / qid / criterion. Kept separate from the prompt so
    the same qid can be reused by the task file, responses.json and the QA
    matrix.

    A question with an empty/unknown text field is DROPPED, which shifts every
    later qid — so each drop is appended to `dropped` (the caller warns and
    records it in the manifest) instead of vanishing silently.
    """
    raw_items: List[Any] = []
    if not path:
        raw_items = list(FALLBACK_QUESTIONS)
    else:
        p = Path(path)
        raw = p.read_text(encoding="utf-8")
        if p.suffix.lower() == ".json":
            obj = json.loads(raw)
            if isinstance(obj, dict):
                # "core" is the question-plan key; "questions" is the plain list.
                raw_items = list(obj.get("core") or obj.get("questions") or [])
            elif isinstance(obj, list):
                raw_items = list(obj)
        else:
            for line in raw.splitlines():
                text = line.strip()
                if not text or text.startswith("#"):
                    continue
                text = re.sub(r"^(?:[-*]|\d+[.)、])\s*", "", text)
                if text:
                    raw_items.append(text)
    items: List[Dict[str, str]] = []
    for idx, x in enumerate(raw_items, start=1):
        if isinstance(x, dict):
            text = str(x.get("text") or x.get("question") or x.get("q") or "").strip()
            qid = clean_qid(x.get("qid") or x.get("id") or "")
            criterion = str(x.get("criterion") or x.get("cid") or "").strip()
        else:
            text = str(x or "").strip()
            qid, criterion = "", ""
        if not text:
            if dropped is not None:
                keys = "/".join(sorted(map(str, x.keys()))) if isinstance(x, dict) else type(x).__name__
                dropped.append(f"第 {idx} 条无题干（字段：{keys}）")
            continue
        items.append({"qid": qid, "text": text, "criterion": criterion})
    return assign_qids(items)


def read_concept(path: str) -> str:
    return Path(path).read_text(encoding="utf-8")


def read_personas(path: str) -> List[Dict[str, str]]:
    with Path(path).open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def persona_id(persona: Dict[str, str], index: int) -> str:
    return str(persona.get("id") or "").strip() or f"p{index:03d}"


def load_research(path: str) -> Dict[str, Dict[str, Any]]:
    obj = json.loads(Path(path).read_text(encoding="utf-8"))
    briefs = obj.get("personas", obj)
    if not isinstance(briefs, dict):
        raise SystemExit("research pack JSON must contain a 'personas' object")
    return briefs


def has_material(item: Optional[Dict[str, Any]]) -> bool:
    if not item:
        return False
    return bool((item.get("snippets") or []) or (item.get("brief") or "").strip())


def build_research_block(item: Optional[Dict[str, Any]], max_snippets: int) -> str:
    if not has_material(item):
        return NO_RESEARCH_BLOCK
    assert item is not None
    snippets = (item.get("snippets") or [])[:max_snippets]
    brief = (item.get("brief") or "").strip()
    lines = [
        "【你自己检索到的背景资料】",
        "（这些资料只提供给你本人，其他受访者拿到的资料与你不同；不要假设别人看过同样的内容）",
        "",
    ]
    if brief:
        lines.extend([
            "你查完之后形成的判断（用你自己的话写下的，你可以不认同其中一部分）：",
            brief,
            "",
        ])
    for idx, s in enumerate(snippets, start=1):
        lines.append(f"{idx}. 标题：{s.get('title', '')}")
        if s.get("url"):
            lines.append(f"   来源：{s['url']}")
        lines.append(f"   摘要：{s.get('snippet', '')}")
        lines.append("")
    lines.append(
        "说明：以上是公开资料片段，不是官方承诺，也不是你的亲身经历。"
        "可用来补充你对研究对象的理解；若与研究材料冲突，以研究材料为准。"
    )
    return "\n".join(lines)


def assign_answer_modes(pids: List[str], shares: Dict[str, float]) -> Dict[str, str]:
    """Largest-remainder allocation, stable by persona id. No RNG, no --seed.

    With 8 personas and the default shares this yields 4 deliberate / 1 each
    of the other five (subject to rounding). Re-running with the same CSV gives
    the same assignment, so a wave is reproducible from the file alone.
    """
    total = sum(v for v in shares.values() if v > 0)
    if not total:
        return {pid: "deliberate" for pid in pids}
    norm = {m: (float(shares.get(m, 0)) / total) for m in ANSWER_MODES}
    raw = {m: len(pids) * norm[m] for m in ANSWER_MODES}
    alloc = {m: int(raw[m]) for m in ANSWER_MODES}
    leftover = len(pids) - sum(alloc.values())
    order = sorted(ANSWER_MODES, key=lambda m: (-(raw[m] - alloc[m]), m))
    for m in order[:leftover]:
        alloc[m] += 1
    slots: List[str] = []
    for m in ANSWER_MODES:
        slots.extend([m] * alloc[m])
    ranked = sorted(pids, key=lambda p: hashlib.sha256(p.encode("utf-8")).hexdigest())
    return dict(zip(ranked, slots))


def criteria_block(criteria: List[Dict[str, Any]]) -> str:
    if not criteria:
        return ""
    lines = []
    for c in criteria:
        label = str(c.get("label") or c.get("id") or "判据")
        test = str(c.get("test") or "").strip()
        lines.append(f"- {label}" + (f"：{test}" if test else ""))
    return CRITERIA_TEMPLATE.format(criteria_list="\n".join(lines))


def style_block(mode: Optional[str]) -> str:
    if not mode or mode == "deliberate":
        return ""
    if mode not in MODE_HINTS:
        return ""
    return STYLE_TEMPLATE.format(mode_label=MODE_LABELS[mode], mode_hint=MODE_HINTS[mode])


def question_lines(items: List[Any]) -> str:
    """Render questions with their qid: the id is what the subagent echoes back."""
    lines: List[str] = []
    for idx, q in enumerate(items, start=1):
        if isinstance(q, dict):
            qid = str(q.get("qid") or f"q{idx}")
            text = str(q.get("text") or "").strip()
        else:
            qid, text = f"q{idx}", str(q or "").strip()
        if text:
            lines.append(f"[{qid}] {text}")
    return "\n".join(lines)


def render_prompt(
    persona: Dict[str, str],
    concept: str,
    price: str,
    research_block: str,
    questions: List[Any],
    round_note: str = "",
    criteria: str = "",
    style: str = "",
    web: bool = False,
) -> str:
    values = {
        "persona_block": render_persona_block(persona),
        "research_block": research_block,
        "concept": concept,
        "price_block": f"\n【价格 / 条件】\n{price}\n" if price.strip() else "",
        "criteria_block": criteria.strip(),
        "style_block": style.strip(),
        "questions_block": question_lines(questions),
        "web_block": WEB_BLOCK.strip() if web else "",
    }
    text = USER_TEMPLATE.format(**values)
    if round_note:
        text = f"{text}\n【本轮】\n{round_note}\n"
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


def round_lines(replicates: int) -> List[str]:
    """A rule plus one example per round; no canned situation pool."""
    lines = [
        "每一轮都先写一句“本轮情境”：今天的状态，或最近刚发生的一件与研究对象有关的小事。",
        "各轮情境必须不同：换一个时间、金额或具体场景；开头切入方式不同；举的例子不同。",
        "不许复用上一轮的任何整句，也不许只把上一轮的句子改两个词。",
        "",
    ]
    examples = [
        "例如：刚忙完一阵，人有点累，没耐心听长篇解释。",
        "例如：刚在业主群看到一条吐槽，或者昨天刚被销售追着问了半天。",
        "例如：刚收到一份报价，比预想的便宜或贵不少，心里有点动摇。",
    ]
    for rep in range(1, replicates + 1):
        hint = examples[(rep - 1) % len(examples)]
        lines.append(f"- 第 {rep} 轮：{hint}")
    return lines


def qa_schema(pid: str, replicates: int, question_items: List[Any]) -> str:
    """The exact JSON the subagent must write: one qa entry per question, pre-filled."""
    pairs: List[str] = []
    for idx, q in enumerate(question_items, start=1):
        qid = str(q.get("qid") or f"q{idx}") if isinstance(q, dict) else f"q{idx}"
        pairs.append(f'{{"qid": "{qid}", "answer": "..."}}')
    qa_block = ", ".join(pairs) or '{"qid": "q1", "answer": "..."}'
    rounds: List[str] = []
    for rep in range(1, max(replicates, 1) + 1):
        rounds.append(
            '{\n      "replicate": %d,\n      "qa": [%s],\n'
            '      "response": "把本轮各题 answer 按 q1、q2… 顺序连成一段"\n    }' % (rep, qa_block)
        )
    body = ",\n    ".join(rounds)
    return '{\n  "persona_id": "%s",\n  "answers": [\n    %s\n  ]\n}' % (pid, body)


def render_task_md(
    pid: str,
    prompt: str,
    replicates: int,
    result_rel: str,
    min_chars: int,
    question_items: Optional[List[Any]] = None,
) -> str:
    schema = qa_schema(pid, replicates, question_items or [])
    lines = [
        f"# 单人独立访谈任务：{pid}",
        "",
        "你现在是这次调研中的一位**独立受访者子代理**。你只模拟下面这一个人，"
        "和其他受访者互不相干，也看不到他们的任何内容。",
        "",
        "## 硬性规则",
        "",
        "1. 只扮演下面这一个人设；不要提“其他受访者”“别人怎么说”“上一轮对话”。",
        "2. 只用本文件提供的资料；不要编造未给出的经历、数据、案例、报价或检测结果。",
        "3. **不要输出任何数字评分**（1–5 分、x/5、百分比打分都不行），只写自然语言。",
        "4. 语气、预算判断、顾虑和取舍，必须贴合这个人设的收入、预算、场景与痛点。",
        "5. **逐题作答**：提示词里每个问题前面标着 `[q1]` `[q2]`…，把题号原样抄进 `qa[].qid`，"
        "不许改号、不许合并两题、不许漏题；某一题实在说不出来就写“说不清”，但不要留空。",
        f"6. 每一题的 `answer` 至少 15 字；一轮里各题 answer 相加不少于 {min_chars} 字；"
        "要具体、有细节，允许犹豫、情绪和自相矛盾。"
        + ("（你这一轮属于敷衍作答，字数要求已降为三分之二，简短但别空。）" if min_chars < 350 else ""),
        "7. `qa` 里只写 `qid` 和 `answer`，不要重复题干——题干以本文件为准，不要改写。",
        "8. `response` 是这一轮的整体回答：把本轮各题 `answer` 按 q1、q2… 顺序连成一段，"
        "必须覆盖所有 answer，不得新增题目里没问过的内容（评分只用这一段）。",
        f"9. 本次需要 {replicates} 轮独立回答（replicate = 1..{replicates}）。"
        "每一轮都按下面给出的情境重新作答，不许把上一轮的句子改两个词交上来。",
        f"10. 全部写完后，用写文件工具把结果保存到本任务目录下的 `{result_rel}`，内容是一个 JSON 对象：",
        "",
        "```json",
        schema,
        "```",
        "",
        "   若当前环境确实无法写文件，就把同样的 JSON 放在回答里的一个代码块中，"
        "首行写明 persona_id，由调度方落盘；不要在对话里写其它内容。",
        "",
        f"11. 对话里只回一句“{pid} 已完成”，不要把 JSON 正文贴回来。",
        "",
        "---",
        "",
        "## 访谈提示词（只此一条，不要改写，也不要并入任何其他人的内容）",
        "",
        prompt,
        "",
        "## 多轮怎么答",
        "",
        *round_lines(replicates),
        "",
    ]
    return "\n".join(lines)


def render_joint_prompt(
    members: List[Tuple[Dict[str, str], Optional[str]]],
    concept: str,
    price: str,
    criteria: str,
    questions: List[Any],
    web: bool = False,
) -> str:
    """One prompt for a controlled group interview: every member speaks in
    their own voice (with their own answer-style nudge), then they negotiate."""
    blocks: List[str] = []
    for persona, mode in members:
        block = render_persona_block(persona)
        header = f"【成员 {persona.get('id', '?')}】"
        style = style_block(mode)
        parts = [header, block]
        if style:
            parts.append(style)
        blocks.append("\n".join(parts))
    values = {
        "member_blocks": "\n\n".join(blocks),
        "concept": concept,
        "price_block": f"\n【价格 / 条件】\n{price}\n" if price.strip() else "",
        "criteria_block": criteria.strip(),
        "questions_block": question_lines(questions),
        "web_block": WEB_BLOCK.strip() if web else "",
    }
    text = JOINT_TEMPLATE.format(**values)
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


JOINT_TEMPLATE = """{member_blocks}

【研究材料】
{concept}
{price_block}
{criteria_block}
【怎么回答】
你们都看过这份材料，请逐题一起讨论下面的问题：
{questions_block}
{web_block}
"""

JOINT_RULES = [
    "先各自表态：每位成员按自己的人设和说话方式，单独说一遍自己的第一反应（注明是哪位成员）。",
    "再交换理由：可以引用对方的话，可以被说服改变，也可以坚持不动摇；有分歧就保留分歧。",
    "每一题最后，每位成员各自给出自己的最终结论，不许强行统一，也不许替对方下结论。",
    "组内必须出现至少一处真实分歧（预算、习惯、风险偏好上的冲突），不要演出“全家和谐”。",
    "不要出现主持人、调查员、采访者之类的角色；这是你们自己关起门来的商量。",
]


def render_joint_task_md(
    gid: str,
    members: List[Tuple[Dict[str, str], Optional[str]]],
    prompt: str,
    replicates: int,
    result_rel: str,
    min_chars: int,
    question_items: Optional[List[Any]] = None,
) -> str:
    member_ids = [p.get("id", "?") for p, _ in members]
    schema = qa_schema(gid, replicates, question_items or [])
    lines = [
        f"# 联合访谈任务：{gid}（成员：{' + '.join(member_ids)}）",
        "",
        "这是**受控联合访谈**：一个子代理同时扮演下面这几位成员，模拟他们围绕研究材料"
        "当面商量的过程。它不是单人独立访谈——组内必须出现真实分歧和相互影响。",
        "",
        "## 硬性规则",
        "",
        "1. 只扮演本文件列出的这几位成员；组外的受访者你完全不知道，也绝不出现。",
        "2. 每位成员的立场、语气、预算判断必须贴合各自的人设与说话方式，不许变成同一个人。",
        "3. **不要输出任何数字评分**，只写自然语言。",
        f"4. 逐题回答提示词里的全部问题，中文，每轮不少于 {min_chars} 字；组内每个人的发言都要具体。",
        "5. **逐题作答**：提示词里每个问题前面标着 `[q1]` `[q2]`…，把题号原样抄进 `qa[].qid`，"
        "不许改号、不许合并两题、不许漏题；每题都要有 `answer`，"
        "并在 answer 内用“p001：… p002：…”标明每位成员各自说了什么。",
        "6. `response` 是这一轮的整体记录：把本轮各题 `answer` 按 q1、q2… 顺序连成一段，"
        "保留分歧与改口，不得新增题目里没问过的内容（评分只用这一段）。",
        f"7. 本次需要 {replicates} 轮独立的商量（replicate = 1..{replicates}），"
        "各轮情境、分歧点或结论可以不同，不许只改两个词。",
        f"8. 全部写完后，把结果保存到本任务目录下的 `{result_rel}`，内容是一个 JSON 对象：",
        "",
        "```json",
        schema,
        "```",
        "",
        f"9. 对话里只回一句“{gid} 已完成”，不要把 JSON 正文贴回来。",
        "",
        "---",
        "",
        "## 访谈提示词（只此一条，不要改写）",
        "",
        prompt,
        "",
        "## 联合访谈怎么答",
        "",
        *[f"{i}. {rule}" for i, rule in enumerate(JOINT_RULES, start=1)],
        "",
    ]
    return "\n".join(lines)


def load_joint_groups(path: str, pids: List[str]) -> List[Dict[str, Any]]:
    """Read {"groups": [{"id": "J001", "members": ["p001","p002"], ...}]}."""
    obj = json.loads(Path(path).read_text(encoding="utf-8"))
    groups = obj.get("groups") if isinstance(obj, dict) else obj
    if not isinstance(groups, list) or not groups:
        raise SystemExit("joint-groups file must contain a non-empty 'groups' list")
    seen_members: Dict[str, str] = {}
    ids: List[str] = []
    for g in groups:
        gid = str((g or {}).get("id") or "").strip()
        raw_members = (g or {}).get("members")
        if not isinstance(raw_members, list):
            raise SystemExit(
                f"joint group {gid or '(no id)'}: 'members' must be a list of persona ids, "
                "e.g. [\"p001\", \"p002\"]")
        members = [str(m).strip() for m in raw_members]
        if not gid:
            raise SystemExit("joint group is missing 'id'")
        if gid in pids:
            raise SystemExit(f"joint group id {gid} collides with a persona id")
        if len(members) < 2:
            raise SystemExit(f"joint group {gid} needs at least 2 members")
        dupes = sorted({m for m in members if members.count(m) > 1})
        if dupes:
            raise SystemExit(f"joint group {gid} lists the same member twice: {dupes}")
        unknown = [m for m in members if m not in pids]
        if unknown:
            raise SystemExit(f"joint group {gid} has unknown persona ids: {unknown}")
        for m in members:
            if m in seen_members:
                raise SystemExit(
                    f"persona {m} appears in both {seen_members[m]} and {gid}; "
                    "one group per member")
            seen_members[m] = gid
        ids.append(gid)
    if len(set(ids)) != len(ids):
        raise SystemExit("joint group ids must be unique")
    return [
        {"id": str(g["id"]).strip(),
         "members": [str(m).strip() for m in g["members"]],
         "note": str(g.get("note") or "").strip()}
        for g in groups
    ]


def estimate_tokens(task_text: str, replicates: int) -> Dict[str, int]:
    """Rough estimate so the agent can warn about cost BEFORE spawning subagents."""
    text = task_text + SYSTEM_PROMPT
    input_tokens = int(len(text) / 1.5) + SUBAGENT_OVERHEAD_TOKENS
    output_tokens = 600 * max(replicates, 1)
    return {"input": input_tokens, "output": output_tokens, "total": input_tokens + output_tokens}


def research_audit(research: Dict[str, Dict[str, Any]], personas: List[Dict[str, str]]) -> Dict[str, Any]:
    """Report how much of the per-persona research layer is actually distinct."""
    url_sets: Dict[str, frozenset] = {}
    queries: List[str] = []
    with_brief = 0
    for idx, persona in enumerate(personas):
        pid = persona_id(persona, idx + 1)
        item = research.get(pid) or {}
        snippets = item.get("snippets") or []
        urls = {s.get("url", "") for s in snippets if s.get("url")}
        url_sets[pid] = frozenset(urls)
        queries.extend(str(s.get("query") or "").strip() for s in snippets if str(s.get("query") or "").strip())
        if (item.get("brief") or "").strip():
            with_brief += 1
    filled = [v for v in url_sets.values() if v]
    identical_pairs = 0
    values = list(url_sets.values())
    for i, a in enumerate(values):
        for b in values[i + 1:]:
            if a and b and a == b:
                identical_pairs += 1
    return {
        "n_personas": len(personas),
        "personas_with_material": len(filled),
        "personas_with_brief": with_brief,
        "brief_coverage": round(with_brief / len(personas), 4) if personas else 0.0,
        "n_queries": len(queries),
        "unique_query_ratio": round(len(set(queries)) / len(queries), 4) if queries else 0.0,
        "identical_url_pairs": identical_pairs,
        "all_material_distinct": len(filled) == 0 or identical_pairs == 0,
    }


def positive_int(text: str) -> int:
    """argparse type: reject 0/negatives (they silently produce broken tasks)."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected an integer, got {text!r}")
    if value < 1:
        raise argparse.ArgumentTypeError("must be a positive integer, e.g. 2")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description="Write one isolated interview task per persona.")
    parser.add_argument("--brief", "--concept", dest="concept", required=True,
                        help="Research brief Markdown (any study object)")
    parser.add_argument("--personas", required=True, help="Persona CSV path")
    parser.add_argument("--plan", help="plan.json from the agent: criteria, answer modes, web-check policy")
    parser.add_argument("--questions", help="Question list (JSON or one per line); defaults to an example set")
    parser.add_argument("--research", help="Per-persona research pack from the agent")
    parser.add_argument("--research-strict", action="store_true",
                        help="Fail if any persona lacks its own brief/snippets")
    parser.add_argument("--research-max-snippets", type=positive_int, default=3)
    parser.add_argument("--replicates", type=positive_int, default=2)
    parser.add_argument("--scale", default="purchase_intent",
                        help="Scoring scale tag, passed through to scoring/reporting")
    parser.add_argument("--research-type", default="general",
                        help="Free-form study type tag, used only for archive/reporting")
    parser.add_argument("--price", default="", help="Price/condition text shown to the respondent")
    parser.add_argument("--min-answer-chars", type=positive_int, default=350,
                        help="Minimum characters per replicate in a subagent answer")
    parser.add_argument("--joint-groups",
                        help="JSON with controlled group interviews: {\"groups\": [{\"id\": \"J001\", \"members\": [\"p001\",\"p002\"]}]}")
    parser.add_argument("--resume", action="store_true",
                        help="Skip regenerating tasks whose results/<id>.json already exists (skeleton still contains every entry)")
    parser.add_argument("--tasks-dir", help="Directory for tasks/results (default: <out dir>/interviews)")
    parser.add_argument("--out", required=True, help="Responses skeleton JSON path")
    parser.add_argument("--prompts-out", help="Optional JSONL of every rendered prompt")
    args = parser.parse_args()

    if args.replicates < 1:
        raise SystemExit("--replicates must be at least 1")

    concept = read_concept(args.concept)
    personas = read_personas(args.personas)
    if not personas:
        raise SystemExit("Persona CSV is empty")
    pids = [persona_id(p, i) for i, p in enumerate(personas, start=1)]
    if len(set(pids)) != len(pids):
        raise SystemExit(f"Persona CSV has duplicate ids: {sorted({p for p in pids if pids.count(p) > 1})}")
    questions_dropped: List[str] = []
    question_items = load_question_items(args.questions, questions_dropped)
    if not question_items:
        raise SystemExit("Question list is empty")
    if questions_dropped:
        # Dropping a question renumbers every later qid, so the task files and
        # questions.json would disagree without this warning.
        print("warning: 以下题目没有题干，已跳过，题号会顺移：" + "；".join(questions_dropped),
              file=sys.stderr)

    # plan.json is a contract, not documentation: criteria go into every
    # prompt, modes are assigned per persona, web policy gates the fact block.
    plan: Dict[str, Any] = {}
    if args.plan:
        plan_path = Path(args.plan)
        if not plan_path.is_file():
            raise SystemExit(f"plan.json not found: {plan_path}")
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        if not (plan.get("decision") or {}).get("criteria"):
            raise SystemExit("plan.json has no decision.criteria; run validate.py plan first")
    criteria = ((plan.get("decision") or {}).get("criteria") or []) if plan else []
    crit_block = criteria_block(criteria)
    web_check = bool((plan.get("answers") or {}).get("web_check")) if plan else False
    shares = ((plan.get("answers") or {}).get("modes") or {}) if plan else {}
    mode_map = assign_answer_modes(pids, shares) if plan else {}

    research = load_research(args.research) if args.research else {}
    if args.research_strict:
        missing = [p for p in pids if not has_material(research.get(p))]
        if missing:
            raise SystemExit(f"--research-strict: personas without research material: {missing}")

    tasks_root = Path(args.tasks_dir) if args.tasks_dir else Path(args.out).parent / "interviews"
    (tasks_root / "tasks").mkdir(parents=True, exist_ok=True)
    (tasks_root / "results").mkdir(parents=True, exist_ok=True)

    joint_groups: List[Dict[str, Any]] = []
    if args.joint_groups:
        if not args.plan:
            raise SystemExit("--joint-groups requires --plan: a group negotiation must answer the same criteria")
        joint_groups = load_joint_groups(args.joint_groups, pids)

    # Resume: already-answered tasks are NOT rewritten, but their skeleton
    # entries stay, so collect_interviews still sees the whole study.
    done_ids: set = set()
    if args.resume:
        done_ids = {p.stem for p in (tasks_root / "results").glob("*.json")}

    prompts: List[Dict[str, Any]] = []
    responses: List[Dict[str, Any]] = []
    task_entries: List[Dict[str, Any]] = []
    token_totals = {"input": 0, "output": 0, "total": 0}

    for idx, persona in enumerate(personas):
        pid = persona_id(persona, idx + 1)
        persona = {**persona, "id": pid}
        item = research.get(pid) if research else None
        block = build_research_block(item, args.research_max_snippets)
        snippets = (item.get("snippets") or [])[:args.research_max_snippets] if item else []
        urls = [s.get("url", "") for s in snippets if s.get("url")]
        result_rel = f"results/{pid}.json"
        mode = mode_map.get(pid)
        # Perfunctory respondents get a third-word floor, not a waiver: still
        # has to answer, just not write an essay.
        floor = max(120, args.min_answer_chars // 3) if mode == "perfunctory" else args.min_answer_chars
        style = style_block(mode)
        base_prompt = render_prompt(persona, concept, args.price, block, question_items,
                                    criteria=crit_block, style=style, web=web_check)

        task_text = render_task_md(pid, base_prompt, args.replicates, result_rel, floor,
                                   question_items=question_items)
        resumed = pid in done_ids
        if not resumed:
            (tasks_root / "tasks" / f"{pid}.md").write_text(task_text, encoding="utf-8")
        est = estimate_tokens(task_text, args.replicates) if not resumed else {"input": 0, "output": 0, "total": 0}
        for key in token_totals:
            token_totals[key] += est[key]
        task_entries.append({
            "persona_id": pid,
            "task_file": f"tasks/{pid}.md",
            "result_file": result_rel,
            "replicates": args.replicates,
            "min_answer_chars": floor,
            "answer_mode": mode or "deliberate",
            "resumed": resumed,
            "research_snippet_count": len(snippets),
            "has_brief": bool((item or {}).get("brief")),
            "est_tokens": est,
        })

        for replicate in range(1, args.replicates + 1):
            note = f"第 {replicate} 轮：按任务文件“多轮怎么答”里的第 {replicate} 条作答，情境与其它轮不同。"
            prompts.append({
                "persona": persona,
                "replicate": replicate,
                "scale": args.scale,
                "research_type": args.research_type,
                "research_snippet_count": len(snippets),
                "stateless_request": True,
                "prompt": render_prompt(persona, concept, args.price, block, question_items, note,
                                        criteria=crit_block, style=style, web=web_check),
            })
            responses.append({
                "persona": persona,
                "concept": concept,
                "price": args.price,
                "scale": args.scale,
                "research_type": args.research_type,
                "questions": question_items,
                "replicate": replicate,
                "answer_mode": mode or "deliberate",
                "min_answer_chars": floor,
                "research_urls": urls,
                "research_snippet_count": len(snippets),
                "response": "",
                "qa": [],
            })

    # Controlled joint interviews: one subagent plays all members of ONE group
    # and negotiates. This is the deliberate exception to one-person isolation.
    by_pid = dict(zip(pids, personas))
    for group in joint_groups:
        gid = group["id"]
        members: List[Tuple[Dict[str, str], Optional[str]]] = []
        for mp in group["members"]:
            persona = {**by_pid[mp], "id": mp}
            members.append((persona, mode_map.get(mp)))
        joint_prompt = render_joint_prompt(members, concept, args.price, crit_block,
                                           question_items, web=web_check)
        result_rel = f"results/{gid}.json"
        # Two people negotiating writes more than one person answering.
        floor = max(args.min_answer_chars, 500)
        task_text = render_joint_task_md(gid, members, joint_prompt, args.replicates,
                                         result_rel, floor, question_items=question_items)
        resumed = gid in done_ids
        if not resumed:
            (tasks_root / "tasks" / f"{gid}.md").write_text(task_text, encoding="utf-8")
        est = estimate_tokens(task_text, args.replicates) if not resumed else {"input": 0, "output": 0, "total": 0}
        for key in token_totals:
            token_totals[key] += est[key]
        task_entries.append({
            "persona_id": gid,
            "joint": True,
            "members": group["members"],
            "task_file": f"tasks/{gid}.md",
            "result_file": result_rel,
            "replicates": args.replicates,
            "min_answer_chars": floor,
            "answer_mode": "deliberate",
            "resumed": resumed,
            "est_tokens": est,
        })
        joint_persona = {
            "id": gid, "archetype": "联合访谈组", "joint": True,
            "members": group["members"], "note": group.get("note"),
        }
        for replicate in range(1, args.replicates + 1):
            prompts.append({
                "persona": joint_persona,
                "joint": True,
                "replicate": replicate,
                "scale": args.scale,
                "research_type": args.research_type,
                "stateless_request": True,
                "prompt": joint_prompt,
            })
            responses.append({
                "persona": joint_persona,
                "joint": True,
                "concept": concept,
                "price": args.price,
                "scale": args.scale,
                "research_type": args.research_type,
                "questions": question_items,
                "replicate": replicate,
                "answer_mode": "deliberate",
                "min_answer_chars": floor,
                "response": "",
                "qa": [],
            })

    if args.prompts_out:
        prompts_path = Path(args.prompts_out)
        prompts_path.parent.mkdir(parents=True, exist_ok=True)
        with prompts_path.open("w", encoding="utf-8") as f:
            for item in prompts:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(responses, ensure_ascii=False, indent=2), encoding="utf-8")

    manifest = {
        "mode": "subagent",
        "plan": args.plan or "",
        "plan_criteria": [c.get("label") for c in criteria],
        "answer_modes": {pid: mode_map.get(pid, "deliberate") for pid in pids},
        "web_check": web_check,
        "joint_groups": joint_groups,
        "resume": bool(args.resume),
        "scale": args.scale,
        "research_type": args.research_type,
        "questions": question_items,
        "questions_dropped": questions_dropped,
        "price": args.price,
        "n_personas": len(personas),
        "replicates": args.replicates,
        "min_answer_chars": args.min_answer_chars,
        "tasks_dir": str(tasks_root),
        "tasks": task_entries,
        "token_estimate": {
            **token_totals,
            "per_subagent_avg": round(token_totals["total"] / max(len(task_entries), 1)),
            "note": "粗略估算，含每个子代理自身的系统提示与工具定义开销；实际以模型计费为准。",
        },
        "next_step": (
            "把 tasks/<id>.md 分别交给一个独立无状态子代理（单人任务一人一个，绝不合并到同一上下文）；"
            "唯一例外是联合任务 tasks/J*.md——一个子代理同时扮演该组的全部成员并协商。"
            "每个子代理把结果写到 results/<id>.json；全部完成后运行 collect_interviews.py。"
        ),
    }
    if research:
        manifest["research"] = research_audit(research, personas)
    manifest_path = tasks_root / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    n_resumed = sum(1 for t in task_entries if t.get("resumed"))
    summary: Dict[str, Any] = {
        "status": "ok",
        "tasks_dir": str(tasks_root),
        "n_tasks": len(task_entries),
        "n_prompts": len(prompts),
        "n_joint_groups": len(joint_groups),
        "n_resumed": n_resumed,
        "resume": bool(args.resume),
        "replicates": args.replicates,
        "n_questions": len(question_items),
        "questions_source": args.questions or "fallback_example",
        "plan": args.plan or "",
        "plan_criteria": len(criteria),
        "answer_modes": {m: sum(1 for v in mode_map.values() if v == m) for m in ANSWER_MODES if m in mode_map.values()},
        "web_check": web_check,
        "manifest": str(manifest_path),
        "token_estimate": manifest["token_estimate"],
        "next_step": manifest["next_step"],
        "warning": (
            "subagent mode writes empty responses. Each persona must be answered inside its OWN "
            "stateless subagent; never merge several personas into one conversation."
        ),
    }
    if research:
        summary["research"] = manifest["research"]
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
