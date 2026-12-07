#!/usr/bin/env python3
"""SessionStart hook: put this project's rules in front of the agent before any task.

Why a hook instead of a sentence in CONTRIBUTING.md: a rule you have to remember
is a rule that gets skipped. This injects a compact digest (not the whole file)
so the agent knows AGENTS.md exists, what its two root rules are, and that it
must be read before touching code.

Kept under ~600 chars on purpose: context is paid for on every session.
"""

from __future__ import annotations

import json
import sys

DIGEST = (
    "【项目规则 · 开工必读】本仓库有 AGENTS.md，动手前先读它。两条根规则：\n"
    "1) Agent 已经会的不要用代码再做一遍。三问定归属——错了会不会静默？同样输入会不会漂移？"
    "是否需要判断/措辞/取舍？前两个「会」→ 写脚本，第三个「是」→ 交给 Agent。"
    "人设、问法、抽检、报告措辞永远归 Agent。\n"
    "2) 只写任务需要的那部分代码：先读再改，能删就删。不可削减四条——隔离、可复现、档案完整性、披露。\n"
    "另有：口径规则（状态词封闭、每个数字带分母、分布像≠排序准、排序需护栏）、"
    "规则与实现的偏差登记表、改完必跑 unittest + validate_local + 一次真实小样本。\n"
    "回复结尾交代：跳过了什么、没检查什么、哪块风险最高。"
)


def main() -> int:
    try:
        raw = sys.stdin.read()
        if raw.strip():
            json.loads(raw)  # validate; contents are not needed
    except Exception:
        pass  # malformed stdin must never block the session

    payload = {
        "continue": True,
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": DIGEST,
        },
    }
    out = json.dumps(payload, ensure_ascii=False)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    sys.stdout.write(out)
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
