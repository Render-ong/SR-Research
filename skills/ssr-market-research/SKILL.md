---
name: ssr-market-research
description: "Workflow for running any simulated-respondent research with one isolated stateless subagent per persona — research brief for any object (product, price, copy, process, policy, internal proposal), agent-written persona panel, per-persona web research with an LLM-written brief, agent-designed question sets and scales, collection audit, true Semantic Similarity Rating scoring, deterministic summary/segments, and a verified archive."
---

# 模拟真人调研 Skill

本 Skill 是一套**通用的模拟真人调研工作流**，不是市场调研专用。只要一个问题能写成"某类人看到某样东西后会怎么判断"，就可以用：

```text
plan.json（我写 + 机械自检）→ 研究简报（任何对象）→ 人设库（我写）
→ 逐人联网研究 + 每人自己的 brief → 一人一子代理独立访谈
→ 汇总体检 → SSR 语义评分 → 统计事实 → 定性分析 → 报告 → 档案校验
```

**只有 5 个脚本**，各守一件我做不稳的事：

| 脚本 | 守什么 |
|---|---|
| `validate.py` | 唯一的机械关卡：四问自检、判据覆盖、配额偏差、分数可比性 |
| `run_survey.py` | 一人一份任务文件的扇出与隔离；50–100 人时我容易漏人、串资料 |
| `collect_interviews.py` | 合流 + 硬拦截：缺失、空答、纯数字、占位、跨人设复制、多轮换措辞；回填逐题 `qa` 并生成 `qa_matrix.csv` |
| `score_ssr.py` | embedding + SSR 公式；向量与数值不能由我"估" |
| `run_store.py` | `init` 建档案、`analyze` 算统计事实、`verify` 查完整性 + sha256 + 打包 |

人设、问法、研究 brief、定性分析、报告由我做。脚本不替我设计调研。

## 何时使用

- 方案/概念筛选、需求与痛点摸底、定价与付费意愿、品牌与定位、文案与投放、渠道与触点、体验与流程预期、留存与流失、竞品替代；
- B2B 采购决策链、政策/制度/社区方案征询、内部改革方案评议；
- 在真人调研前挖掘反对意见、预演沟通风险、排出"先找谁聊"的优先级；
- 希望每个受访者基于**不同的真实公开资料**理解研究对象，而不是只靠模型内部知识。

## 不要用于

- 最终定价、销量或市场规模预测；
- 法律、监管、医疗、金融高风险决策；
- 冷门新品类且没有任何真实语料；
- 把合成引语冒充真人反馈，或把政策类模拟意见说成民意；
- 用 AI 冒充真人可用性测试；
- 用 fallback 后端的结果下任何结论。

## 三种模式

| 模式 | 用途 |
|---|---|
| 交互模式 | 完整走 10 步（含建档案与归档），每个决策点先向用户确认 |
| 快速模式 | 一句话描述 + 20–30 人、单轮、轻量模型，只用于练手和流程验证 |
| 对比模式 | 2–4 个版本，**同一批人设 CSV、同一套问法、同一份资料、同一评分内核** |

三种模式都必须有 `plan.json` 与 `plan_check.json`——快速模式可以写得很短，但归档 `verify --strict` 会查这两份文件。

访谈成本随人数线性增长：先小样本试跑，再放量。

---

## 标准流程

### 前置步骤（仅首次）：环境准备

**面向市场新用户：装上 WorkBuddy、打开本专家就能用。** 不假设用户装了 Python 环境、提前下好了模型、或手上有 API Key；不把开发机器上的路径/环境名讲给用户。第一次评分前由我执行（用户只需同意联网）：

```bash
python -m pip install -r requirements.txt
python -m pip install "git+https://github.com/pymc-labs/semantic-similarity-rating.git"
HF_ENDPOINT=https://hf-mirror.com python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('BAAI/bge-small-zh-v1.5')"
```

Windows PowerShell 用 `$env:HF_ENDPOINT="https://hf-mirror.com"`。装完跑一条冒烟：
`python $S/score_ssr.py --text "我想买" --out /tmp/ssr-smoke.json --backend local --allow-download`（`--out` 是必填项，`$S` 见下一步）。默认模型 `BAAI/bge-small-zh-v1.5`，可改（`--local-model` / `--local-model-path`）。下载地址、国内镜像、三家云端 API 的获取步骤见 `references/EMBEDDING_SETUP.md`。

### 前置步骤 2（每次调研开头）：建研究档案目录

**一次调研 = 一个文件夹。** 下面的命令在专家包根目录执行；若当前目录不同，把 `S` 指到本技能目录下的 `scripts`。

```bash
S=skills/ssr-market-research/scripts
RUN=output/runs/20261127-menghu
python $S/run_store.py init \
  --run-dir "$RUN" --name "隔音窗概念测试" \
  --research-type concept --scale purchase_intent \
  --price "800-1500元/平方米" --replicates 2
```

`--research-type` 只作标签，不影响问法。建好后研究简报写进 `$RUN/01_brief/brief.md`，问题清单写进 `$RUN/01_brief/questions.json`，人设写进 `$RUN/02_personas/personas.csv`。已有现成文件时才用 `--brief` / `--personas` 复制进来。

> 后续命令沿用这里的 `$S` 与 `$RUN`；换终端时先重新赋值。

**不要把所有文件平铺在 `output/` 里**，否则报告里的"数据归档"章节指不到东西。

### 1. 先写研究计划并自检（在写人设之前）

**一次调研唯一的计划契约是 `$RUN/01_brief/plan.json`，由我直接写，没有草稿脚本。** 它把"问对问题 / 问对人 / 问对地方 / 问对决策类型"钉成后面每一步都会读的东西：判据进每个人的任务文件，回答方式进提示词，联网政策决定要不要写核实标记。

按 `references/STUDY_PLAN.md` 里那一份完整示例推导你自己的版本，然后攻击它一遍，把最可能错的两点写进 `self_check.likely_failures`。写完**先单独自检计划本体**（此时人设和问题还没写，不能带 `--personas` / `--questions`，否则脚本读不到文件会直接报错）：

```bash
python $S/validate.py plan --plan "$RUN/01_brief/plan.json" \
  --report "$RUN/01_brief/plan_check.json" --strict
```

`validate.py` 只做机械检查（字符串、枚举、比例、词覆盖），错误必须改；警告要么改，要么在报告限制里写清为什么留。枚举拼错（`prcie` / `bnoundd`）、地点留空都会直接拦住。

人设与问题清单写完（第 2、3 步之后）**再带全参跑一次同一个关卡**——这一遍才会核对"分段有没有人""每类人是否够数"，并覆盖上一次的 `plan_check.json`：

```bash
python $S/validate.py plan --plan "$RUN/01_brief/plan.json" \
  --personas "$RUN/02_personas/personas.csv" \
  --questions "$RUN/01_brief/questions.json" \
  --report "$RUN/01_brief/plan_check.json" --strict
python $S/validate.py questions --questions "$RUN/01_brief/questions.json" \
  --plan "$RUN/01_brief/plan.json" --strict
python $S/validate.py quota --personas "$RUN/02_personas/personas.csv" \
  --quota "$RUN/01_brief/quota.json" --report "$RUN/01_brief/quota_report.json" --strict
```

`questions` 独立核对"每条判据有没有题问到"，`quota` 看分段偏差。**两次 `plan` 不能合并成一次**：第一遍保证计划本身站得住，第二遍保证计划落到具体人和题上仍然站得住。

`--report` 产出的 `plan_check.json` 是归档必填文件：`run_store.py verify --strict` 会查它存在、且自检没有被拦。规范与示例见 `references/STUDY_PLAN.md`。

### 2. 判断调研类型，设计问法与量表

先回答设计五问（决策 / 角色 / 刺激物 / 量化 / 用途），再写 6–8 个问题。**问法按五问推导，不查表。** 三个示例：

| 类型 | 问题骨架示例 |
|---|---|
| 概念筛选 | 第一反应 → 对应生活里哪件具体的事 → 最打动/最像空话的一句 → 最不信哪点、要什么证据 → 什么情况下立刻放弃 |
| 定价 | 看到价格第一反应 → 拿什么作参照、那个参照多少钱 → 哪部分能接受/哪部分不该收 → 涨 20% 怎么办、降 20% 会不会立刻买 |
| 政策/内部方案 | 读完第一反应 → 觉得冲着谁来的 → 对钱/时间/流程的实际影响 → 哪句话最容易被误解 → 什么配套能接受、会不会反对 |

完整示例卡见 `references/RESEARCH_PLAYBOOKS.md`；其余类型按同一结构自己写，存成 `questions.json`：

```json
{"questions": [
  {"qid": "q1", "text": "你的第一反应是什么？", "criterion": "c1"},
  {"text": "它和你生活里的哪件具体的事有关？"},
  "什么情况下你会放弃？"
]}
```

`qid` 可以省略（脚本按题序补 `q1..qN`，重跑一致）；写了就必须唯一——重复会被自动改名（`q1` → `q1-2`），改名后报告里的题号也跟着变。题号只用字母/数字/`_`/`-`、最长 12 字符，它是逐题回答、`qa_matrix.csv`、报告附录三张表之间的唯一连接键。`criterion` 用来声明这道题对应 `plan.json` 的哪条判据，可省，填错只 warning。题面为空的题会被跳过（后面题号顺移），脚本会警告。

`run_survey.py --questions` 接受 JSON 或每行一问的 txt，**完全替代**内置示例集。正式研究一律用 `questions.json`：`questions.json` 是归档必填、要过 `validate.py questions` 关卡、也是 `criterion` 挂判据的唯一载体；txt 只够临时试跑，不进档案。

量表（`--scale`）：

| `--scale` | 用于 | 1 分 | 5 分 |
|---|---|---|---|
| `purchase_intent` | 会不会买 | 肯定不会买 | 肯定会买 |
| `appeal` | 有没有吸引力 | 完全没有吸引力 | 非常有吸引力 |
| `pricing` | 价格是否划算 | 贵得无法接受 | 非常划算 |
| `relevance` | 需求相关性 | 完全不相关 | 极其相关 |
| `attitude` | 总体态度 | 完全负面/反对 | 完全正面/支持 |
| `trust` | 信任度 | 完全不信 | 完全相信 |
| `clarity` | 清楚程度 | 完全看不懂 | 一眼就懂 |
| `agreement` | 同意程度 | 完全不同意 | 完全同意 |
| `custom` | 自定义 | 用户锚定 JSON | 用户锚定 JSON |

至少 4 组锚定语句，每组 5 句，方向必须一致。格式见 `references/SSR_METHODOLOGY.md`。

### 3. 研究简报

用 `templates/research_brief.md`（通用）或 `templates/concept_card.md`（产品概念案例），把决策句、类型、模拟谁、刺激物原文、量表两端、问题、不研究什么、结论怎么用写全，保存为 `$RUN/01_brief/brief.md`。

多版本对比时材料必须等长、等详细度；物理体验类标注"必须真人验证"；政策类写清"征询意见，不是宣传"。

### 4. 写人设库

**由我直接写 CSV，不做随机组合。** 标准字段：

```text
id, age, income, location, occupation, role, budget,
scenario, pain_point, info_source, research_angle, archetype
```

- 同一 `archetype` 内年龄、收入、职业、场景、痛点必须自洽。
- **字段可扩展**：archetype 里多写的键会自动成为 CSV 列、进入访谈提示词、可用于分群。B2B 加 `purchase_authority`/`company_size`，政策加 `stakeholder_role`/`stance`，留存加 `tenure`/`switch_trigger`。
- 快速 20–30 人，标准 50–100 人，正式比较 100+ 人。
- **同一批人设靠复用同一个 CSV 复现**，比较版本时不得改动，也不要重新生成。
- 字段参考：`templates/persona_dimensions.generic.json`（跨行业）、`templates/persona_dimensions.json`（门窗行业）。

**写之前先查持久人设库**：如果用户给过（或之前调研沉淀过）`personas_lib.jsonl`，先读它——相近原型直接复用并按本次调研扩字段，不要从零重造。

**写人设的资料来源**：对目标群体先联网检索真实材料（论坛吐槽、问答、评论、人口/行业统计），把用到的事实来源写进每行的 `grounding_sources` 列。`validate.py quota` 会把没有任何来源的人设单列警告"只能当假设"。

**调研结束后回流**：把本次**验证过的人设**（来源完整、抽检 ≥3 分、无串扰记录）追加回 `personas_lib.jsonl`（按 id 去重，保留 persona 字段 + 来源 + `study_types` + `source_run` + `added_at`），供下一次调研复用——**字段与示例见 `references/PERSONA_DESIGN.md` 的"持久人设库与回流"一节，不要自己发明字段名**。这是人设校准回路：真实语料 → 本次人设 → 检验 → 回流沉淀。**报告里必须写明回流结论（已回流/未回流及原因）**——`verify` 会查这份声明，没写会拦。

### 5. 逐人差异化研究（默认开启）

**默认：用 WorkBuddy 内置联网能力逐人检索，再由我以该角色的口吻写 brief，不要求用户准备搜索 API Key。** 只有两种情况可以关掉：用户明确要**快速模式**（只要流程跑通、不做正式结论），或当前环境**没有可用联网**。关掉时必须在报告"研究资料层"一行写明"本轮未做逐人检索，所有人看到同一份简报"。

**启用 `--research-strict` 时是硬要求**：人设库里的每个人都必须有 brief 或至少 1 条片段，缺一个 `run_survey.py` 直接失败（`personas without research material: [...]`）——不允许"检索了一半就开跑"。

1. 为每人写 2 条以上不重复查询，掺入该人设的地区、职业、场景、痛点；
2. 逐条检索，判断来源质量、剔除营销软文；
3. 用该角色的口吻写 2–4 句 brief（他记住了什么、相信什么、还在怀疑什么）；
4. 写进 `$RUN/03_research/research_pack.json`：

```json
{
  "p001": {
    "brief": "我按每平米报价看了几轮，发现单看型材单价没意义，拆旧、五金、玻璃和安装费都得单列。",
    "snippets": [{"title": "...", "url": "...", "snippet": "...", "query": "...", "source": "web"}]
  }
}
```

**brief 的写法（关键）**：用这个人的口吻、按他的收入/预算/场景/痛点，写他检索完之后"记住并相信了什么"，2–4 句。它是**该人设自己的理解层**，不是全组共用的摘要。禁止替所有人写同一段话。

**检索角度按调研类型换**：市场类用价格行情/真实吐槽/安装售后/竞品对比；政策类用类似方案/执行争议/居民反对/听证记录；B2B 用采购流程/招标要求/合规/同行案例。`--research-strict` 在有人缺资料时直接失败。

### 6. 独立访谈：一人一子代理

**默认：一位受访者 = 一个独立无状态子代理，不需要任何外部 LLM Key。** 每个子代理只拿到一个人设、这个人自己的 brief 与资料，看不到任何其他受访者，因此结构上不可能串扰。

> ⚠️ **先跟用户说清成本，再开跑。** 每个子代理都要重新载入系统提示、工具定义、研究简报、人设与资料。经验值：单人单次约 3k–8k tokens；50 人 × 2 轮 = **30 万–80 万 tokens 量级**。开跑前必须提示，并给出三条降本建议：
> 1. 首次试跑用 **10–15 人 + `--replicates 1`**；
> 2. **轻量受访者通道**：敷衍（perfunctory）与受限（constrained）型受访者的子代理、以及首次试跑的全部子代理，起子代理时直接指定轻量/快速模型（如 `model: lite`）——这些角色的回答短、推理浅，用重模型是浪费；
> 3. **分批 8–10 个并行**，每批完成后立即收集。

```bash
# 6a 生成"每人一个"的独立任务文件 + manifest + token 估算
#    需要模拟夫妻/采购组商量时加：--joint-groups（受控联合访谈，每组一份任务，一个子代理扮演全组）
#    中断后续跑时加：--resume（跳过 results/ 里已有结果的任务，骨架仍含全部条目）
python $S/run_survey.py \
  --brief "$RUN/01_brief/brief.md" --personas "$RUN/02_personas/personas.csv" \
  --plan "$RUN/01_brief/plan.json" \
  --questions "$RUN/01_brief/questions.json" \
  --research-type concept --scale purchase_intent \
  --price "800-1500元/平方米" \
  --replicates 2 \
  --research "$RUN/03_research/research_pack.json" --research-strict \
  --tasks-dir "$RUN/04_interviews" \
  --out "$RUN/04_interviews/responses.json" --prompts-out "$RUN/04_interviews/prompts.jsonl"
```

联合访谈的组定义（`01_brief/joint_groups.json`，需要协商类决策时才用）：

```json
{"groups": [
  {"id": "J001", "members": ["p001", "p002"], "note": "夫妻商量是否换窗"}
]}
```

- 每位成员**只能属于一组**；组 id 不得与 persona id 冲突；`--joint-groups` 必须搭配 `--plan`（协商要围绕同一套判据）。
- 联合任务（`tasks/J*.md`）由**一个子代理同时扮演全组**：先各自表态、再交换理由、允许被说服或坚持，每题每人各自给最终结论，组内必须出现真实分歧。合流体检会豁免联合条目的"跨人设雷同"检查（成员同时参加单人任务，重合是正常的）。
- 断点续跑：子代理中断不需要重来——已完成的人写在 `results/<id>.json` 里，重新运行 6a 并加 `--resume` 即可跳过他们，只补缺失的人。

- 产物：`tasks/<pid>.md`（一人一份）、`results/`、`manifest.json`（含 token 估算与资料覆盖）。
- **逐题作答是硬要求**：任务文件里每个问题前标 `[q1] [q2]`…，子代理必须把题号原样抄进 `qa[].qid`，逐题各写一段 `answer`，再把各题按序连成整段 `response`。`qa` 给附录表格，`response` 是评分唯一输入；子代理漏写 `response` 时脚本按骨架题序代拼，写了就照用（所以别只写一半）。题号被改成 `Q1` 或漏掉，`collect` 只是告警、`verify` 会直接阻断。漏题写「说不清」，不许合并或留空。
- **为什么回答不会千篇一律**：每轮给一条情境示例，情境由子代理自己写，不从固定池里抽。带 `--plan` 时额外注入三样东西：**这次判断要看的判据**（每人都要谈到）、**这一人的回答方式倾向**（认真算账/凭感觉/跟风/习惯/受限/敷衍，按人设 id 稳定分配）、**联网核实规则**（`web_check: true` 时每轮末尾写 `【核实过】事实｜来源 域名` 或 `未查到`/`未联网`）。回答方式只是倾向，情境明显不同就按情境走；敷衍者最低字数降为 120。

```text
# 6b 逐个生成子代理（一人一个，绝不合并）
子代理任务：读取 $RUN/04_interviews/tasks/p001.md，严格按其中的规则作答，
           把结果写入 $RUN/04_interviews/results/p001.json，完成后只回一句。
```

**铁律**：

1. **一个任务文件 = 一个子代理 = 一个全新上下文**；禁止一个子代理连着处理多人，也禁止把多个任务文件拼进同一条提示。**受控例外只有两个**：联合任务 `tasks/J*.md`（一个子代理扮演**同一组**的全部成员并协商，模拟"夫妻商量/采购三人组"），以及合流之后的**追问深挖**（见 6d：另起一个同人设子代理、把原答贴给它续问，只进定性不进评分）。除此之外没有任何例外。
2. 子代理只许读自己的任务文件；不要给它补充"其他人是怎么说的"。
3. 不让 AI 直接输出 1–5 分；只收自由文本。
4. 每人至少 2 次独立回答（`--replicates 2`）；每轮按自己的情境作答。
5. 子代理写完必须落盘到 `results/<persona_id>.json`，不要在对话里贴 JSON 正文。

```bash
# 6c 汇总 + 体检
python $S/collect_interviews.py \
  --responses "$RUN/04_interviews/responses.json" \
  --results-dir "$RUN/04_interviews/results" \
  --plan "$RUN/01_brief/plan.json" \
  --audit-out "$RUN/04_interviews/audit.json" --strict
```

`collect_interviews.py` 是唯一合流点：按 `persona×replicate` 回填 `response`（评分用）与 `qa`（逐题，附录用），检查缺失、过短、纯数字、占位文本、跨人设雷同、多轮雷同。带 `--plan` 时额外出三张表：**判据覆盖**（每条判据有几条回答谈到）、**回答方式**（分配 vs 实际）、**联网核实**（已核实/未查到/未联网/声称核实无来源）。合流同时写 `04_interviews/qa_matrix.csv`（UTF-8 BOM，一题一行，Excel 可直接打开），报告附录三张表从它抄，**不要手打几百行**。`--strict` 拦硬问题，`--strict-diversity` 连"高度雷同"也阻断。**不要在体检未通过时去评分。**

### 6d 追问深挖（可选，定性阶段做；WorkBuddy 原生能力，不加脚本）

多轮答完、体检通过之后，如果抽检或定性阅读发现某些回答**含糊、自相矛盾、关键判据没谈透**，可以顺着原答追问——这是 WorkBuddy 原生的"另起一个子代理"能力，不需要任何脚本支持：

1. **追谁**：挑 2–3 个对结论影响最大的人（不是人人都要追）；
2. **怎么追**：对每个被选中的人**新起一个同人设的子代理**，把 `tasks/<pid>.md` 与 `results/<pid>.json` 里的原答一起贴给它，追加 2–3 个针对性追问，句式顺着原答走（"你刚才说贵，贵在哪？""为什么这么想？""你说会考虑，前提是什么？"）。**这不是恢复对话历史**——原子代理本来就无状态，所谓"续接"只是重新给它同一份人设和原答，让它接着答；
3. **产物**：追问对（人设编号 + 原答摘录 + 追问 + 深挖回答，标"AI 生成"）写进 `06_analysis/followups.md`；原始 `results/<pid>.json` 不改写；
4. **边界**：追问只进**定性分析**，**不进评分**（`score_ssr.py` 只吃主回答，合流也不会把追问当 replicate）；追问是访谈员行为，发生在合流之后，与"一人一子代理独立作答"的铁律不冲突——它是受控例外，如同联合访谈。

**多轮 ≠ 追问**：多轮（`--replicates`）是**独立重答**——每轮换情境把全部问题再答一遍，目的是测稳定性；追问是**顺着上一答深挖**，目的是挖深度。两者目的相反、机制分开，追问对不得混进 replicate，多轮也不许因为"要追问"就破坏各轮独立性。

### 7. 真正的 SSR 评分

**默认：新人零配置。任何真 SSR 后端不可用时直接失败，不静默降级。**

```bash
python $S/score_ssr.py \
  --responses "$RUN/04_interviews/responses.json" --scale purchase_intent \
  --out "$RUN/05_scores/scores.json" --backend local --strict --allow-download --show-trace
```

- 默认模型 `BAAI/bge-small-zh-v1.5`，**不用用户指定，且可修改**：`--local-model` / `--local-model-path`。
- 下载地址、国内镜像、可改模型说明见 `references/EMBEDDING_SETUP.md`。
- `--allow-download` 由我主动加，等于替用户完成下载；不加时严格离线，绝不偷偷联网。

**云端替代路径（用户主动要，或本地下载不通时才用）**

| 推荐 | 服务商 | 模型 | 获取 Key |
|---|---|---|---|
| 首选 | 硅基流动 SiliconFlow | `BAAI/bge-m3`（免费） | `cloud.siliconflow.cn` → 实名 → API 密钥 |
| 备选 | 智谱 AI | `embedding-3` | `open.bigmodel.cn` → API Keys |
| 备选 | 阿里云百炼 | `text-embedding-v3` | 百炼控制台 → API-Key 管理 |

```bash
python $S/score_ssr.py \
  --responses "$RUN/04_interviews/responses.json" --scale trust \
  --out "$RUN/05_scores/scores.json" --backend openai --strict --show-trace \
  --embedding-api-url "<服务商 embeddings 地址>" \
  --embedding-api-key "<用户给的Key>" --embedding-model "<模型名>"
```

Key / 模型名由用户自己申请和填写，**不代填、不写死、不写入任何文件**。

| 后端 | 说明 |
|---|---|
| `local`（默认） | 本地 sentence-transformers，默认 `BAAI/bge-small-zh-v1.5`（可改） |
| `openai` | OpenAI 兼容 `/v1/embeddings`，Key / 模型名由用户填 |
| `official` | 官方 ResponseRater text mode，需下载 MiniLM |
| `auto` | local → openai → official → fallback，结果带 `backend_trace` |
| `fallback` | **词典近似，不是 SSR**，仅冒烟测试 |

结果 JSON 的 `is_true_ssr` 与 `ssr_engine` 标明内核，`--strict` 禁止静默降级。

**锚定敏感性分析（正式比较或对外发布结论前做）**：锚定语句是人工优化的，结论不该绑死在某一套措辞上。写 2–3 套**等价**锚定语句（每组 5 句、1→5 方向一致、语义等价但措辞不同），用 `--scale custom --custom-anchors` 各评一遍，报告写波动区间（如"3.4–3.7，三套锚定共同覆盖"）；结论只写各套结果共同覆盖的方向，某一套单独支持的说法不下强结论。功能脚本已支持，只是这一步要做。

### 8. 统计事实 → 抽检 → 定性分析 → 报告

```bash
# 8a 派生统计事实；--dims 指定分群维度（任意人设字段）
#    需要置信区间时加 --bootstrap 2000：总体与各组均值的 95% 区间
#    多波次对比时加 --against T1/05_scores/summary.json：输出分数位移表（longitudinal）
python $S/run_store.py analyze --run-dir "$RUN" --dims archetype,age,income,role,budget
```

输出 `05_scores/summary.json`（`overall` / `distribution` / `stability` / `bootstrap` / `research` / `segments` / `joint_groups` / `longitudinal`（`--against` 时） / `warnings`）与 `06_analysis/segments.json`。置信区间来自**合成回答的重采样**，用来回答"两组均值差是不是真差异"——**看两组 `ci95` 是否重叠，不要直接比均值**；它仍不是真人抽样误差。联合组（`J*`）的分数在 `joint_groups` 单列，不并入人设分群。"差异明显"的措辞按 `references/RESEARCH_PLAYBOOKS.md` 第 5.1 节的固定阈值执行；多波次（前后测）规范见同文件 5.2 节。

**8b 质量抽检（归档必填，不能省）**：合流体检拦得住缺失/复制/占位，拦不住**又长又空**的回答。由我从 `responses.json` 抽样，**条数按"非空回答条数（人数 × 轮次）"的 10% 算，至少 3 条**——不是按人数算，一个人跑两轮就是两条可抽的样本。逐条按四个问题打 1–5 分，写成 `06_analysis/quality_review.md`（**抽检表必须是该文件第一张表**，`verify` 只数第一张表的行数，少于 `max(3, ceil(10%))` 直接拦；逐题问答表不要写进这个文件，会顶掉抽检表）：

| 条目 | 像不像这个人 | 有没有算自己的账 | 是否触及判据 | 核实标记可信 | 分 |
|---|---|---|---|---|---|

- **像不像这个人**：语气、预算、场景是否贴人设，还是套话；
- **有没有算自己的账**：出现具体金额/现状成本/参照，而不是泛泛说"贵"；
- **是否触及判据**：对照 plan 的 criteria；
- **核实标记可信**：`【核实过】`带真实来源域名才算可信。
- 评分 ≤2 的条目**排除出结论引用**（评分与报告都注明），比例高就回头修提示词重跑，不要硬写报告。敷衍型（perfunctory）回答细节少是设定使然，别因此直接判 2 分，先看"像不像这个人"。

```text
8c 我读 summary.json + responses.json，写 06_analysis/qualitative.md
8d 我按 templates/report.md 写 07_report/report.md
   └ 含"人设库回流"一节：已回流 N 条 / 未回流（说清没通过标准还是本轮没跑）
   └ 含"附录：问答对照"三张表：人设表 / 提问表 / 逐人问答表，逐题展开
   └ 三张表照 02_personas/personas.csv、01_brief/questions.json、
     04_interviews/qa_matrix.csv 抄，不手打；行数 >300 时每题留前 200 字并指到 CSV
   └ 总体档位抄 summary.json 的 overall.verdict，不按平均分重算
```

**8d' 对抗性自检（交互/标准模式固定做，快速模式可跳）**：报告初稿完成后，起一个**反方子代理**攻击它——挑过强的结论、没有原文依据的表述、样本不足却下了判断的分组、把合成引语写得像真人证言的地方。攻击结果逐条核对：站得住的补进证据，站不住的降级措辞或删掉，剩下的写进报告"何时不要相信这些结果"章节。这也是 WorkBuddy 原生能力：一个子代理 + 报告初稿，不加脚本。

**分工**：脚本产出统计事实，我写定性分析与报告。`qualitative.md` 必须引用人设编号、区分多数/少数/个例、写出反例与不敢下的结论。报告章节按决策裁剪，不套固定模板：

- 概念筛选：各方案吸引点/劝退点、谁买账谁抗拒、原话、真人验证。
- 定价：整群劝退的档位、价格以外的反对意见、增项争议、真人价格阶梯。
- 政策/内部方案：各方分歧、误读点、可接受的配套、使用边界。

### 9. 存档：把整次调研交给用户

**这一步不能省。** 用户要拿到的不只是报告，而是"下次还能复查、还能重算、还能交给同事"的完整档案。

```bash
python $S/run_store.py verify --run-dir "$RUN" --strict --zip "output/runs/$(basename $RUN).zip"
```

`verify` 检查必填文件、回答是否为空、评分是否真 SSR（冒烟档案可加 `--allow-fallback`）、汇总体检状态，还做四项弱检查：**抽检表至少 `max(3, 10%)` 条表格行**（空壳文件拦下）、**报告必须写明人设库回流声明**（已回流/未回流及原因——回流执行本身仍由你做）、**`qa_matrix.csv` 数据行等于 `responses.json` 里的题数总和**（一题一行；行数少了说明矩阵被截断，多了说明是上一轮的旧 CSV，混进 legacy 整段行同样拦下）、**报告出现"问答对照"附录**（后两项只在 `responses.json` 带 `qa[]` 时检查，旧档案自动跳过）。然后写 `00_meta/INDEX.md`（完整性、目录树、从哪读起、怎么复跑）与 `00_meta/manifest.json`（每个文件 sha256），可整包 zip 交付。**顺序是 `analyze` → 质量抽检 → 定性分析 → 报告 → `verify`**：抽检不合格就回头补跑，别带着坏样本写报告。

交付时告诉用户三件事：档案目录在哪、先读哪个文件、哪些结论不能信。

### 10. 真人验证

必须输出：找哪些真人、每人问什么、验证哪几个 AI 结论、哪些结论不能信、如何把真人反馈回流到下一轮人设库。规范见 `references/HUMAN_VALIDATION.md`；报告模板已留出对应章节。

---

## 研究档案目录结构

```text
output/runs/<run_id>/
  00_meta/run.json                 运行参数（含 research_type）
  00_meta/INDEX.md                 人读索引（verify 生成）
  00_meta/manifest.json            文件清单 + sha256（verify 生成）
  01_brief/brief.md                研究简报（归档必填）
  01_brief/plan.json               研究计划契约（我写，归档必填）
  01_brief/plan_check.json         计划自检报告（validate plan --report，归档必填）
  01_brief/questions.json          本次问题清单（我写，归档必填）
  01_brief/quota.json              设计配额（我写，可选）
  01_brief/joint_groups.json       联合访谈分组（可选，需要组内协商时我写）
  02_personas/personas.csv         人设库（字段可扩展，复用即复现）
  03_research/research_pack.json   逐人 brief + 片段（可选，我检索并写）
  04_interviews/tasks/*.md         一人一份子代理任务（J* 为联合访谈任务）
  04_interviews/results/*.json     子代理原始输出
  04_interviews/prompts.jsonl      每轮完整提示词（可选）
  04_interviews/responses.json     合并后的回答（response 供评分，qa 为逐题，归档必填）
  04_interviews/qa_matrix.csv      逐题问答矩阵（collect 生成，一题一行，Excel 可开）
  04_interviews/audit.json         汇总体检（缺失/雷同/多样性/逐题覆盖率，归档必填）
  05_scores/scores.json            完整 SSR 结果（归档必填）
  05_scores/summary.json           统计事实：分布/稳定性/置信区间/分群/联合组单列/位移表/资料层（归档必填）
  06_analysis/quality_review.md    质量抽检表（我写，归档必填）
  06_analysis/qualitative.md       定性分析（我写）
  06_analysis/segments.json        任意维度分群（analyze 生成）
  06_analysis/followups.md         追问摘录（可选，6d 追问时我写）
  07_report/report.md              最终报告（我写，归档必填）
  99_logs/run.log                  关键步骤日志
```

`run_store.py` 的 `REQUIRED` / `OPTIONAL` 是这套目录的唯一事实源；改目录先改脚本，再同步这份树。

持久人设库（跨次调研复用，**不进档案**，路径由用户指定或默认放工作区根）：`personas_lib.jsonl`——写人设前先查，调研后把验证过的人设回流进去（见第 4 步）。

---

## 文件说明

| 路径 | 内容 |
|---|---|
| `references/STUDY_PLAN.md` | 研究计划契约：一份完整示例 + 四问自检 + quota 示例 |
| `references/RESEARCH_PLAYBOOKS.md` | 设计五问 + 三张示例卡（概念/定价/政策）+ 差异阈值与多波次对比规范 + 如何推导新类型 |
| `references/REPORT_BLUEPRINTS.md` | 一份报告骨架 + 章节取舍示例 |
| `references/SSR_METHODOLOGY.md` | SSR 公式、后端、指标解释、锚定语句 |
| `references/EMBEDDING_SETUP.md` | 环境准备命令、默认模型与可改方式、三家云端 API |
| `references/PERSONA_DESIGN.md` | 原型人设、字段扩展、数量、分群原则 |
| `references/PROMPT_TEMPLATES.md` | 访谈提示词模板 + 一个填好的示例 + 追问任务模板 |
| `references/RESEARCH_AUGMENTATION.md` | 逐人联网研究、隔离保证、差异化要求、局限 |
| `references/HUMAN_VALIDATION.md` | 真人验证规范 |
| `templates/research_brief.md` | **通用研究简报**（任何调研对象） |
| `templates/concept_card.md` | 产品概念卡（案例） |
| `templates/persona_dimensions.json` | 门窗行业人设示例 |
| `templates/persona_dimensions.generic.json` | 跨行业人设示例（7 类原型 + 额外字段） |
| `templates/research_pack.example.json` | 研究资料包示例（**占位数据**） |
| `templates/report.md` | 报告骨架 + 填写示例 |
| `templates/personas.csv` | 8 人示例人设 |
| `scripts/validate.py` | `plan` / `questions` / `quota` / `compare` 四个机械关卡 |
| `scripts/run_survey.py` | 一人一份任务文件 + manifest + token 估算 |
| `scripts/collect_interviews.py` | 汇总问答、回填 responses 与逐题 qa、生成 qa_matrix.csv、体检缺失/复制/多轮雷同 |
| `scripts/score_ssr.py` | 真正的 SSR 评分（8 个内置量表 + 自定义） |
| `scripts/run_store.py` | 档案：`init` 建目录、`analyze` 统计事实（`--bootstrap` 区间 / `--against` 波次位移）、`verify` 体检+索引+打包 |
| `examples/` | 概念测试与定价研究案例（示例，不是唯一用法） |
