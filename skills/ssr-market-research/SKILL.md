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

**只有 7 个脚本**，各守一件我做不稳的事（前 5 个是单次 run 的执行层，后 2 个只在多方案 study 里出现）：

| 脚本 | 守什么 |
|---|---|
| `validate.py` | 唯一的机械关卡：四问自检、判据覆盖、配额偏差、分数可比性、**题级分诊**、**锚定体检** |
| `run_survey.py` | 一人一份任务文件的扇出与隔离；50–100 人时我容易漏人、串资料 |
| `collect_interviews.py` | 合流 + 硬拦截：缺失、空答、纯数字、占位、跨人设复制、多轮换措辞；回填逐题 `qa` 并生成 `qa_matrix.csv` |
| `score_ssr.py` | embedding + SSR 公式；向量与数值不能由我"估" |
| `run_store.py` | `init` 建档案、`analyze` 算统计事实、`verify` 查完整性 + sha256 + 打包、`study init/check` 管多方案 |
| `compare_stimuli.py` | 跨方案：配对整簇重抽、`P(rank1)`、`mdd`、排名三态判定 |
| `calibrate.py` | 合成 vs 真人：达成率 / Spearman / KS / MAPE + 偏差方向 / 留出 |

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
| 对比模式 | 2–4 个版本，**同一批人设 CSV、同一套问法、同一份资料、同一评分内核**，放进一个 study 里用 `compare_stimuli` 统一算 |

三种模式都必须有 `plan.json` 与 `plan_check.json`——快速模式可以写得很短，但归档 `verify --strict` 会查这两份文件。

访谈成本随人数线性增长：先小样本试跑，再放量。

---

## 标准流程

### 阶段简报（纪律：每个关键节点给用户一张速读表，不要攒到最后）

每个节点跑完**当场**给用户一张简短表格 + 一句话结论（先状态——过/未过/有保留，再最重要的一个数字或风险；不给「建议」）。表格数据一律抄脚本输出，**不手算、不改写状态词**：

| 节点 | 用户要能一眼看到 | 数据出处 |
|---|---|---|
| 计划过闸（第 1–2 步） | 研究类型、判据清单、题级可模拟性四态与否决码 | `validate.py plan / triage` 输出 |
| 人设库就绪（第 4–5 步） | 人设数、原型覆盖、来源等级 A/B/C、有无逐人联网摘要 | `personas.csv` / `personas_meta.json` |
| 任务卡生成后（第 6 步，**扇出烧 token 前必须等用户确认**） | **分配总表**：pid｜原型｜回答方式（七态）｜**驱动模型**｜对话轮数预算或问卷题数；token 总估算与人均；主持人模型（对话模式）；多模型时各臂人数平衡与否 | `manifest.json`（`models` / `dialogue` / `token_estimate`） |
| 收集体检后（collect --strict） | 话题覆盖四态计数（covered/thin/refused/unasked）、thin 人设名单、拒答计数与超限告警、哈希链封存结果 | `audit.json` / `coverage.json` |
| 评分与统计后（第 7–8a 步） | 均值 ± 区间（**注明 ci_method**）、n_eff 与总调用数、ρ/deff/mdd、拒答覆盖拆分、models 计数、`segments.model` 有无模型伪影、抽检均分与 ≤2 分条目数 | `summary.json` / `quality_review.md` |
| 跨模型对照后（若做了） | 三态 gate、Spearman、最大配对均分差与阈值（0.85/0.2） | `08_compare/cross_model.json` |
| 存档校验后（第 9 步） | verify 三态结果与问题清单（有则全文列出）、INDEX 与 zip 路径 | `verify` 输出 / `00_meta/` |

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

`--research-type` 只作标签，不影响问法。建好后研究简报写进 `$RUN/01_brief/brief.md`，问题清单写进 `$RUN/01_brief/questions.json`，人设写进 `$RUN/02_personas/personas.csv`（同时在 `02_personas/personas_meta.json` 声明来源等级，见 8h），披露清单写进 `$RUN/01_brief/disclosure.json`。已有现成文件时才用 `--brief` / `--personas` 复制进来。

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

**写完先分诊，再开跑。** 每题必须标注这一题到底能不能交给 AI：

```json
{"qid": "q1", "text": "你的第一反应是什么？", "simulatability": "可模拟",
 "evidence": "价格接受度在公开语料里有大量同义表达。"}
```

```bash
python $S/validate.py triage --questions "$RUN/01_brief/questions.json" --strict
```

四态封闭：`可模拟 / 需校准 / 不可模拟 / 结构性禁区`。判禁区必须挂否决码（`V1_真实经历` 问当年为什么选那家、`V2_未来具体值` 问具体什么时候买、`V3_内部信息` 问竞品底价、`V4_敏感属性`、`V5_语料空白`、`V6_合规风险`）；**只要有一道题判禁区，关卡就阻断**——那题转真人，不许用合成答案填空。这份分诊表本身就是交付物：报告要逐题写清哪几道题没交给 AI。

**价格题的另一条硬规则：一档一会话。** 一轮里把 10 个价位一起喂给模型，它会配合你演出一条完美的单调曲线，而且训练语料里的价格是历史价格，偏离常见价格带就越失真。做法是**一个价位一个 run**（study 里就是一个 stimulus），人设里写价格锚（"日常同类单价 3–4 元，超 6 元会犹豫"），题面用**相对指数**（"为你平时同类产品的 1.3 倍"）。代价是拿不到绝对价点——这个本来就不该由合成样本给。

量表（`--scale`）：

| `--scale` | 用于 | 1 分 | 5 分 |
|---|---|---|---|
| `purchase_intent` | 会不会买 | 肯定不会买 | 肯定会买 |
| `appeal` | 有没有吸引力 | 完全没有吸引力 | 非常有吸引力 |
| `pricing` | 价格是否接受（**默认尺子已换成不含价格词的五组**） | 完全不能接受 | 完全能接受 |
| `relevance` | 需求相关性 | 完全不相关 | 极其相关 |
| `attitude` | 总体态度 | 完全负面/反对 | 完全正面/支持 |
| `trust` | 信任度 | 完全不信 | 完全相信 |
| `clarity` | 清楚程度 | 完全看不懂 | 一眼就懂 |
| `agreement` | 同意程度 | 完全不同意 | 完全同意 |
| `pricing-v1` | **已弃用**，只用于复现 2026-12 之前的老档案 | 贵得无法接受 | 非常划算 |
| `custom` | 自定义 | 用户锚定 JSON | 用户锚定 JSON |

内置 `pricing` 的锚定句就是 `templates/anchors/pricing-v2.json` 那五组（`acceptance` / `fairness` / `willingness` / `choice_stance` / `recommendation`），id 为 `builtin-pricing-v2`：价格语义只出现在被测的方案文本里，不出现在尺子里。想要自己改措辞再用 `--scale custom --custom-anchors`，并且**改完必须过体检**：

```bash
python $S/validate.py anchors --file skills/ssr-market-research/templates/anchors/pricing-v2.json --strict
```

`pricing-v1`（四组「贵/价格/划算/预算」）留着只为复现旧档案的 `scores.json`；用新脚本重评旧文本时会得到 `builtin-pricing-v1` 这个 id，与 v2 不同 id、不同哈希，`study check` 因此不会把两把尺子混成一次研究。

体检拦三类硬错：锚定句含被测物（18 个价格/品牌词 + `\d元`/`¥` 之类正则）、某组不是 5 档、中点带强度词（刻度不对称；`不一定` 这类被否定的强度词不算）。

单调性也查，但只用两路**弱**信号，别把它当语义证明：

| 判定 | 含义 | 怎么办 |
|---|---|---|
| `anchor_reversed`（**阻断**） | 程度词梯读出来是 5→1，尺子整体倒挂 | 把这一组五句倒过来写 |
| `anchor_unordered`（**阻断**） | 词梯读得出，但不是单调序列，五句不在同一根轴上 | 一组只沿一根轴写：轻→重、否→肯 |
| `anchor_direction_unreadable`（警告） | 五句里没有可识别程度词（例如「远低于/略低于/刚好…」这种底线写法，说不清底线是地板还是上限） | 换成明确程度词，或人工用镜像测试确认 |
| `anchor_band_flat`（警告） | 相邻两档字面几乎不重合，可能不是一个构念 | 同一句式只改程度词 |

词梯之外，每组还会报 `adjacent_similarity` / `distant_similarity`（相邻句 vs 远端句的字面重合度）。**刻度是否等距、五句是否真被读成 1–5，机械检查证明不了，要靠真人镜像测试。**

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
> 2. **轻量受访者通道**：敷衍（perfunctory）与受限（constrained）型受访者的子代理、以及首次试跑的全部子代理，起子代理时直接指定轻量/快速模型（如 `model: lite`）——这些角色的回答短、推理浅，用重模型是浪费。**模型由用户选，专家给选项**：请用户选子代理模型时给出两条路任其挑——① **推荐清单当场现查现给，必须列出具体模型名**：可用模型清单会随厂商更新而变，提示词不写死——向用户列清单前，先联网抓取官方模型配置页（`https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Model`）取得**当前**的内置模型清单，从中挑 4 个跨厂商的 flash/快速/性价比档模型，**逐个列出具体模型名 + 一句定位**（格式如「模型名：厂商/定位一句话」，名字一律以当时抓到的清单为准，示例里的名字不作数）供用户**多选**（跨厂商是硬要求：不同基座才有异质性）。**这一步是必答题：不许只说「请去 `/model` 面板看看」而一个具体名字都不列**；抓取失败时的退路是列出你已知的内置模型候选并明确标注「以 `/model` 面板实际显示为准」——仍必须给出 4 个具体名字。**清单底部留自由输入位**，用户可填写任何具体模型名（含自定义模型）；② **告诉用户去哪核对**：`/model` 面板是全部可用模型（内置 + 自定义）的权威入口，可同时请用户去那里核对清单或按面板里的名字自行填写。**允许多选**，并先向用户说明多模型的意义：不同基座的模型措辞习惯与价值倾向不同，混用能让跨人设差异更接近真人（同一模型 12 人真跑的跨人设余弦基线 mean 0.791，换基座是结构性拉低它的唯一手段），还能做跨模型稳健性对照（`--cross-model`）；代价是 token 略增、报告必须写「模型异质性」。只求便宜可全选 `lite` 单档，单一模型结论最干净。专家不代选、不编造模型 ID；拿到用户选定的清单后按 archetype × answer_mode **分层平衡**写进 personas.csv 的 `model` 列（不随机——模型效应与人设效应会混杂），`run_survey.py` 全量登记进 `manifest.models`，扇出时照登记值逐人传 `model` 参数；多模型档案的报告必须写「模型异质性」一节（`verify` 会拦），分群差异先对照 `segments.model` 排除模型伪影。**各角色的模型都要落档**：受访者看 `manifest.models`（报告附录 A 人设表必须带「**驱动模型**」列，逐人抄登记值，未登记写「未登记（主模型）」，单模型档案也照抄不省）；对话模式的主持人在生成任务卡时用 `run_survey.py --moderator-model <模型>` 登记进 `manifest.dialogue.moderator_model`，扇出主持人子代理照登记值传参——**跨模型对照的两臂之间主持人模型必须相同**（主持人是测量工具，不是处理变量）。**跨模型稳健性对照**用 `compare_stimuli.py --cross-model --run-a <A> --run-b <B>`（前置：八项契约指纹全同、models_sha256 必须不同、主持人模型一致；输出配对均分差、分群 Spearman、三态 gate），报告措辞照 gate 抄，不得自行改写：`model_robust` 可写「结论对驱动模型稳健」；`direction_only` 只能写「方向/排序一致」并如实列出漂移幅度与阈值（0.85 拟衡线 / 0.2 实验线）；`model_dependent` 不得写任何排序性结论，写「结论依赖驱动模型」；`not_assessable` 写「本次无法评估」；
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
- **为什么回答不会千篇一律**：每轮给一条情境示例，情境由子代理自己写，不从固定池里抽。带 `--plan` 时额外注入三样东西：**这次判断要看的判据**（每人都要谈到）、**这一人的回答方式倾向**（认真算账/凭感觉/跟风/习惯/受限/敷衍/拒答，按人设 id 稳定分配）、**联网核实规则**（`web_check: true` 时每轮末尾写 `【核实过】事实｜来源 域名` 或 `未查到`/`未联网`）。回答方式只是倾向，情境明显不同就按情境走；敷衍者最低字数降为 120。
- **七种倾向，`refusing`（拒答）是第七种**：它会推掉个别话题（收入明细、家里矛盾、被坑的经历），说「这个我不想细说，换个话题」。人少也保得住：`n ≥ 7` 每种至少 1 人，`4 ≤ n < 7` 至少保 `refusing` 与 `perfunctory` 各 1 人。**拒答上限 2 个 topic 只写进主持人任务卡，不写进受访者的提示**——把可数的配额告诉受访者，它每轮都会附一句「本场拒答计数：1/2」，回答就变成了对自己配合度的汇报。**它只在 `--dialogue` 下生效**：问卷与联合访谈一次答完，没有 `refused` 那一行可标，拒答句会被当成普通短答进评分，所以那两种模式把拒答份额并回认真算账（输出里 `refusing_downgraded: true`）。

```text
# 6b 逐个生成子代理（一人一个，绝不合并）
子代理任务：读取 $RUN/04_interviews/tasks/p001.md，严格按其中的规则作答，
           把结果写入 $RUN/04_interviews/results/p001.json，完成后只回一句。
```

**扇出回执（问卷与对话都写）**：每起一个子代理，就往 `04_interviews/dispatch_log.jsonl` 追加一行（`json.dumps` 写、一行一个对象）：

```json
{"pid": "p001", "model_arg": "lite", "session_id": "sess-...", "kind": "respondent", "ts": "2026-12-10 10:00:00"}
```

`model_arg` 必须是**实际传给那个子代理的** `model` 参数，与 `manifest.models` 的登记值一致；`kind` 取 `respondent` / `moderator` / `joint`；联合组 `pid` 写组号（`J001`）；主持人由主代理自己担当时 `model_arg` 记「主代理转发」、`session_id` 记 `null`。脚本起不了子代理，这一行只能你写——`verify` 拿它与 `manifest.models` 逐人对账：**不符（含登记 null 却有回执）阻断，无回执只警告并报出 0/N**。它是申报不是证据（伪造与事后补写同样能过），但缺了，「这 10 个人到底用了哪个模型」在档案里就没有第二个来源。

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

### 6e 对话模式：逐轮访谈（要"像访谈"而不是"像问卷"时用）

问卷模式是"一人一份任务、一次答完"。对话模式把一场访谈拆成逐轮：**主持人每次只问一句，受访者只看见那一句**。它不是问卷的增强版，两者回答形态不同，**不能放进同一个 study 比较**（`study check` 会拦）。**运行形态（2026-12-08 试点实测定稿）**：子代理环境里没有嵌套 Agent 工具，主持人子代理**起不了**受访者——实际走「主代理转发」：主持人每轮只产出一句提问，由主代理把问题转给该受访者的子代理会话、再把受访者原话原样转回主持人；追问续接**同一个**受访者会话（连续性由主代理保证，不每轮新建），隔离不变——受访者仍只看得见当轮那一句。

**2026-12-08 两档实测补充（五条都是踩过的坑，不是预防）：**

1. **transcript 由主代理单一写入**（`json.dumps` 逐行落盘），主持人只产出自然语言——LLM 手写 JSONL 不可靠，受访者原话里一个半角引号就毁整行；
2. **转发时显式区分「回答 / 提问」**，并把主持人上一句提问的**原文**一并回传给主持人——否则主持人会把收到的回答复述成自己的下一问（实测六场同时犯，档案里出现「没问却有答案」的假数据）；
3. **每个 (stimulus, 人设) 一个全新受访者会话，禁止跨档复用**——受访者见过 29.9 再答 19.9，单档刺激就废了。扇出前把 `(stimulus, pid) → 会话标识` 落一张 `04_interviews/agent_sessions.json`，每轮转发前先查表；
4. **并发上限实测 ≈8**，超限**静默返回空字符串**不报错——每轮转发后断言 transcript 行数 +2 且逐行 JSON 合法，失败即重试；
5. 跑 `collect` **之前**的 `responses.json` 只是骨架占位，不是结果——评分输入是 `collect` 的输出（默认覆盖回 `responses.json`）。

另外**提纲主问一律单问句式**：天然双问的拆成两个 qid，或把该题 `probe_depth_max` 提到 ≥1 让追问兜住——双问 + 禁追问会迫使主持人拆轮，主问数超出确认过的预算（实测 8 → 9）。

四个对象，一个都不能少：

| 对象 | 位置 | 谁写 | 谁能看见 |
|---|---|---|---|
| 提纲 | `01_brief/guide.json` | Agent | **只有主持人**；所有场次共用同一份，但**受访者看不见提纲**（看见了就不是访谈，是背台词） |
| 对话记录 | `04_interviews/transcripts/<pid>__w<n>.jsonl` | **主代理**（`json.dumps`）写入，内容由主持人产出 | **仅本人与本人那场的主持人** |
| 探测账本 | `04_interviews/coverage.json` | **脚本从 transcript 推导** | 只读 |
| 答题方式 | 现有 `ANSWER_MODES` 七态（含 `refusing`） | 脚本确定性分配 | 只读 |

```bash
# 1) 写提纲并过机器关（qid 必须来自 questions.json，且每题只挂一个 topic）
python $S/validate.py interview --guide "$RUN/01_brief/guide.json" \
  --questions "$RUN/01_brief/questions.json" --strict

# 2) 建档时声明对话模式，并把提纲哈希写进 run.json
python $S/run_store.py init --run-dir "$RUN" --dialogue --guide "$RUN/01_brief/guide.json" ...

# 3) 生成**主持人**任务卡（一人一场，不是一人一份问卷）
#    --moderator-model 在 --dialogue 下必填：起了主持人子代理写实际模型名，
#    主持人由主代理自己担当时写「主代理转发」；缺了脚本直接拒绝，不落半份 manifest
python $S/run_survey.py --dialogue --guide "$RUN/01_brief/guide.json" \
  --questions "$RUN/01_brief/questions.json" --plan "$RUN/01_brief/plan.json" \
  --moderator-model "主代理转发" \
  --min-answer-chars 300 --tasks-dir "$RUN/04_interviews" \
  --out "$RUN/04_interviews/responses.json"

# 4) 访谈跑完后：从 transcript 派生 response/qa，并生成探测账本
python $S/collect_interviews.py --responses "$RUN/04_interviews/responses.json" \
  --transcripts "$RUN/04_interviews/transcripts" \
  --guide "$RUN/01_brief/guide.json" --plan "$RUN/01_brief/plan.json" \
  --audit-out "$RUN/04_interviews/audit.json" --strict
```

**主持人的铁律**（`tasks/<pid>.md` 里逐条写着，机器会拦）：

- 一轮只问一句：一句话两个问号就是问了两件事，拆开；
- **追问发给同一个人设的同一个会话**（续接，别每轮新建）：新会话的受访者不记得刚说过什么，
  那层追问只是另一个人重新编一个答案。脚本查不出区别，但数据真假全靠它；
- 不许诱导（`你是不是也觉得…`）、不许赞美（`说得对/很好`）、不许复述受访者 ≥12 字原文再问（回声道会抬高认同）；
- 不许问提纲里标的禁区词；单题追问层数 ≤ `probe_depth_max`；
- 他明确拒答（"这个我不想细说"）时，`respondent` 那行加 `"refused": true`，**不要换个说法再问一遍**；
- 受访者的话**一字不改**写进 transcript，不润色、不缩写。

**一个 run 只放一波。** `--wave` 只改 transcript 的名字与行内波次，`responses.json` / `coverage.json` / `qa_matrix.csv` 都是**一个 run 一份**：在同一个 run 里跑第二波会把第一波的骨架与账本覆盖掉，而第一波的 transcript 还在——看起来齐备，实际没进本轮评分。前后测按 `references/RESEARCH_PLAYBOOKS.md` 5.2 开两个 run 目录，用 `analyze --against` 比位移。

**`ask_id` 只有一个命名规则**：主问 = `qid` 本身；第 k 层追问 = `<qid>-p<k>`。于是 `topic_id` 永远能由 `qid` 反查提纲——"覆盖"和"跑题"都不需要语义判断。

**transcript 不要写 `prev`。** 哈希链由 `collect_interviews.py` 封存：它读一遍对话、按实际行内容补齐 `prev` 并原地重写。LLM 算不出 sha256，手写的链必然对不上，一断整份档案就废了。**代价要记住**：封存之前的历史无法回溯发现（那时还没有链）；封存之后**改、插、删**任何一行，`validate.py interview` 与 `verify` 都会报 `chain_broken`。

封存可以反复跑，四态里三态是正常状态：`sealed`（首次补齐；**已封一截又接着往下写**也走这态，只给尾部补链，已封存的字节一个不动，`appended` 报接了几行）→ `already_sealed`（此后每次重跑，文件与哈希都不动）→ `broken`（改过、插过、删过，不猜）。所以**先 lint 再封存是正常顺序**：未封存的档案在 `validate.py interview` 里只记一条 `transcript_unsealed` 警告；封了一半又续写的记 `transcript_unsealed_tail`——链还不存在，查不出篡改是事实，不是错误。

**中途跑过一次 `collect` 不会毁档案**，你可以接着把这场访谈谈完；但**只能往后追加**：在已封存段里插一行、改一行、删一行，`prev` 立刻对不上，整份判 `broken`，补不回来。

**`turn` 数行，`exchanges` 数轮。** 一轮问答 = 你问一句 + 他答一句 = transcript 里 **2 行**。预算 `--max-turns` 按**轮**算（6 主问 + 6 次追问 = 12 轮 = 24 行），`coverage.json` 的 `totals` 两个数都报。只看其中一个会把合规访谈读成超支一倍。

`coverage.json` 的 `status` 是封闭四态，判据全是数出来的：

| status | 判据 |
|---|---|
| `covered` | 有回答，净字数达到该人设的门槛，且（净字数 < 2× 门槛时）至少一层追问 |
| `thin` | 净字数低于门槛；或长回答（≥2× 门槛）却零追问 |
| `refused` | 该题只出现过 `refused: true` 的回答 |
| `unasked` | 提纲里有这个 topic，但一行回答都没有 |

拒答记在 `coverage`，**不进 `qa_matrix` 的"未答"**——拒答不是缺失，混为一谈会把 8% 的拒不回答算成数据缺口。

**多个受访者怎么折成一个 topic 状态**：先在人设内把该 topic 的几道题折成一个判定（题级好坏不互相抵消），再跨人设取**多数**、平票取更差的那个。所以 `by_topic` 里除 `status` 外还有三个纯计数字段，别只看 `status`：

- `persona_status`：`{"covered": 11, "thin": 1}` —— 几比几；
- `thin_personas`：`["p002"]` —— 是谁薄了；
- `totals.topics_with_gap`：有几个 topic 有人没达标 —— 多数派不会把个体缺口吃掉。

**`thin` 是字数代理，不是质量判断。** 12 人真跑里有一个反例：p002 每题 72–114 字（门槛 120），差 6 个字被判薄，但它答的是「大概五点多到七点多吧，那阵最难受」「本来想的就是六百到九百一平」——时间窗、价格带全是具体的。`thin` 的正确读法是"这题短到没法单独支撑结论"，不是"这个人敷衍"。据此调门槛是指标迁就数据，不要做。

**引语必须能溯源**：报告里写 `>「原话」——p003`，去标点后必须是 `p003` **某一条回答的连续子串**，长度不小于 `min(20, 0.6×该轮净字数)`。跨轮拼接、跨人设拼接、润色过的句子都会让 `verify` 直接阻断（长度不足只记 `quote_short` 警告，因为"答得短"不是造假）。它防不住"只挑最极端的那一句"——选摘偏差只能靠抽检。

**成本**：逐轮把"1 人 1 次调用"变成"1 人 8–24 次"。12 人 × 平均 12 turn ≈ 150 次子代理续跑，token 约为问卷模式的 **6–8 倍**；`manifest.json` 里的 token 估算已按 `--max-turns` 算。先 12 人试跑，再放量。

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
#    区间默认开启（按人设整簇重抽 2000 次）；只要点估计时加 --no-bootstrap
#    多波次对比时加 --against T1/05_scores/summary.json：输出分数位移表（longitudinal）
python $S/run_store.py analyze --run-dir "$RUN" --dims archetype,age,income,role,budget
```

输出 `05_scores/summary.json`（`overall` / `coverage_split` / `distribution` / `stability` / `uncertainty` / `contract` / `research` / `segments` / `joint_groups` / `longitudinal`（`--against` 时） / `warnings`）与 `06_analysis/segments.json`。

`coverage_split` 是**只读呈现**：从 `scores.json[*].meta.refused_qids` 数出「完整回答 / 含拒答」各几份、逐人拒了哪几题。含拒答的 `response` 仍与完整回答同权计入 `overall.mean_score`（PMF 聚合口径），所以总体读数会偏向愿意谈敏感题的人——报告要如实写出这个差异，**不要按人设分组重算两个均分来「修正」**（逐行算术平均与 PMF 口径不可比）。问卷模式与旧归档没有该键时 `available=false`，写「本归档未记录逐题覆盖度」，不要写成「0 个拒答」。

**读区间先看四个数**（都在 `summary.uncertainty`）：`n_eff`（有效样本量，**这才是样本量**）、`deff`（设计效应）、`rho` + `rho_source`（同一人设多轮之间的相关；每人轮次 <3 时只能按 0.7 假设并标 `assumed`，需核实）、`mdd`（可检测差异）。**调用次数不是样本量**：1000 次调用、30 个人设、轮次间 ρ=0.7 时 `n_eff` 只有 137，"跑了一万次"在统计上没有意义。区间按**人设**整簇重抽，它覆盖人设间变异，**不含**真人抽样误差与锚定误差（`uncertainty.coverage` 里写明了哪几项没覆盖）。

**区间还看第五个数**：`ci95` 的 `ci_method`。整簇重抽不是万能的——**少簇时它修不好区间**。`k` 个簇的重抽均值只落在有限个支撑点上（`k=1` 只有 1 个，`k=2` 只有 3 个），分位区间的真实覆盖率远低于名义 95%：

| `ci_method` | 条件 | 含义与怎么写 |
|---|---|---|
| `no_ci` | `k = 1`（单个人设，或单个联合组） | **没有区间**（`ci95: null`）。不是"很准"，是"根本没估"——不能宣称任何差异 |
| `no_ci` | 簇间方差为 0（`ci_reason=zero_variance`） | 所有人设得分完全一致：宽度 0 的区间会被读成"零误差"，`mdd` 也会变成 0 从而让任何极差都"可检出"。**两个都不给**，先查评分退化或人设同质化 |
| `bootstrap_t_widened` | `2 ≤ k < 10` | 分位区间已按 `t(k-1)/z` 放大半宽（`ci_widen_factor`），原始值留在 `ci95_boot_only`；`mdd` 也改用 t 关键值。少簇的区间只能说明"不知道" |
| `bootstrap_percentile` | `k ≥ 10` | 纯分位区间，`mdd_z = 1.96` |

`2 ≤ k < 10` 的组**不要写"谁高谁低"**；`k = 1` 的组连区间都没有，只能写"这个人的一票"。`k=2` 时半宽要放大 6.5 倍，通常贴满整根 1–5 量表（`ci_clamped=true`）——这就是实话。

**分群门槛按独立人设算，不按回答条数**：某组少于 30 个独立人设时 `small_sample=true`，只能作方向提示。别拿"这个组有 60 条回答"当够用——那 60 条可能只来自 30 个人重复两轮。

联合组（`J*`）的分数在 `joint_groups` 单列，不并入人设分群。一个联合组就是一个构造、只贡献一个簇，所以它的 `ci95` 是 `null`（`ci_method=no_ci`）——**不是**退化成单点。给一个点等于说"没有误差"，那是假的。"差异明显"的措辞按 `references/RESEARCH_PLAYBOOKS.md` 第 5.1 节的固定阈值执行；多波次（前后测）规范见同文件 5.2 节。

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
   └ 含"披露"一节：六要素 + 具名复核人，与 01_brief/disclosure.json 一致
   └ 写明"人设来源等级：A/B/C"，并按等级限制可外推的范围
   └ 含"附录：问答对照"三张表：人设表 / 提问表 / 逐人问答表，逐题展开
   └ 三张表照 02_personas/personas.csv、01_brief/questions.json、
     04_interviews/qa_matrix.csv 抄，不手打；行数 >300 时每题留前 200 字并指到 CSV
   └ 总体档位抄 summary.json 的 overall.verdict，不按平均分重算
```

**8d' 对抗性自检（交互/标准模式固定做，快速模式可跳过）**：报告初稿完成后，起一个**反方子代理**攻击它——挑过强的结论、没有原文依据的表述、样本不足却下了判断的分组、把合成引语写得像真人证言的地方。攻击结果逐条核对：站得住的补进证据，站不住的降级措辞或删掉，剩下的写进报告"何时不要相信这些结果"章节。这也是 WorkBuddy 原生能力：一个子代理 + 报告初稿，不加脚本。

### 8e 多方案对比：study 层（对比模式必做）

**两个以上方案要排名时，先建 study。** 它不是多一层包装，而是唯一能承载"这些方案属于同一次研究"的地方——没有它，10 个价位就是 10 个互不相识的 run，排名只能靠人脑拼。

```bash
python $S/run_store.py study init --study-dir output/studies/20261207-window-price
```

建完往 `study.json` 写方案清单（**一档一个 run，绝不把多档塞进一轮**）：

```json
{"study_id": "20261207-window-price",
 "shared": {},
 "stimuli": [
   {"id": "p900",  "label": "900 元/㎡",  "brief": "01_brief/brief.md", "run_dir": "runs/p900"},
   {"id": "p1200", "label": "1200 元/㎡", "brief": "01_brief/brief.md", "run_dir": "runs/p1200"}
 ],
 "baseline": {"design": "none", "ref": ""}}
```

每个 `run_dir` 就是一次完整的单方案调研（第 1–8 步照走，人设、问题、量表、嵌入模型完全相同）。然后：

```bash
python $S/run_store.py study check --study-dir output/studies/<id> --strict   # 前提一致吗
python $S/compare_stimuli.py --study-dir output/studies/<id>                  # 跨方案统计
```

`study check` 比的是**人设库与问题清单的 sha256**，不是行数——改一个人的年龄，行数不变，但已经不是同一批人了，直接拦住。缺一个 run 目录、量表不同、嵌入模型不同、锚定集不同，全部阻断。

锚定集靠 `init` 落的印：建 run 时写 `python $S/run_store.py init --run-dir runs/p900 --anchor-set-id pricing-v2 ...`，值会进 `00_meta/run.json`，`study check` 从那里读并回填到 `study.json` 的 `shared.anchor_set_id`。**空值不阻断**（旧档案没有这一项，照样能查），只有两个都写明了、但写的不一样才拦——那说明两档用的是两把尺子。

id 是人写的，可能写错；`score_ssr.py` 还会把锚定内容的 **sha256** 写进 `scores.json` 的 `anchor_sha256`，`study check` 同时比这个。改了锚定句里的一个字，哈希就变，同一个 id 也拦得住——所以**不要手改锚定文件**，要改就新开一个 id。哈希算的是**内容**（解析后 `sort_keys` 序列化），不是文件字节：只调缩进不算换尺子。

**一档有哈希、一档没有（旧版评分）也会阻断。** 缺哈希的那一档无法证明用的是同一把尺子，混进来就等于把两把尺子当成一把——重评那一档再合并，不要"先算出来再说"。

`compare.json` 给出每个方案的 `mean / ci95 / n_eff / mdd / p_rank1`，以及一个三态 `gate`：

| `gate.status` | 含义 | 报告怎么写 |
|---|---|---|
| `rankable` | `P(rank1) ≥ 0.90`，且第一名与第二名区间不重叠 | 可以排名 |
| `head_only` | `0.70 ≤ P(rank1) < 0.90`，或前两名区间重叠 | 只报第一名与末位，其余"同档" |
| `no_ranking` | `P(rank1) < 0.70`，或极差 ≤ `mdd` | **禁止排名**，只能写"同档 / 本次无法区分" |

**极差小于 `mdd` 时不许排序**，这是 10 档定价事故的直接护栏：均分差 0.218 分、组内 SD 0.8、`n_eff` 约 30 时，`mdd` 约 0.6，10 档全落在同一置信带里，排名纯是噪声。`no_ranking` 不是失败，是正确结论；要排名就加人设或改相对价格指数，别改阈值。

### 8f 真人校准（有真人数据时才做；没有就明写"未校准"）

```bash
python $S/calibrate.py --synthetic output/studies/<id>/08_compare/compare.json \
  --real output/studies/<id>/00_baseline/real.json \
  --out output/studies/<id>/09_calibration/calibration.json
```

`real.json` 的结构是 `{"concepts":[{"id":"p900","mean":3.9}],"provenance":{…}}`（有第二波重测再加 `"retest":[…]"`）。四指标并列，缺一不完整：**达成率**（ρ ÷ 天花板）、**Spearman ρ**、**KS**（概念级均分分布）、**MAPE + 偏差方向**。

**`provenance` 不是可选项，是天花板能不能用的开关。** 五项齐全（`source` / `method` / `n_human` / `collected_at` / `reviewed_by`）且 `n_human ≥ 20`，`measured` 才算数；缺一项，天花板自动降回 `assumed_0.85` 并记进 `completeness.missing`。`templates/calibration_baseline.example.json` 带 `synthetic_example: true`，传进去会被直接拒绝——示例永远变不成天花板。

- **天花板**只有两个合法来源：`measured`（真人两波数据做 2000 次对半拆分 + Spearman-Brown，需 ≥10 个概念）或 `assumed_0.85`（并标"需核实"）。**没有第三种，也不许把假设写成实测。**
- 概念数 ≥ 20 自动做 70/30 留出；**有留出就用留出集判 `gate.basis = attainment_holdout`**，样本内 ρ 只是上界。不足就写"未做留出，样本内估计"。
- 四态结论：`通过（≥0.70）/ 有条件通过（≥0.55）/ 降级（≥0.40）/ 不通过`；概念不足或 ρ 不可计算时是 `未校准`——**"没测出来"不等于"不通过"，但两者都不能出分值结论**。
- **达成率 >1 判 `降级`，不判通过。** 分子高过分母，说明天花板估低了或过拟合了，这不是好消息。
- 校准结果写回锚定集版本（`anchors/*.json` 的 `calibrated_at` + 折减系数）与人设库的 `calibration_history`，下一轮起点才不同。**回流是这一层的终点，不是附录。**

### 8g 价格题的读法

只给**档位排序**，不给点估计、不给弹性、不把 PSM 的 OPP 写成建议零售价。绝对价点由真人给，合成样本给的是"哪一档开始整群劝退"。

**分工**：脚本产出统计事实，我写定性分析与报告。`qualitative.md` 必须引用人设编号、区分多数/少数/个例、写出反例与不敢下的结论。报告章节按决策裁剪，不套固定模板：

- 概念筛选：各方案吸引点/劝退点、谁买账谁抗拒、原话、真人验证。
- 定价：整群劝退的档位、价格以外的反对意见、增项争议、真人价格阶梯。
- 政策/内部方案：各方分歧、误读点、可接受的配套、使用边界。

### 8h 披露与人设来源（新建档案必做，`verify` 会拦）

`run_store.py init` 会给新档案写 `disclosure_required: true`。这意味着 `verify --strict` 会查两件事，缺了就不给归档：

**① `01_brief/disclosure.json` 六要素 + 具名复核人**（模板 `templates/disclosure.json`）：

| 项 | 写什么 | 和谁对账 |
|---|---|---|
| `synthetic` | 必须是 `true` | 本流水线只产合成回答，写 false 即造假 |
| `model` | 驱动访谈的模型名 + 版本 / 日期 | 无 |
| `persona_source` | `grade` + `n_personas` + `basis` | `n_personas` 与 `personas.csv` 行数一致；`grade` 与 `personas_meta.json` 一致 |
| `questions_ref` | 问题清单路径 | — |
| `scale` | `name` + `anchor_set_id` | `scores.json` 的 `scale`、锚定集 id（`run.json` 没写就比 `scores.json` 的实跑值） |
| `calibration` | `measured` / `assumed` / `none` | 写 `measured` 就必须有 `09_calibration/calibration.json` 且天花板是实测 |
| `reviewer` | **真实姓名** + 角色 + 日期 | 空、`待定`、`TBD`、`无` 全部阻断 |

**② `02_personas/personas_meta.json` 人设来源等级**（模板 `templates/personas_meta.json`）：

| 等级 | 含义 | 报告能写多远 |
|---|---|---|
| `A` | 真实个体记录（客户/会员真实名单、公开数据集真实记录） | 「这 N 人怎么看」+ 可追溯来源 |
| `B` | 分布对齐真实统计，个体是合成的 | 「按 XX 分布构造的人设样本」 |
| `C` | 纯合成，无外部分布依据 | **只能写「这 N 个人设怎么看」** |
| 未声明 / 非法值 | 一律按 C 对待 | 同上 + `verify` 阻断（新档案） |

C 级或未声明时，报告里出现「具有代表性」「代表整体」「普遍如此」「典型样本」这类主张，`verify` 直接判不完整——「不具有代表性」因为带否定词不会命中。**等级不是质量分，是这句话能推多远。**

旧档案（`run.json` 没有 `disclosure_required`）不会被追溯性判死；想按新标准补，就在 `run.json` 里加上这个键再跑 `verify`。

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
  01_brief/disclosure.json         披露清单：六要素 + 具名复核人（新档案必填）
  01_brief/guide.json              访谈提纲：topic / 主问 / 追问方向 / 禁区 / 层数上限（对话模式下必有）
  01_brief/quota.json              设计配额（我写，可选）
  01_brief/joint_groups.json       联合访谈分组（可选，需要组内协商时我写）
  02_personas/personas.csv         人设库（字段可扩展，复用即复现）
  02_personas/personas_meta.json   人设来源等级 A/B/C（新档案必填，缺省按 C）
  03_research/research_pack.json   逐人 brief + 片段（可选，我检索并写）
  04_interviews/tasks/*.md         一人一份子代理任务（J* 为联合访谈任务；对话模式下是**主持人**任务卡）
  04_interviews/results/*.json     子代理原始输出（对话模式不产生）
  04_interviews/transcripts/*.jsonl  对话模式的逐轮记录 <pid>__w<n>.jsonl（模式下必有，逐行带哈希链）
  04_interviews/coverage.json      探测账本：逐 topic 四态 + 拒答 + 逐文件链（对话模式下 collect 生成，必有）
  04_interviews/prompts.jsonl      每轮完整提示词（可选）
  04_interviews/responses.json     合并后的回答（response 供评分，qa 为逐题，归档必填）
  04_interviews/qa_matrix.csv      逐题问答矩阵（collect 生成，一题一行，Excel 可开）
  04_interviews/dispatch_log.jsonl 扇出回执：每起一个子代理一行 pid/model_arg/session_id/kind/ts（主代理写，verify 与 manifest.models 逐人对账）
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

**多方案 study 是 run 的外层，run 结构一个字节不改**（旧档案照样能 `verify`）：

```text
output/studies/<study_id>/
  study.json                    共享前提 + 方案清单（我写 stimuli，study check 回填 sha256）
  00_baseline/real.json         真人基准（可选，没有就写 assumed）
  runs/<stimulus_id>/           同上面的 run 结构，一个方案一个
  08_compare/study_check.json   前提一致性校验（study check 生成）
  08_compare/compare.json       跨方案统计 + 排名三态判定（compare_stimuli 生成）
  09_calibration/calibration.json  四指标 + 天花板来源 + 留出（calibrate 生成）
  09_calibration/cases/         校准与失败案例登记（我写）
```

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
| `templates/personas_meta.json` | 人设来源等级 A/B/C 的声明模板 |
| `templates/disclosure.json` | 披露六要素 + 具名复核人模板 |
| `templates/calibration_baseline.example.json` | 真人基准格式示例（带 `synthetic_example`，**不能当基准用**） |
| `templates/anchors/pricing-v2.json` | 价格量表锚定：刻意不含价格/品牌词、五组同向单调，定价题一律用它 |
| `scripts/validate.py` | 机械关卡：`plan` / `questions` / `quota` / `compare` / `triage` / `anchors` |
| `scripts/run_survey.py` | 一人一份任务文件 + manifest + token 估算 |
| `scripts/collect_interviews.py` | 汇总问答、回填 responses 与逐题 qa、生成 qa_matrix.csv、体检缺失/复制/多轮雷同 |
| `scripts/score_ssr.py` | 真正的 SSR 评分（8 个内置量表 + 自定义锚定） |
| `scripts/run_store.py` | 档案：`init` 建目录、`analyze` 统计事实（默认整簇自举 / `--against` 波次位移）、`verify` 体检+索引+打包、`study init/check` 管多方案前提 |
| `scripts/compare_stimuli.py` | 跨方案配对重抽、`P(rank1)`、`mdd`、排名三态闸门 |
| `scripts/calibrate.py` | 合成 vs 真人的四指标校准与四态结论 |
| `examples/` | 概念测试与定价研究案例（示例，不是唯一用法） |
