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

ANSWER_MODES = ("deliberate", "affective", "herd", "habit", "constrained",
                "perfunctory", "refusing")
DEFAULT_MODE_SHARES = {
    "deliberate": 0.55, "affective": 0.12, "herd": 0.10,
    "habit": 0.08, "constrained": 0.05, "perfunctory": 0.04, "refusing": 0.06,
}
# 拒答不是"这个人没数据"，但也不能让他把所有话题都推掉——8% 的人拒完全部等于零数据。
# 数字给**主持人**和**审计**用（任务卡里写死，collect 数出来）；**不写进受访者的提示**：
# 实测把"最多推掉 2 个"写给受访者，它每一轮都会附一句「本场拒答计数：1/2」，
# 回答变成了对自己配合度的汇报（见 docs/ARCHITECTURE_PLAN.md §12.9f）。
# 所以受访者那句只说"个别话题"，不给他可数的配额。
# 两处常量必须一致，tests/test_pipeline.py 有断言。
REFUSAL_CAP = 2
# One line each: a nudge, never a script. The persona may override by situation.
MODE_HINTS = {
    "deliberate": "把账算清楚再说：现状花多少、拿什么比、上限在哪。",
    "affective": "先说喜不喜欢、顺不顺眼，感觉先行，理由可以后补甚至讲不清。",
    "herd": "先看身边人怎么做，别人都在用/在换，你也容易跟着走。",
    "habit": "懒得改，沿用现在的办法，除非被迫才重新考虑。",
    "constrained": "其实没多少选择：预算、条件、时间卡着，谈不上喜欢不喜欢。",
    "perfunctory": "懒得细想，简短应付两句就行，别写成长篇分析。",
    "refusing": "有些话题你不愿意碰（收入明细、家里矛盾、被坑的经历）。碰到就直说"
                "「这个我不想细说，换个话题」，别勉强编两句凑数——但只有个别话题会这样，"
                "大部分照常答。",
}
MODE_LABELS = {
    "deliberate": "认真算账", "affective": "凭感觉", "herd": "跟风",
    "habit": "习惯", "constrained": "受限", "perfunctory": "敷衍",
    "refusing": "拒答",
}


def check_mode_tables() -> None:
    """三张表必须覆盖同一组模式，且份额合计为 1。

    缺一项的后果是**静默的**：`shares.get(m, 0)` 拿到 0，`alloc[m]` 永远是 0，
    于是那个模式一次也分不到人——不报错、不告警，只是那一层的负面能力永远是空的。
    宁可在 import 时就炸，也不要等到跑完 12 个人才发现"拒答态一个都没有"。
    """
    modes = set(ANSWER_MODES)
    missing = {
        "DEFAULT_MODE_SHARES": modes - set(DEFAULT_MODE_SHARES),
        "MODE_HINTS": modes - set(MODE_HINTS),
        "MODE_LABELS": modes - set(MODE_LABELS),
    }
    extra = {
        "DEFAULT_MODE_SHARES": set(DEFAULT_MODE_SHARES) - modes,
        "MODE_HINTS": set(MODE_HINTS) - modes,
        "MODE_LABELS": set(MODE_LABELS) - modes,
    }
    for name, diff in {**missing, **extra}.items():
        if diff:
            raise ValueError(f"{name} 与 ANSWER_MODES 不一致：{sorted(diff)}")
    total = sum(DEFAULT_MODE_SHARES.values())
    if abs(total - 1.0) > 1e-9:
        raise ValueError(f"DEFAULT_MODE_SHARES 合计 {total!r}，必须是 1.0")


check_mode_tables()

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


def validate_shares(shares: Dict[str, float]) -> Dict[str, float]:
    """份额表必须是"已知模式 + 0–1 之间"。

    写错键（`refuse` 而不是 `refusing`）在 `shares.get(m, 0)` 下是**静默**的：
    那个模式分到 0 人，多出来的份额按比例摊给其余人，跑起来一切正常，
    只是 plan 里写的东西一件都没生效。负值更糟——`sum(v > 0)` 会把它直接漏掉，
    实测 `{"deliberate":0.5,"refusing":-0.5}` 出来是"全员认真算账"。
    宁可在这里炸，也不要等人去数分配结果。
    """
    unknown = sorted(set(shares) - set(ANSWER_MODES))
    if unknown:
        raise SystemExit(
            f"answers.modes 有未知模式 {unknown}；合法值：{list(ANSWER_MODES)}")
    bad = {m: v for m, v in shares.items()
           if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0 or v > 1}
    if bad:
        raise SystemExit(f"answers.modes 每个份额必须在 0–1 之间：{bad}")
    return {m: float(v) for m, v in shares.items()}


def assign_answer_modes(pids: List[str], shares: Dict[str, float],
                        allow_refusing: bool = True) -> Dict[str, str]:
    """Largest-remainder allocation, stable by persona id. No RNG, no --seed.

    七种模式不可能在 6 个人里各占 1，所以有一层保底（方案 §12.4）：

    - `n ≥ 模式数`：每种至少 1 人；
    - `4 ≤ n < 模式数`：**至少保 `refusing` 与 `perfunctory` 各 1 人**，其余按最大余数补；
    - `n < 4`：不保底，按份额分——人数还没模式多，硬保底会把整批变成"每种一个"。

    保底从**分得最多的那个模式**借人，所以同一份 `personas.csv` 两次分配的每一个
    pid 都一样。借的时候两条底线：保底项自己只在 >1 时才被借；非保底项**优先牺牲
    份额最小的那个**——按枚举顺序借的话，n=4 时第二次保底会把 `deliberate`
    （份额 0.55，整批唯一"认真算账"的基线）抢成 0，留下一批全员凭感觉的人。

    `allow_refusing=False`（问卷模式）：那套流程没有 `refused` 通道，拒答句会被
    当成普通短答写进 `response`，再被评分当成真实态度。所以拒答份额并回
    `deliberate`，也不给 `refusing` 派保底——**分到了人却记不了账，比不分更糟**。
    """
    shares = validate_shares(shares)
    if not allow_refusing and shares.get("refusing"):
        shares = dict(shares)
        shares["deliberate"] = shares.get("deliberate", 0.0) + shares.pop("refusing")
    pool = [m for m in ANSWER_MODES if allow_refusing or m != "refusing"]

    total = sum(v for v in shares.values() if v > 0)
    if not total:
        return {pid: "deliberate" for pid in pids}
    norm = {m: (shares.get(m, 0) / total) for m in pool}
    raw = {m: len(pids) * norm[m] for m in pool}
    alloc = {m: int(raw[m]) for m in pool}
    leftover = len(pids) - sum(alloc.values())
    order = sorted(pool, key=lambda m: (-(raw[m] - alloc[m]), m))
    for m in order[:leftover]:
        alloc[m] += 1

    if len(pids) >= len(pool):
        floors = list(pool)
    elif len(pids) >= 4:
        floors = [m for m in ("refusing", "perfunctory") if m in pool]
    else:
        floors = []
    for mode in floors:
        if alloc[mode]:
            continue
        # 借人：分得多的先借；平手时牺牲份额最小的（别把基线抽空）；
        # 自己是保底项的，只在 >1 时才算候选。
        donors = [x for x in pool
                  if x != mode and (alloc[x] > 1 or (alloc[x] == 1 and x not in floors))]
        if not donors:
            continue
        donor = max(donors, key=lambda x: (alloc[x], -norm[x], -pool.index(x)))
        alloc[donor] -= 1
        alloc[mode] += 1

    slots: List[str] = []
    for m in pool:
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


# ---------------------------------------------------------------------------
# 对话模式（--dialogue）：主持人任务卡
#
# 问卷模式是「一人一份任务文件、一次答完」。对话模式把一次访谈变成逐 turn 的
# 主持过程：主持人每次只问一句，受访者只看见那一句。脚本在这里只渲染契约
# （提纲、预算、每行字段），问什么、追不追仍归 Agent。
# ---------------------------------------------------------------------------

DIALOGUE_DEFAULT_MAX_PROBES = 10

# 受访者只该看到人设、材料和他这一轮被问到的那一句。提纲、后面的题、别的
# 受访者都不给——看见了就不是访谈，是背台词。
DIALOGUE_RESPONDENT_TEMPLATE = """【人设】
{persona_block}
{research_block}
【研究材料】
{concept}
{price_block}
{criteria_block}
{style_block}
【这一轮怎么答】
只回答主持人刚发过来的那一句。不要再答别的问题，不要一次说好几件事，不要输出数字评分。
可以犹豫、可以说不知道、可以说"这个我不想细说"。"""

DIALOGUE_TASK_TEMPLATE = """# 单场访谈主持任务：{pid} · 第 {wave} 波

> 提纲指纹 `{guide_sha}`。这张卡是按这份提纲生成的；提纲改过，卡就不再作数
> （账本按**新**提纲核算，卡里问的还是旧的，两边对不上）。要换提纲就换 tasks-dir。

你现在是这场访谈的**主持人**。你只负责这一个人（{pid}），看不到其他受访者的任何内容，
也不许把这场的内容带到下一场去。**你自己没有 Agent 工具，起不了受访者子代理**（试点实测）：
实际流程是「主代理转发」——你每轮只产出一句提问，主代理把这句问题转给该受访者
（一个独立子代理：只看得到【人设】【材料】和你当轮那一句，不知道提纲，也不知道后面
还要问什么），再把他的原话原样转回来给你。
**transcript 不归你写**：你只产出自然语言，主代理照下面第三节的字段契约用 `json.dumps`
逐行落盘（两档实测：LLM 手写 JSONL 不可靠，一个半角引号就毁整行）。

## 一、提纲（你唯一的问题来源）

{topics_block}

{limits_block}
## 二、一轮怎么做（一次只问一句）

1. 从提纲里挑一个还没问过的主问，把这句问题写出来（可以口语化，**不许改意图、不许加提示**）——
   主代理会替你转发给受访者，再把他的回答转回来。
2. 他答完，决定要不要追问：同一个 `qid` 下追问层数不超过 {depth_note}，第 k 层的 `ask_id` 写 `<qid>-p<k>`。
   追问方向用提纲里给的 `probe_targets`，不要临时开新话题。
3. 你**不写任何文件**：transcript 由主代理落盘（主持人一行 + 受访者原话一行，受访者的话
   原样记录，不润色、不缩写、不拼装）。你的产出只有一句话——下一句提问（或收尾声明）。
4. 追问结束（或判断不必追问）再换下一个主问。全部主问问完就收尾。

## 三、transcript 写入契约（主代理照此用 json.dumps 追加写；你不写文件，只核对内容）

路径 `{transcript_rel}`，每行一个 JSON 对象：

```json
{{"turn":1,"wave":{wave},"speaker":"interviewer","kind":"main","ask_id":"q1","qid":"q1","topic_id":"T1","probe_level":0,"text":"..."}}
{{"turn":2,"wave":{wave},"speaker":"respondent","kind":"main","ask_id":"q1","qid":"q1","topic_id":"T1","probe_level":0,"text":"..."}}
```

- `speaker` 只能是 `interviewer` / `respondent`；`kind` 只能是 `main`（主问）/ `probe`（追问）。
- `ask_id`：主问就是 `qid` 本身；第 k 层追问是 `<qid>-p<k>`。`probe_level` 与它必须一致。
- `topic_id` 按提纲填。脚本会用 `qid` 反查提纲核对，写错即阻断。
- 他明确拒答（"这个我不想细说""换个话题"）时：`respondent` 那行加 `"refused": true`，
  并且**不要换个说法再问一遍**——那是在把他的拒答洗掉。{refusal_note}
- **不要写 `prev` 字段。** 哈希链由 `collect_interviews.py` 封存：LLM 算不出 sha256，
  手写的 `prev` 必然对不上，链一断整份档案就废了。

## 四、硬性规则（机器会拦，拦到就得重来）

- **追问必须续接同一个受访者会话**（不要每轮新建一个）：你的每句提问都带 `ask_id`，
  主代理照它把问题转给**同一个**受访者子代理会话。主持人观察不到转发本身，能观察
  的是结果：**答回来的话接不上他前一轮说过的事时，停下来说明**（多半是主代理新开了
  会话）。新会话的受访者不记得自己刚说过什么，那层"追问"只是另一个人重新编一个答案——
  脚本查不出区别（两句话在 transcript 里照样前后相邻），但它决定这批数据真不真。
- **主代理转回来的是回答，不是你的下一问。禁止把他的回答复述、改写或扩写成你下一轮
  的提问**（两档实测六场同时犯：把上一题答案整段当成下一题的问题念回去，档案里就出现
  「没问却有答案」的假数据）。你下一句提问只能来自提纲或追问方向。
- **口语化改写不许丢限定词**：题目里的「最多」「最近」「会不会」这类限定词丢了，判据
  就真没被问到（实测两场 q4 丢了「最多」，体检报「判据没人谈到」不是误报）。
- 一句话里出现两个问号 = 一次问了两件事 → 拆成两轮。
- 不许诱导："你是不是也觉得…""难道不…""你也觉得…吧"。
- 不许赞美："很好""太棒""非常有意思""说得对"。
- 不许复述他上一轮 ≥12 字的原文再问（回声道会抬高认同）。
- 不许问提纲里标的禁区词。
- 单题追问层数不许超过该 topic 的 `probe_depth_max`。

## 五、预算

- 主问 {n_main} 条，分属 {n_topics} 个 topic。
- 每题追问上限：{depth_note}（`--max-probes` = {max_probes}，两者取小）。
- 整场上限 **{max_turns} 轮问答**（= 主问数 + 各 topic 追问层数之和{override_note}）。
  一轮问答 = 你一句 + 他一句，在 transcript 里是 **2 行**；整场最多 **{max_rows} 行**。
  到了上限就停在当前 topic 结束处，并在对话里说明停在哪。
- 每轮回答不少于 {min_chars} 字{floor_note}。

## 六、收尾

- **不要自己写 responses.json。** `collect_interviews.py` 会从 transcript 派生
  `response` 与逐题 `qa`，并生成 `coverage.json`（覆盖与拒答账本）。
- 全部主问问完后，在对话里只回一句：「{pid} 访谈完成，N turn」（transcript 由主代理落盘封存）。

---

## 附：受访者这一轮的人设与材料（你不直接发消息——主代理转发时，把这段连同你要问的那一句一起交给受访者）

{respondent_context}
"""


def guide_topics(guide: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [t for t in (guide.get("topics") or []) if isinstance(t, dict)]


def dialogue_budget(guide: Dict[str, Any], max_probes: int,
                    max_turns: Optional[int] = None) -> Dict[str, Any]:
    """整场预算：主问数 + 各 topic 追问层数之和。

    两处上限取小：`min(topic.probe_depth_max, --max-probes)`。单题上限（--max-probes）
    和逐 topic 上限不是两套各算各的，否则预算算出来的 turn 数比实际能用的大。
    """
    topics = guide_topics(guide)
    depths = {}
    n_main = 0
    for topic in topics:
        tid = str(topic.get("topic_id") or "?")
        depth = topic.get("probe_depth_max", 0)
        depth = depth if isinstance(depth, int) and depth >= 0 else 0
        depths[tid] = min(depth, max_probes)
        n_main += len(topic.get("main_qids") or [])
    default_turns = n_main + sum(depths.values())
    return {
        "n_topics": len(topics),
        "n_main": n_main,
        "effective_depth": depths,
        "max_probes": max_probes,
        "max_turns": max_turns if max_turns else default_turns,
        "max_turns_default": default_turns,
        "max_turns_overridden": bool(max_turns and max_turns != default_turns),
    }


def render_topics_block(guide: Dict[str, Any], questions: List[Any],
                        depth_by_topic: Dict[str, int]) -> str:
    """把提纲摊成人能读的清单；问题正文从 questions.json 取，保证与题面一致。"""
    text_by_qid: Dict[str, str] = {}
    for idx, item in enumerate(questions, start=1):
        if isinstance(item, dict):
            text_by_qid[str(item.get("qid") or f"q{idx}")] = str(item.get("text") or "").strip()
        else:
            text_by_qid[f"q{idx}"] = str(item or "").strip()
    blocks: List[str] = []
    for topic in guide_topics(guide):
        tid = str(topic.get("topic_id") or "?")
        label = str(topic.get("label") or "").strip()
        depth = depth_by_topic.get(tid, 0)
        lines = [f"### {tid}　{label}（最多 {depth} 层追问）".rstrip()]
        for qid in topic.get("main_qids") or []:
            qid = str(qid)
            lines.append(f"- `{qid}` [主问] {text_by_qid.get(qid, '（题面缺失）')}")
        targets = [str(t).strip() for t in (topic.get("probe_targets") or []) if str(t).strip()]
        if targets:
            lines.append("  追问方向：" + " / ".join(targets))
        off = [str(w).strip() for w in (topic.get("off_limits") or []) if str(w).strip()]
        if off:
            lines.append("  这个 topic 的禁区：" + "、".join(off))
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) if blocks else "（提纲为空：先写 01_brief/guide.json）"


def render_limits_block(guide: Dict[str, Any]) -> str:
    global_off = [str(w).strip() for w in (guide.get("global_off_limits") or []) if str(w).strip()]
    if not global_off:
        return ""
    return "全局禁区（任何 topic 都不许问）：" + "、".join(global_off) + "\n\n"


def render_dialogue_task_md(pid: str, wave: int, guide: Dict[str, Any],
                            questions: List[Any], respondent_context: str,
                            transcript_rel: str, budget: Dict[str, Any],
                            min_chars: int, mode: str = "",
                            guide_sha: str = "") -> str:
    depths = budget["effective_depth"]
    depth_values = [d for d in depths.values() if d]
    if not depth_values:
        depth_note = "0 层"
    elif len(set(depth_values)) == 1:
        depth_note = f"{depth_values[0]} 层"
    else:
        depth_note = "各自 topic 的 probe_depth_max（见上面提纲）"
    # 拒答上限只对"这个人有拒答倾向"的场次写。无条件写等于暗示所有受访者都可以拒，
    # 与"给受访者可数配额就会污染回答"是同一类错误，只是发生在主持人这一侧。
    refusal_note = (
        f"**但整场最多拒 {REFUSAL_CAP} 个 topic**：这个人有拒答倾向，不是拒完全部；"
        "超了就把剩下的问题照常答完（脚本会数出超限的人并告警）。"
        if mode == "refusing" else "")
    # 浮现型受众的门槛在骨架里已经除过三：卡上再写一句"敷衍型按其三分之一"，
    # 主持人会以为 {min_chars} 还要再除一次（真跑 p002 卡上写着"不少于 120 字
    # （敷衍型按其三分之一）"——120 已经是除完的值）。把这件事说成"已算好"而不是
    # 留一个可再除的规则。
    floor_note = ("（这已经是敷衍型的三分之一下限，不要再除）"
                  if mode == "perfunctory" else "（敷衍型人设的这一项已由脚本按人算好）")
    return DIALOGUE_TASK_TEMPLATE.format(
        pid=pid, wave=wave,
        guide_sha=guide_sha or "未记录",
        topics_block=render_topics_block(guide, questions, depths),
        limits_block=render_limits_block(guide),
        transcript_rel=transcript_rel,
        depth_note=depth_note,
        n_main=budget["n_main"], n_topics=budget["n_topics"],
        max_probes=budget["max_probes"], max_turns=budget["max_turns"],
        max_rows=budget["max_turns"] * 2,
        override_note=("，已用 --max-turns 覆盖默认值 "
                       f"{budget['max_turns_default']}") if budget["max_turns_overridden"] else "",
        min_chars=min_chars,
        floor_note=floor_note,
        refusal_note=refusal_note,
        respondent_context=respondent_context,
    )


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


def estimate_tokens(task_text: str, replicates: int, turns: int = 1) -> Dict[str, int]:
    """Rough estimate so the agent can warn about cost BEFORE spawning subagents.

    turns > 1 means dialogue mode: every turn re-sends context, so the input
    side grows with the turn count instead of being a one-off.
    """
    text = task_text + SYSTEM_PROMPT
    base_input = int(len(text) / 1.5) + SUBAGENT_OVERHEAD_TOKENS
    if turns > 1:
        per_turn_input = 500   # 人设 + 材料 + 上一轮问答，粗估
        input_tokens = base_input + per_turn_input * (turns - 1)
        output_tokens = 220 * turns * max(replicates, 1)
    else:
        input_tokens = base_input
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
    parser.add_argument("--replicates", type=positive_int, default=None,
                        help="Independent re-answers per persona (default 2; dialogue mode is 1, use --wave for waves)")
    parser.add_argument("--dialogue", action="store_true",
                        help="Dialogue mode: render a per-interview host card driven by guide.json; "
                             "the transcript (not results/<id>.json) is the artifact")
    parser.add_argument("--guide", help="01_brief/guide.json; required with --dialogue")
    parser.add_argument("--moderator-model", default="",
                        help="Dialogue only: model every moderator subagent must use; recorded "
                             "into manifest.dialogue so the archive shows which model played "
                             "which role (respondents are already in manifest.models)")
    parser.add_argument("--wave", type=positive_int, default=1,
                        help="Interview wave for the transcript name; one run holds one wave "
                             "(pre/post = two run dirs), see SKILL.md 6e")
    parser.add_argument("--max-probes", type=positive_int, default=DIALOGUE_DEFAULT_MAX_PROBES,
                        help="Probe depth cap per question; effective depth = min(topic depth, this)")
    parser.add_argument("--max-turns", type=positive_int,
                        help="Whole-interview turn cap; defaults to n_main + sum(effective depths)")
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

    if args.dialogue:
        # 对话模式下 replicate 不是"多答几遍"，而是一波一场访谈；两者混用会让
        # 同一个 transcript 被两波覆盖。所以：replicates 只能是 1，波次用 --wave。
        if args.replicates and args.replicates > 1:
            raise SystemExit(
                "--dialogue 不支持 --replicates > 1：一波一场访谈，前后测用 --wave 分波次")
        replicates = args.replicates or 1
    else:
        replicates = args.replicates or 2
    if replicates < 1:
        raise SystemExit("--replicates must be at least 1")

    guide: Dict[str, Any] = {}
    guide_sha = ""
    budget: Dict[str, Any] = {}
    if args.dialogue:
        if not args.guide:
            raise SystemExit("--dialogue requires --guide: 逐轮访谈要有提纲，否则主持人只能自由发挥")
        guide_path = Path(args.guide)
        if not guide_path.is_file():
            raise SystemExit(f"guide.json not found: {guide_path}")
        guide = json.loads(guide_path.read_text(encoding="utf-8"))
        if not guide_topics(guide):
            raise SystemExit("guide.json has no topics; run validate.py interview first")
        guide_sha = f"sha256:{hashlib.sha256(guide_path.read_bytes()).hexdigest()}"
        budget = dialogue_budget(guide, args.max_probes, args.max_turns)
        if budget["max_turns"] < budget["n_main"]:
            # 卡上会同时写"主问 6 条"和"整场上限 3 轮"，主持人只能二选一：
            # 要么违反预算，要么漏题。两种都不该让它开跑。
            raise SystemExit(
                f"--max-turns {budget['max_turns']} 少于主问数 {budget['n_main']}："
                f"一场访谈连提纲里的题都问不完（至少 {budget['n_main']}）")
    elif args.guide:
        raise SystemExit("--guide only applies to --dialogue")
    if args.moderator_model and not args.dialogue:
        raise SystemExit("--moderator-model only applies to --dialogue: "
                         "问卷模式没有主持人角色，受访者的模型走 personas.csv 的 model 列")
    if args.dialogue and not args.moderator_model.strip():
        # 不设成 argparse 的 required：这参数只在 --dialogue 下有意义，全局必填会让
        # 所有问卷调用直接报错（硬线 1，CLI 只加不改）。缺了就在分支里拒绝——此前
        # default="" 让「忘传」静默过关，manifest 里连键都不出现（2026-12-10 实测）。
        raise SystemExit(
            "--dialogue requires --moderator-model: 主持人是测量工具的一部分，"
            "跨模型对照要求两臂主持人相同。主持人由主代理自己担当时写「主代理转发」，"
            "起了主持人子代理就写实际模型名。不传则 manifest 里没有这个键，"
            "事后无法证明两臂主持人是否同一。")
    if args.dialogue and args.joint_groups:
        raise SystemExit("--dialogue 不支持联合访谈：一组多人轮流对话会破坏一人一场的隔离")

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
    # 拒答是**对话模式的能力**：只有逐轮 transcript 才有 `refused` 通道。
    # 问卷模式（含联合访谈）一次答完，没有那一行可标，分一个拒答人等于让他的
    # 拒答句以普通短答的身份进入评分——账本里查不到，报告里看不出。
    mode_map = (assign_answer_modes(pids, shares, allow_refusing=bool(args.dialogue))
                if plan else {})
    refusing_downgraded = bool(plan and not args.dialogue and shares.get("refusing"))

    # 模型分配（可选）：personas.csv 的 model 列记录每个人设由哪个模型驱动，
    # 分配本身是文件，可复现性靠「复用同一份 CSV」，不靠随机种子。
    # 列存在就全量登记（没填的记 null）；列不存在不写 manifest，旧行为不变。
    model_map: Dict[str, Optional[str]] = {}
    if any("model" in p for p in personas):
        model_map = {pid: (str((p.get("model") or "")).strip() or None)
                     for pid, p in zip(pids, personas)}

    research = load_research(args.research) if args.research else {}
    if args.research_strict:
        missing = [p for p in pids if not has_material(research.get(p))]
        if missing:
            raise SystemExit(f"--research-strict: personas without research material: {missing}")

    tasks_root = Path(args.tasks_dir) if args.tasks_dir else Path(args.out).parent / "interviews"
    (tasks_root / "tasks").mkdir(parents=True, exist_ok=True)
    (tasks_root / "results").mkdir(parents=True, exist_ok=True)
    if args.dialogue:
        (tasks_root / "transcripts").mkdir(parents=True, exist_ok=True)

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
    stale_cards: List[str] = []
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

        if args.dialogue:
            # 对话模式：任务卡是给主持人的，不是给受访者的。受访者只拿到人设、
            # 材料与当轮那一句，看见提纲就等于背台词。
            transcript_rel = f"transcripts/{pid}__w{args.wave}.jsonl"
            respondent_context = DIALOGUE_RESPONDENT_TEMPLATE.format(
                persona_block=render_persona_block(persona),
                research_block=block,
                concept=concept,
                price_block=f"\n【价格 / 条件】\n{args.price}\n" if args.price.strip() else "",
                criteria_block=crit_block.strip(),
                style_block=style.strip(),
            )
            task_text = render_dialogue_task_md(
                pid, args.wave, guide, question_items, respondent_context,
                transcript_rel, budget, floor, mode=mode or "", guide_sha=guide_sha)
            resumed = (tasks_root / transcript_rel).is_file()
            # 续跑只按"transcript 在不在"判断，所以提纲改过之后旧卡会被静默沿用：
            # 卡里问的是旧题，账本按新提纲核算，两边对不上而没有任何一处报错。
            # 不自动覆盖（会打断进行中的访谈），只把差异说出来。
            if resumed and guide_sha:
                card = tasks_root / "tasks" / f"{pid}.md"
                head = card.read_text(encoding="utf-8")[:400] if card.is_file() else ""
                found = re.search(r"提纲指纹 `([^`]+)`", head)
                if not found or found.group(1) != guide_sha:
                    stale_cards.append(pid)
            result_rel = transcript_rel
        else:
            transcript_rel = ""
            resumed = pid in done_ids
            task_text = render_task_md(pid, base_prompt, replicates, result_rel, floor,
                                       question_items=question_items)
        if not resumed:
            (tasks_root / "tasks" / f"{pid}.md").write_text(task_text, encoding="utf-8")
        est = (estimate_tokens(task_text, replicates,
                               turns=budget["max_turns"] if args.dialogue else 1)
               if not resumed else {"input": 0, "output": 0, "total": 0})
        for key in token_totals:
            token_totals[key] += est[key]
        entry: Dict[str, Any] = {
            "persona_id": pid,
            "task_file": f"tasks/{pid}.md",
            "result_file": result_rel,
            "replicates": replicates,
            "min_answer_chars": floor,
            "answer_mode": mode or "deliberate",
            "resumed": resumed,
            "research_snippet_count": len(snippets),
            "has_brief": bool((item or {}).get("brief")),
            "est_tokens": est,
        }
        if args.dialogue:
            entry.update({
                "interview_mode": True,
                "wave": args.wave,
                "transcript": transcript_rel,
                "guide_id": str(guide.get("guide_id") or ""),
                "guide_sha256": guide_sha,
                "max_turns": budget["max_turns"],
                "probe_depth_max": budget["effective_depth"],
            })
        if model_map:
            entry["model"] = model_map.get(pid)
        task_entries.append(entry)

        for replicate in range(1, replicates + 1):
            note = f"第 {replicate} 轮：按任务文件“多轮怎么答”里的第 {replicate} 条作答，情境与其它轮不同。"
            prompts.append({
                "persona": persona,
                "replicate": replicate,
                "scale": args.scale,
                "research_type": args.research_type,
                "research_snippet_count": len(snippets),
                "stateless_request": True,
                "dialogue": bool(args.dialogue),
                "prompt": (respondent_context if args.dialogue
                           else render_prompt(persona, concept, args.price, block, question_items, note,
                                              criteria=crit_block, style=style, web=web_check)),
            })
            answers_entry: Dict[str, Any] = {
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
            }
            if args.dialogue:
                answers_entry.update({
                    "interview_mode": True,
                    "wave": args.wave,
                    "transcript": transcript_rel,
                    "guide_id": str(guide.get("guide_id") or ""),
                    "guide_sha256": guide_sha,
                })
            responses.append(answers_entry)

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
        task_text = render_joint_task_md(gid, members, joint_prompt, replicates,
                                         result_rel, floor, question_items=question_items)
        resumed = gid in done_ids
        if not resumed:
            (tasks_root / "tasks" / f"{gid}.md").write_text(task_text, encoding="utf-8")
        est = estimate_tokens(task_text, replicates) if not resumed else {"input": 0, "output": 0, "total": 0}
        for key in token_totals:
            token_totals[key] += est[key]
        task_entries.append({
            "persona_id": gid,
            "joint": True,
            "members": group["members"],
            "task_file": f"tasks/{gid}.md",
            "result_file": result_rel,
            "replicates": replicates,
            "min_answer_chars": floor,
            "answer_mode": "deliberate",
            "resumed": resumed,
            "est_tokens": est,
            **({"models": {mp: model_map.get(mp) for mp in group["members"]}}
               if model_map else {}),
        })
        joint_persona = {
            "id": gid, "archetype": "联合访谈组", "joint": True,
            "members": group["members"], "note": group.get("note"),
        }
        # 用算好的 replicates，不用 args.replicates：后者默认 None（对话模式下由
        # 骨架自己定），`None + 1` 会让 --joint-groups 直接 TypeError 崩掉。
        for replicate in range(1, replicates + 1):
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
        "refusing_downgraded": refusing_downgraded,
        "task_stale": sorted(stale_cards),
        "web_check": web_check,
        "joint_groups": joint_groups,
        "resume": bool(args.resume),
        "scale": args.scale,
        "research_type": args.research_type,
        "questions": question_items,
        "questions_dropped": questions_dropped,
        "price": args.price,
        "n_personas": len(personas),
        "replicates": replicates,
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
            "每个子代理把结果写到 results/<id>.json；"
            "每起一个子代理就往 04_interviews/dispatch_log.jsonl 追加一行回执"
            "（pid / model_arg / session_id / kind / ts，格式见 SKILL.md 第 6 步），"
            "model_arg 必须是实际传给该子代理的模型名、与 manifest 登记值一致；"
            "全部完成后运行 collect_interviews.py。"
            if not args.dialogue else
            "tasks/<id>.md 是**主持人**任务卡，一人一场，绝不合并到同一上下文。"
            "子代理环境没有嵌套 Agent 工具（2026-12-08 试点实测），走「主代理转发」："
            "主持人每轮只产出一句提问，由主代理把这句问题转给该受访者的子代理会话、"
            "把受访者原话原样转回主持人；追问续接同一个受访者会话，不每轮新建。"
            "transcript 由主代理单一写入（json.dumps 逐行落盘、不写 prev——封存时 collect 补，"
            "LLM 不写文件——两档实测手写必废），"
            "转发时显式区分回答/提问并把上一句提问原文回传主持人；"
            "每个 (stimulus, 人设) 全新受访者会话、禁止跨档复用——扇出前落 "
            "04_interviews/agent_sessions.json 映射表，每轮转发前查表；"
            "每起一个子代理（受访者或主持人）就往 04_interviews/dispatch_log.jsonl 追加一行回执"
            "（pid / model_arg / session_id / kind / ts，格式见 SKILL.md 第 6 步；"
            "主持人由主代理自己担当时 model_arg 记「主代理转发」、session_id 记 null）；"
            "并发上限 ≈8（超限静默空返回），每轮转发后断言 transcript 行数 +2 且逐行 JSON 合法。"
            "全部访谈结束后运行 collect_interviews.py --transcripts <那个目录>。"
        ),
    }
    if args.dialogue:
        manifest["dialogue"] = {
            "guide": str(args.guide or ""),
            "guide_sha256": guide_sha,
            "wave": args.wave,
            "budget": budget,
            "transcripts_dir": str(tasks_root / "transcripts"),
        }
        if args.moderator_model:
            manifest["dialogue"]["moderator_model"] = args.moderator_model.strip()
    if model_map:
        manifest["models"] = model_map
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
        "replicates": replicates,
        "dialogue": bool(args.dialogue),
        "n_questions": len(question_items),
        "questions_source": args.questions or "fallback_example",
        "plan": args.plan or "",
        "plan_criteria": len(criteria),
        "answer_modes": {m: sum(1 for v in mode_map.values() if v == m) for m in ANSWER_MODES if m in mode_map.values()},
        "refusing_downgraded": refusing_downgraded,
        "task_stale": sorted(stale_cards),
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
    if args.dialogue:
        summary["dialogue"] = manifest["dialogue"]
    if refusing_downgraded:
        summary["refusing_note"] = (
            "plan 里写了 refusing 份额，但本次不是 --dialogue：问卷模式没有 refused 通道，"
            "拒答句会以普通短答的身份进入评分，所以该份额已并回 deliberate。"
            "要测拒答，用 --dialogue 跑。")
    if stale_cards:
        summary["task_stale_note"] = (
            f"{len(stale_cards)} 张任务卡是按另一份提纲生成的（transcript 已存在，"
            "所以没有重写）。卡里问的和账本核算的会对不上——换 --tasks-dir 重开，"
            "或删掉这些 transcript 再跑。")
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
