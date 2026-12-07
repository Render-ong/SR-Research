# 架构改造计划 · 补一层，不是加几条

> 状态：**P0 / P1 / P2 已实施**（2026-12-07 首轮，同日补齐 P2 的四项缺口）。实施记录见第十一节；
> 剩下唯一没做的是「真人基准数据」，那不是代码能解决的，落在第十节与 `AGENTS.md` 偏差表里。
> 依据：`AGENTS.md` 的两条根规则、与拟衡（`niheng-synthetic-respondent-research`）的逐维对照、以及 66 那一轮与 10 档定价的实际教训。

---

## 一、诊断：缺的是「层」，不是「条」

现在的架构只有三层，且**研究级对象缺失**：

```text
决策层  agents/ai-consumer-sim-researcher.md      一个 Agent
方法层  skills/ssr-market-research/                一份 SKILL + 9 篇 references
执行层  5 个脚本                                    run = 一个刺激物
```

`run_survey.py` 一次只接一个 `--brief`。所以「同一次研究里的 10 个价格档」在磁盘上**不存在**——它是 10 个互不相识的 run，加上 Agent 脑子里的一句「这些是一起的」。

这解释了 10 档排序事故的真正成因：**不是少了一条「不许排序」的规矩，而是没有任何一处载体承载「这 10 个方案属于同一次研究、必须一起算」这件事。** 规矩靠自觉，会被绕过；结构不会被绕过——少一个目录，校验就直接失败。

拟衡的隐含架构比我们多一层：

```text
study = N 个刺激物 + 1 个真人基准 + 4 个门禁
```

它不是把规矩写得更狠，是**把判断写成了数据对象**（分诊表、校准报告、风险筛查单都是可校验的产物）。这才是它能拿 10 分而我们在 3–4 分的原因。

---

## 二、八条偏差 → 三个架构缺口

偏差登记表里的 8 条，本质只有 3 个缺口。按缺口改，8 条会一起消失；按条改，会变成 8 个补丁。

| 缺口 | 归入的偏差 | 本质 |
|---|---|---|
| **G-1 缺 study 层** | 跨方案统计；`P(rank1)`；可检测差异；价格一档一会话 | 没有「同一次研究的多个方案」这个对象 |
| **G-2 缺不确定性层** | 整簇重抽；`n_eff`/`deff`；多来源区间 | 统计单位停在「回答」，没退到「人设」与「模型」 |
| **G-3 缺校准层** | 达成率/天花板/ρ/KS/留出；回流 | 真人与合成之间没有闭环数据对象 |

剩下的分诊、锚定体检、披露六要素、具名复核人属于**规矩层**（G-4），可以后补，不动架构。

---

## 三、目标架构

```text
output/studies/<study_id>/
  study.json                   契约：同一次研究的全部共享前提 + 刺激物清单
  00_baseline/                 真人基准（可选，没有就写 assumed）
  runs/<stimulus_id>/          现有 run 结构，一个字节不改
  08_compare/compare.json      跨方案统计（新）
  09_calibration/
      calibration.json         四指标 + 天花板来源 + 留出标记（新）
      cases/                   失败与校准案例登记
```

`study.json` 是唯一新增的契约：

```json
{
  "study_id": "20261207-window-price-ladder",
  "shared": {
    "personas_sha256": "…",
    "questions_sha256": "…",
    "scale": "pricing",
    "anchor_set_id": "pricing-v2",
    "embedding_model": "BAAI/bge-small-zh-v1.5",
    "scoring_engine": "ssr_embedding_mode"
  },
  "stimuli": [
    {"id": "p900",  "label": "900 元/㎡", "brief": "01_brief/p900.md",  "run_dir": "runs/p900"},
    {"id": "p1200", "label": "1200 元/㎡", "brief": "01_brief/p1200.md", "run_dir": "runs/p1200"}
  ],
  "baseline": {"design": "anchor", "ref": "00_baseline/real.json"},
  "gates": {"triage": "08_compare/triage.json", "calibration": "09_calibration/calibration.json"}
}
```

三个新构件（**只加两个脚本**，第三个做子命令）：

| 构件 | 形态 | 只做 |
|---|---|---|
| `run_store.py study init/check` | 现有脚本加子命令 | 建 study 目录、校验「所有人设/问题/评分设置真的一致」 |
| `compare_stimuli.py` | 新脚本 | 整簇重抽、`P(rank1)`、`mdd`、排名三态判定 |
| `calibrate.py` | 新脚本 | 达成率/天花板/ρ/KS/MAPE/偏差方向/留出 |

**为什么 study 不单独做一个脚本**：`run_store.py init` 已经会建目录、写 meta，建 study 目录是同一件事的放大版。按 `AGENTS.md` 推论 C，做不到才加第六个脚本——这里做得到。

---

## 四、三个缺口各自怎么补

### G-1 study 层：把「一起算」变成结构

- `study check` 校验：所有 run 的 `personas.csv` 的 sha256 必须相同、`questions.json` 相同、scale/锚定集/嵌入模型/评分内核相同。**任一不同即阻断**，而不是像现在只比三个字段还允许继续跑（`validate.py:643` 的现状）。
- 一档一会话变成结构约束：`stimuli` 里有几个 id，就必须有几个 run 目录，少一个 `study check` 直接失败。**价格阶梯再也不可能在一轮里喂给模型。**
- 跨方案统计只在 study 层算，单 run 的 `analyze` 不掺和。

### G-2 不确定性层：统计单位退到人设

- `analyze` 的 `--cluster-bootstrap` **改为默认开启**，重抽样单位是 `meta.persona.id` 整簇。
- ρ 不拍脑袋：用单人多次回答做一元随机效应估计 `ρ = (MSB − MSW) / (MSB + (m−1)·MSW)`；`m < 3` 时退化为假设值并标注 `rho_source: assumed`。**拟衡用经验值 0.5–0.8，我们有每人多轮回答，能真估——这一点可以比它更准。**
- 输出 `uncertainty.coverage = {persona: measured, model: not_covered, anchor: not_covered}`。不覆盖就明说没覆盖，不再拿一个最乐观的区间当全部。
- 分群门槛从「回答条数 ≥ 10」改为「独立人设 ≥ 30」（拟衡的单元格规则）。

### G-3 校准层：让真人与合成之间有对象

- `calibration.json` 四指标并列，缺一不完整：达成率（排序能力）、Spearman ρ（稳健性）、KS（分布形状）、MAPE + 偏差方向（绝对水平）。
- `ceiling.source` 只有两个合法值：`measured`（自己算的对半拆分天花板）或 `assumed_0.85`（并标「需核实」）。**没有第三种。**
- 留出：概念数 ≥ 20 必须 70/30；< 20 写「未做留出，样本内估计」。
- **回流是这一层的终点，不是报告的附录**：校准结果写回锚定集版本（`anchors/pricing-v2.json` 的 `calibrated_at` + 折减系数）和人设库（`personas_lib.jsonl` 的 `calibration_history`）。下一轮调研起点不同，这才叫回路。

### G-4 规矩层（后补，不动架构）

题级分诊落成 `questions[].simulatability` 字段；锚定四点体检（违规词/单调/组数/中文间距）；披露六要素与具名复核人进 `verify`。

---

## 五、和拟衡的差距，逐维对齐

| 维度 | 现在 | 拟衡 | 差距的架构原因 | 补哪一层 | 改造后预期 |
|---|---|---|---|---|---|
| 边界意识 | 7 | 10 | 有拒绝清单，没有「判定产物」 | G-4 | 9 |
| 端到端执行 | 9 | 3 | 我们强，**不要学它** | — | 9 |
| 可复现与档案 | 9 | 6 | 我们强，**不要学它** | — | 9 |
| 真人校准 | 3 | 10 | 无 calibration 对象 | G-3 | 8（有基准后 9） |
| 价格题适配 | 4 | 10 | 无 stimulus 结构；锚定含价格词 | G-1 + G-4 | 8 |
| 工程实现 | 8 | 7 | 已比它重（188KB vs 50KB） | 克制：只加 2 个脚本 | 8 |
| 知识密度 | 7 | 10 | 缺失败登记与校准案例 | G-3 的副产品 | 9 |
| 交付完整度 | 9 | 8 | 我们强 | — | 9 |

合计约 **56 → 71–73**，且端到端能力不掉。**知识密度靠案例长出来，不靠再写 7 篇 references。**

---

## 六、分期与验收

### P0 · 止血（改 2 个文件，不加脚本）

| 改动 | 文件 | 验收 |
|---|---|---|
| 整簇重抽默认开启 + `n_eff`/`deff`/`ρ` | `run_store.py` | 现有某 run 重跑 `analyze`：`ci95` 明显变宽，`n_eff < n_responses` |
| 「同一批人设」校验 | `validate.py` compare | 改一个人设的年龄再 compare → 直接失败 |

**为什么先做这个**：它让「区间偏窄」这个错误立刻停止产生新结论，不依赖任何新目录。

### P1 · study 层 + 两个新脚本

study 目录与 `study check`、`compare_stimuli.py`、`calibrate.py`，以及 `run_survey.py` 按 stimulus 循环（CLI 不变，仍一次一个 `--brief`）。

**验收**：拿 10 档价格那批重算，`compare.json` 必须输出「本次无法区分」并给出 `mdd`，而不是排名。

### P2 · 规矩层

分诊字段、锚定体检、披露与复核人。

**验收**：一份故意写「样本量 1200」的报告被 `verify` 拦下。

---

## 七、明确不做的事

| 不做 | 理由 |
|---|---|
| 12 张交付表 | 我们是执行器，不是顾问。门禁落成 4 个 JSON，不落成 12 份文档 |
| 双模型交叉 | 成本 ×2，当前不必要。记为「可选增强」，仅品牌/包装类项目启用 |
| 搬 16 篇 references | 知识密度不靠文档堆。靠 `cases/` 里真实的失败与校准案例 |
| 改 run 目录结构 | 旧档案必须还能被 `verify` 读。study 是外层，run 不动 |
| 「90% 准确率」口径纠偏 | 我们从不引用那个数，不需要一段专门的纠偏章节 |

---

## 八、风险（会让人不舒服的那几条）

1. **区间会变宽，历史结论会降级。** 整簇重抽后通常宽 1.5–2.5 倍；人设不足 10 个时还要再按 t 放大（`k=2` 会宽到贴满量表），`k=1` 干脆没有区间。以前写「差异明显」的组合，可能只剩「同档」。这是修正，不是退步——但必须在报告里写明「本次口径已修正」，不能让旧结论与新结论混着看。
2. **66 那一轮会被重新判为「不可排序」。** 这是它应有的判定。把它登记成 `cases/case-001`，记录当时的合成分数、实际结果、偏差方向。**它只能算出方向性偏差，算不出达成率**——达成率需要 ≥2 个方案的排序对照。
3. **`m=2` 时 ρ 估不稳。** 需要 `m ≥ 3`，否则退化到假设值并标 `assumed`。不要假装估出来了。
4. **study 层会让「加个方案顺便改个人设」变麻烦**：改了人设，`study check` 直接拒绝。这是特性不是缺陷，但要在 `SKILL.md` 写清楚。

---

## 九、口径（2026-12-07 已拍板）

以下数值直接写进脚本，不再作为讨论项。改动需同时改本节与 `AGENTS.md` 的口径规则。

| 口径 | 定值 | 影响 |
|---|---|---|
| 达成率门槛 | **0.70** 以下不许出分值结论 | 决定多少项目会被降级为「仅方向」 |
| ρ 默认 | 有 `m ≥ 3` 就按数据估，否则 **0.7** | 决定区间宽度 |
| 可检测差异 `mdd` | `crit·√2·SD/√n_eff`，`crit` 见下一行 | 决定「能否排序」 |
| 区间关键值 `crit` | `k ≥ 10` 用 **1.96**；`2 ≤ k < 10` 用 **t(k-1)** | 少簇时 `mdd` 与 `ci95` 一起放大，避免「区间用 t、mdd 用 z」自相矛盾 |
| 单元格最小独立人设 | **30** | 决定分群结论能不能写 |
| 纯分位区间最小簇数 | **10**（与 `P(rank1)` 的 10 人门槛对齐） | `k=1` 不给区间；`2–9` 放大 |
| 排名三档 | **0.90 / 0.70** | 决定「第一名会不会换人」怎么写 |

---

## 十、还需要你提供的东西（代码解决不了）

`ceiling.source` 想写 `measured`，就必须有真人数据。三个选项按成本排：

1. **历史复用**：门窗业务已有的到店/成交客户问卷或回访记录；
2. **锚定法**（推荐）：3–5 个锚概念，30–50 个真人，只问排序不问分值；
3. **并行设计**：同概念、同问题、真人与合成同步跑。

在拿到基准之前，P1 的脚本只能跑在 `assumed` 模式下，报告必须写「未校准」。这一点不打折。

---

## 附：一句话

P0 是修错，P1 是补层，P2 是补规矩。**先修错，再补层——因为补层的前提是区间别再骗人。**

---

## 十一、实施记录（2026-12-07）

### 已做

| 构件 | 落点 | 关键决定 |
|---|---|---|
| 整簇自举 + `n_eff`/`deff`/`ρ`/`mdd` | `run_store.py` `cluster_bootstrap_ci` / `estimate_rho` | 默认开启（`--no-bootstrap` 可关）；ρ 在「≥5 簇且每人 ≥3 轮」时按一元随机效应估计，否则 `assumed 0.7`；`summary.bootstrap` 保留为 `uncertainty` 的旧键别名 |
| 分群门槛 | `run_store.py` `MIN_SEGMENT_PERSONAS=30` | 按独立人设算；`segments[*].n_personas` 新增，`ci95` 保留旧键 |
| 「同一批人设」校验 | `validate.py compare --personas/--questions` | 比 sha256 不比行数；`summary.contract` 记下四项指纹 |
| study 层 | `run_store.py study init/check` | 一个 stimulus 必须有一个 run 目录；`shared` 首次校验通过后回填，之后被改即阻断 |
| 跨方案统计 | `compare_stimuli.py` | **配对**整簇重抽（同一批人同时评价所有方案）；三态闸门 `rankable/head_only/no_ranking`；极差 ≤ `mdd` 直接 `no_ranking` |
| 校准层 | `calibrate.py` | 四指标 + `ceiling.source` 二值 + 70/30 留出 + 五态（含 `未校准`） |
| 题级分诊 | `validate.py triage` | 四态 + 6 个否决码，命中即阻断；**做成独立关卡而不是给 `questions` 加必填字段**（见下） |
| 锚定体检 | `validate.py anchors` + `templates/anchors/pricing-v2.json` | 违规词 + 数字即错；单调性用程度词梯 + 二元组相似度做（见下节「同日补齐」）。lint 一上来就把 v2 的第 5 组判成 `anchor_unordered`，那组确实方向含糊，已重写为 `choice_stance` |

### 与计划的偏离（都是为了避免破坏已归档 run）

1. **分诊做成独立关卡，不是 `questions[].simulatability` 必填。** 计划原写"必填 + 否决项检查进 questions 关卡"。但那样会让所有历史 `questions.json` 在升级后过不了 `validate.py questions`，违反改动硬线 1（不破坏已归档 run）。改成 `validate.py triage` 单独跑，旧档案不受影响，新研究由 `SKILL.md` 强制先跑。
2. **内置 `pricing` 的默认锚定已换成 v2，旧四组降级为 `pricing-v1`。** 首轮只加了 `pricing-v2.json` + lint，默认仍走 v1、要求新研究显式 `--scale custom`。第二轮审查判这不够：默认路径本身就是错的尺子，靠"记得改用 custom"挡不住任何人，而且默认尺子过不了自家闸门。现在 `--scale pricing` = v2 五组（id `builtin-pricing-v2`），`pricing-v1`（含价格词的旧四组，id `builtin-pricing-v1`）保留只为复现旧档案；两者 id 与哈希都不同，混档会被 `study check` 拦下。历史档案不受影响——它们的 `scores.json` 已经算好了。
3. **study 不单独成脚本**，按计划做成 `run_store.py` 的子命令（推论 C）。实际新增 2 个脚本，与计划一致。
4. **`calibrate.py` 多了 `未校准` 状态。** 计划只列四态，但"概念太少算不出 ρ"不等于"不通过"；合并两者会让报告说谎。已在 `AGENTS.md` 口径规则里登记为第五态。

### 同日补齐（原计划列为「后补」的四项）

上一轮 P2 只做了分诊与锚定体检的一半，单调性、披露、来源分级、`measured` 天花板四项按计划「留在偏差表」。
后来判定这四项不是锦上添花——它们各自堵一个"报告会说谎"的口子，于是补做：

| 原缺口 | 落点 | 补的是什么 |
|---|---|---|
| 锚定五档单调性 | `validate.py` `anchor_monotonicity()` | 两路离线弱信号：**程度词梯**（最早出现者定档 0–4，要求严格递增）+ **字二元组**相邻/远距相似度（仅作提示）。四态判定 `ok / reversed（阻断） / unordered（阻断） / direction_unreadable（警告）`，另有 `anchor_band_flat`、`anchor_tier_collision` 两条警告。不引入任何外部依赖，也不假装做嵌入 |
| 披露六要素 + 具名复核人 | `run_store.py` `check_disclosure()` + `templates/disclosure.json` | 六要素（合成标注/人设来源/量表/锚定集/校准状态/局限）+ 具名复核人；与 `scores.json`、`run.json`、`personas_meta.json` 逐项**对账**，不是只看有没有填。复核人写占位词（待定/TBD/无/我/agent）即阻断 |
| 人设来源 A/B/C | `run_store.py` `PERSONA_GRADES` + `templates/personas_meta.json` | A 真实记录 / B 分布对齐构造 / C 纯合成，缺省按 `unknown`→当作 C 处理并警告。C 与 `unknown` **禁止**在报告里声称代表性（正则拦「具有代表性/代表目标人群/普遍如此/典型样本」） |
| `measured` 天花板可达 | `calibrate.py` `check_provenance()` + `templates/calibration_baseline.example.json` | 不是伪造数据换可达，而是把「可验证、不可伪造的路径」做全：基准必须带 `source/method/n_human≥20/collected_at/reviewed_by`，示例文件带 `synthetic_example:true` 被硬拒；达成率改用留出集为闸门依据；`attainment > 1.0` 判**降级**而不是通过 |

**关键决定（做法上的，不是数量上的）：**

- **旧档案不被追溯性判死。** 披露做成 `run.json.disclosure_required` 开关（`cmd_init` 新档案默认 `true`），
  历史 run 没有这个键就跳过披露关卡——否则升级一次脚本，过去所有报告全变红。"会让旧报告失败"不是不做的理由，
  是必须做成 opt-in 的理由。
- **锚定集 id 不可信，所以要哈希。** `anchor_set_id` 是手打的，可能写错或改内容不改名。
  `score_ssr.py` 现在同时算 `anchor_sha256`，`study check` 拿 id + hash 一起比。尺子被改过一个字就要失败。
- **`measured` 的可达性来自「可追溯」而不是「可填写」。** 没有真人数据时，正确的行为是**仍然不可达**，
  并明确说出缺哪一项（`missing_metrics` 会列出 `provenance.*` 的具体字段名）。
- **`--bootstrap 1` 不再崩。** 审查时发现 `cluster_bootstrap_ci` 对小样本返回 `None`，而 `cmd_analyze`
  无条件索引 `ci95`，直接 `TypeError`。改为把正数抬到 200 下限，并把调用点改成 `(uncertainty or {}).get("ci95")`。
- **「整簇重抽修好了区间」这句话在 k=2 时是错的。** 这是审查中最该改却没改的一处：`k` 个簇的重抽均值只落在有限个支撑点上
  （`k=1` 只有 1 个、`k=2` 只有 3 个），分位区间的真实覆盖率远低于名义 95%，簇数本身的信息量不是重抽能造出来的。
  现在的做法是分档：`k=1` 返回 `ci95: null`（`ci_method=no_ci`，一个簇的重抽等于没重抽，此前给出 `[m,m]` 是假精度）；
  `2≤k<10` 按 `t(k-1)/z` 放大半宽并保留 `ci95_boot_only`；`k≥10` 才是纯分位区间。`mdd` 用同一个 `crit`，
  `compare_stimuli.py` 的 `pair_mdd` 取两方案里较少的簇数——否则同一个文件里区间用 t、`mdd` 用 z，两条结论会打架。
- **旧尺子该被判死就判死。** 拿新的锚定 lint 跑旧四组（现名 `pricing-v1`）：18 处被测词违规（`贵/划算/预算/价` 进了尺子）
  + 4 组 `direction_unreadable`，`--strict` 下 rc=2。它没有"因为只查违规词就静默通过"。
  第二轮审查后这条从"文档里劝人别用"变成"改默认值"：`--scale pricing` 现在就是 v2，默认路径自己过闸门。

### 第二轮审查（同日，逐条修掉的）

| 问题 | 症状 | 修法 |
|---|---|---|
| 空方案让 `compare_stimuli.py` 崩 | `scores.json.responses` 为空 → 整簇重抽返回 `None` → 索引 `boot["n"]` 抛 `TypeError` | `check_study` 先判「responses 为空」并阻断；`compare_stimuli` 再兜一层 `boot is None`，报人话不打堆栈 |
| 只给排序的真人基准走不通 | 文档写 `{id, mean\|rank}` 二选一，实际 `load_concepts` 只映射 `rank_point`，下游读 `rank` → 永远 `SystemExit` | 评分侧把 `rank_point` 映成 `rank`；rank-only 基准现在能算出 ρ，天花板仍是 `assumed`（没有重测就没有 measured） |
| 默认尺子过不了自家闸门 | `--scale pricing` 仍是含价格词的四组，而 `pricing-v2` 只是模板 | 默认换 v2、旧四组改名 `pricing-v1`；并加测试断言"默认尺子必须零错通过 lint、且与模板逐字相同" |
| 混档可能悄悄过关 | 一档有 `anchor_sha256`、另一档没有（旧版评分）时，`shared` 只剩一个值，校验通过 | 有哈希与无哈希混在一起 → 阻断；`anchor_set_id` 的取值改为与 `contract_fingerprint` 同源（`run.json` 没写就退到评分实跑值） |
| 自定义锚定的哈希按字节算 | 只改缩进就被判"换尺子"，报错信息指向一个不存在的问题 | 两条路都改成**内容哈希**（`sort_keys` 后的 `sets`），改字才变 |
| 中性中点被误判 | `不一定` 含"一定"，被 `midpoint_not_neutral` 拦下 | 强度词前面是 `不/没/别` 时不算强度；`我完全不接受` 之类照旧拦 |
| 旧档案被追溯判"声称代表性" | 该检查没跟 `disclosure_required` 开关走，老报告升级后变红 | 与披露其余部分一致：只对新档案生效，旧档案保留历史措辞 |

### 仍然没做（不是代码能解决的）

- **真人基准**：本机没有任何真人数据，`calibrate.py` 只能跑 `assumed_0.85`，报告只能写「未校准」。
  机制已备好（见第十节与 `references/HUMAN_VALIDATION.md` 的采集顺序），缺的是 30–50 份真人排序。

---

## 十二、对话式访谈层（v2）· 改造方案

> 状态：**方案，未实施**（2026-12-07 第二次修订）。前三节把"数"做对了（区间、校准、披露）；
> 本节要让"话"变真。v1 写在同一天早些时候，被 `AGENTS.md` 逐条审计后改掉了 12 处——
> 审计记录见 §12.0，读方案的人先看这张表，就知道哪些坑已经踩过。

### 12.0 v1 → v2：改了什么，为什么

| # | v1 的写法 | 问题 | v2 的处理 |
|---|---|---|---|
| 1 | `double_barreled`：≥2 疑问标记**且指向不同 topic** | "指向哪个 topic"是语义判断，违反硬线 2 | 只数疑问标记，不判指向（规则降级为事实计数） |
| 2 | `leading_question`：或**在问题里先给出选项** | 同上，识别"给了选项"必须读懂句子 | 删掉这半句，只留正则；归 Agent 抽检 |
| 3 | `guide_drift` 用 Agent 自填的 `topic_id` 判断跑题 | 生成方自证，与"coverage 不许 Agent 手写"自相矛盾 | `topic_id` 由 `qid` 反查 guide 得到，Agent 只许写 `qid` |
| 4 | 对象表只写"谁写/谁校验" | 没写"**谁能看见谁**"，一个主持人跨受访者复用就等于破隔离 | 契约加一列，主持人一人一场 |
| 5 | 不理会 `verify` 的一题一行 | `qa_matrix.csv` 双向严格等号，按 ask 归并后必红 | 行数与外键口径一并改（§12.6） |
| 6 | `transcripts/<pid>.jsonl` | 无波次维度，前后测与 `--replicates` 互相覆盖 | `<pid>__w{n}.jsonl` + 每行 `wave` |
| 7 | `--max-turns 12` / `--max-probes 10` | 6 个 topic 至少 6 个主问 turn，算不出 10 层探测 | 改成预算公式（§12.7） |
| 8 | 配额 60/20/12/8，验收 6 人 | 6 人取整后 `refusing = 0`，P0 恰好测不到负面能力 | `n≥7` 每种保底 1，`4–6` 人至少保 `refusing`/`perfunctory`（§12.4） |
| 9 | 引语 ≥20 字连续子串 | `perfunctory` 单 turn 常不足 20 字，只有长篇能被引用 | 门槛按比例（§12.5） |
| 10 | 配额按 `pid` 排序分配 | 现有实现已按 `sha256(pid)` 排，注释却写"stable by id" | 保留实现，补一条"跨 study 稳定"的断言 |
| 11 | `guide.json` 的 sha256 只写在风险里 | 与 `anchor_sha256` 是同一类毛病，当时判为必做 | 升进 P0 契约 |
| 12 | 验收"6 人 × 8 turn" | 与 `AGENTS.md` 第六节"10–15 人、单轮"打架 | 提出修订第六节（§12.9 末尾，待确认） |

**另外两处是方案自身的事实错误，必须一起改：**

- **v1 说"D-3 没有负面能力"，不准确。** `run_survey.py` 早已有 `ANSWER_MODES` 六态
  （`deliberate/affective/herd/habit/constrained/perfunctory`）、默认份额 0.60/0.12/0.10/0.08/0.05/0.05、
  逐人 `min_answer_chars`，并已落进 `responses.json` 的 `answer_mode`。所以 **v1 要新建的 `cooperation.json` 是重复造轮子**，
  v2 删掉它，只在现有六态上加第七态 `refusing`。
- **v1 说"没有配额对象"，也不准确。** `01_brief/quota.json` + `validate.py quota` 已经存在，管的是**人设构成**
  （分段占比偏差），不管行为。两者不冲突，但方案里必须写清"配额有两个，别混"。

### 12.1 先读到的现状（改之前的事实，不是推测）

| 事实 | 位置 |
|---|---|
| 一人一份任务文件、所有问题一次答完；`answer_mode` 只影响"说话方式"，不影响轮次 | `run_survey.py` `render_task_md` / `style_block` |
| 追问是 `06_analysis/followups.md`（OPTIONAL），不进评分、不进档案契约 | `run_store.py` `OPTIONAL` |
| `qa_matrix.csv` 一题一行，`verify` 双向等号校验 | `run_store.py` 1383–1421 |
| `STUDY_CONTRACT` 七项：personas / questions / scale / anchor id / anchor hash / embedding / is_true_ssr | `run_store.py` 1067 |
| 逐人研究包 `03_research/research_pack.json` 已有"只给本人的资料"通道 | `run_survey.py` `build_research_block` |

**结论：缺的仍然只有四个东西——轮次、主持人行为账、拒答、可回溯引语。** 其余（配额、长度预算、人设来源）都已存在或已在前几节做完。

### 12.2 对象契约（三个新对象，一个都不多）

| 对象 | 落盘 | 谁写 | 谁校验 | **谁能看见谁** |
|---|---|---|---|---|
| 提纲 | `01_brief/guide.json` | Agent（版本化） | `validate.py interview` | 主持人 + 全部受访者可见（同一份） |
| 对话 | `04_interviews/transcripts/<pid>__w{n}.jsonl` | Agent 追加 | 脚本只读 + 哈希链 | **仅本人与本人那场的主持人** |
| 探测账本 | `04_interviews/coverage.json` | **脚本从 transcript 推导** | 脚本 | 只读产物 |

`guide.json`：

```json
{
  "guide_id": "pricing-2026-12", "version": 1,
  "questions_sha256": "与 01_brief/questions.json 内容哈希一致",
  "topics": [{
    "topic_id": "T1", "label": "现在这扇窗的状况",
    "main_qids": ["q1", "q2"],
    "probe_targets": ["具体是哪一段难受", "上一次发生是什么时候"],
    "probe_depth_max": 3,
    "off_limits": ["住址", "收入明细"]
  }],
  "global_off_limits": ["政治", "宗教"],
  "stop_rules": {"max_turns": null}
}
```

**`qid` 是全系统唯一的问句 id，不新开一套。** 追问不写进 `questions.json`，其 `ask_id` 由规则生成：
`<qid>-p<k>`（如 `q2-p1`）。于是 `topic_id` 永远可由 `qid` 反查——`validate` 能查"每个 qid 在 guide 里
恰好出现一次"（覆盖），也能查"这个 interview turn 的 qid 不在 guide 里"（跑题），两件事都不需要语义判断。

`transcript` 每行（`prev` 是上一行原文的 sha256，第一行为空串）：

```json
{"turn":3,"wave":1,"speaker":"interviewer","kind":"probe","ask_id":"q2-p1","qid":"q2",
 "topic_id":"T2","probe_level":1,"text":"你说的『怕拖工期』，具体怕哪一段？","prev":"..."}
{"turn":4,"wave":1,"speaker":"respondent","kind":"probe","ask_id":"q2-p1","qid":"q2",
 "topic_id":"T2","probe_level":1,"text":"怕拆旧完等窗那几天，家里没窗，灰全进来。","prev":"..."}
```

`kind` 只有 `main` / `probe` 两值（拒答不是 turn 类型，是 `status`）。`speaker` 只有 `interviewer` / `respondent`。

`coverage.json`（脚本推导，Agent 不许手写）：

```json
{"by_topic": {"T1": {"asked": true, "main_turns": 2, "probe_level_reached": 2,
                     "respondent_chars": 184, "status": "covered", "refusal_turns": []}},
 "totals": {"turns": 18, "probes": 6, "refusals": 1,
            "topics_total": 6, "topics_covered": 5, "topics_thin": 1},
 "chain": {"ok": true, "files": {"p001__w1": "sha256:..."}},
 "derived_from": ["transcripts/p001__w1.jsonl"]}
```

`status` 封闭四态：`covered` / `thin` / `refused` / `unasked`。`thin` 的判据写死：主问答了但
`respondent_chars < min_answer_chars`，或 `probe_level_reached = 0` 而回答长度 ≥ 2 × 门槛（§12.3 最后一行）。

**`min_answer_chars` 从 `04_interviews/responses.json` 骨架读**（`run_survey.py` 已逐人写入），
脚本不自己猜、也不用全局 `--min-chars` 顶替——否则 `perfunctory` 的短答会被判成 `thin`，等于把配额判成缺陷。
`chain` 必须**逐文件**记：一场访谈一个链，`coverage` 只是汇总，不能拿汇总值当链头。

### 12.3 主持人 lint（去语义化后的最终表）

`validate.py interview` 只做机械化关卡。**判"该不该追问""问得好不好"不在这里**，归 Agent 抽检。

| 规则 | 机械定义 | 级别 |
|---|---|---|
| `leading_question` | 正则 `(是不是\|对不对\|你也觉得\|难道不).{0,12}(吗\|吧\|？)` | 阻断 |
| `double_barreled` | 同一 interviewer turn 内疑问标记 ≥2 次（**不判是否指向同一 topic**） | 警告 |
| `praise_token` | 词表 `很好\|太棒\|非常有意思\|说得对` | 警告 |
| `echo_back` | interviewer turn 里含受访者上一 turn 的 ≥12 字连续原文 | 警告 |
| `probe_overrun` | 该 `qid` 的 `probe_level > probe_depth_max` | 阻断 |
| `off_limit_probe` | interviewer turn 命中该 topic 或全局的 `off_limits` 词表 | 阻断 |
| `guide_drift` | `ask_id` 的 `qid` 前缀无法映射到任何 topic；或连续 3 turn 未知 | 阻断 |
| `probe_skipped_on_long_answer` | `probe_level = 0` 且上一 responder turn 字数 ≥ 2 × `min_answer_chars` | 警告（事实，不判对错） |

**明确不做**：`necessity`（这次追问是否必要）、`justified_skip`（该跳过时是否跳过）、`empathy`
——外部那套五项二元标准里有两项靠人读，脚本不假装能查。

### 12.4 负面能力：扩现有六态，不新建文件

| 改动 | 内容 |
|---|---|
| 第七态 | `ANSWER_MODES` 加 `refusing`，`MODE_HINTS` 写"这个我不想细说，换个话题"，`MODE_LABELS` 写"拒答" |
| 份额 | 新默认 `0.55 / 0.12 / 0.10 / 0.08 / 0.05 / 0.04 / 0.06`（从 deliberate 与 perfunctory 各让一点），和仍 = 1.0 |
| 保底 | **七种模式不可能在 6 人里各占 1**：`n ≥ 7` 时每种至少 1 人；`4 ≤ n < 7` 时**至少保 `refusing` 与 `perfunctory` 各 1 人**，其余按最大余数补——否则 6 人时 `refusing = 0`，P0 测不到负面能力 |
| 拒答上限 | `refusal_cap = 2`：`refusing` 人设最多拒 2 个 topic，其余照答。否则 8% 的人拒完全部，等于零数据 |
| 记账 | 拒答记在 `coverage.by_topic[*].status = "refused"` + `refusal_turns`，不进 `qa_matrix` 的"未答" |

份额走 `plan.json.answers.modes`，与现在同一条路；**不新增 `cooperation.json`**。

### 12.5 引语溯源（含短回答规则）

`verify` 新增：报告里 `>「…」——p003` 的引语，去标点与空白后必须满足

1. 长度 ≥ `min(20, ceil(0.6 × 该 turn 净字数))`——短回答按比例，**不把敷衍型人设的引语全判死**；
2. 是**某一个 respondent turn 的连续子串**——跨 turn 拼接、跨人设拼接必失败；
3. 长度不足时记 `quote_short`（警告）而不是阻断，因为"答得短"本身不是造假。

防不了的一件事写在文档里：**挑最极端的一句**。选摘偏差只能靠抽检。

### 12.6 兼容与迁移（硬线 1：不破坏已归档 run）

| 点 | 现在 | v2 |
|---|---|---|
| `responses.json` | 独立维护 | **由 transcript 派生**：`response` = 该人设全部 respondent turn 拼接；`qa[]` 按 `qid` 归并（多个 probe 的文本并入同一 qid） |
| `qa_matrix.csv` 行数 | 双向严格等于 `responses.qa` 条数 | 改为"**≥ 题数**，且每个 `qid` 在 `questions.json`/`guide.json` 里查得到；行上 `probe_level` 记到第几层" |
| 旧档案 | 无 `transcripts/` | `run.json.interview_mode` 默认 `false`；无该键即不检 transcript 与引语，**不追溯判死** |
| CLI | — | 只加 `--dialogue` / `--wave`，不改任何既有参数语义 |
| 目录 | — | 新增 `04_interviews/transcripts/`，只在 `interview_mode=true` 时进 `REQUIRED` |

### 12.7 轮次预算（v1 的 12/10 算不出来）

`stop_rules.max_turns` 缺省时按 `len(topics) + Σ probe_depth_max` 算（6 个 topic × 各 3 层 = 24），
不写死 12。**有效深度 = `min(topic.probe_depth_max, --max-probes)`**：单题上限与逐 topic 上限取小，
不是两套各算各的。`--max-probes` 默认 10（与外部产品口径一致），`--max-turns` 是整场上限，
两者不再互相覆盖。超预算时停在当前 topic 结束处，并在 `coverage.totals` 记 `truncated_by: "max_turns"`。

### 12.8 分期与验收

| 期 | 内容 | 验收（必须真跑） |
|---|---|---|
| **P0** | 12.2 三个对象 + 12.3 lint + 12.5 引语 + 12.6 迁移 + `guide_sha256` 进 `STUDY_CONTRACT` | 12 人跑通，**每场覆盖全部 topic 且每 topic 至少一层追问**（6 topic × 主问 + 1 层 ≈ 12 turn；只跑 8 turn 覆盖率必然不足，不算过）；lint 拦下一句诱导提问；**伪造一句引语，`verify --strict` 必须拦**；删一行 transcript，哈希链必须报；同一 `personas.csv` 两次分配模式完全一致 |
| **P1** | 12.4 第七态 + `refusal_cap`；人格回溯（BFI-10 中译 10 题）；跨人设余弦矩阵 | 6 人与 12 人各跑一次，`refusing` 都 ≥ 1；换一个人设集，同 `pid` 的模式不变；矩阵能发现"12 个人其实一嘴"（平均余弦 > 0.85 时警告） |
| **P2** | 外部标尺自检（Twin-2K-500 复现 ~70%） | 复现不了，说明管线本身有问题——这条只是方法级，不能当本研究的 `measured` |

**P0 不碰 `score_ssr.py`**：SSR 吃的是自由文本，多轮只改变文本长度，不改变"文本→锚定句"的口径。

### 12.9 成本与规则修订

逐 turn 驱动把"1 人 1 次"变成"1 人 8–24 次"。12 人 × 平均 12 turn ≈ 150 次子代理续跑，token 约现在的 **6–8 倍**；
`estimate_tokens` 要按 `--max-turns` 估，先 12 人试跑再放量。

**两处规则已同步修订（2026-12-07，你确认后落地）：**

1. `AGENTS.md` 第六节的验收口径已改成"单轮 10–15 人；**对话模式按第十二节的验收口径**——12 人，每场覆盖全部 topic 且每 topic 至少一层追问"，并写明"只跑通 8 turn 不算"。
2. `AGENTS.md` 的不可削减表已加一条说明：**「第几轮」这一格现在是空的**，档案里没有 turn 概念，`verify` 查不出"第几次被追问才说出这句话"；偏差表最后一行同时注明"这也是「第几轮」为空的原因"。规则不再 oversell。

### 12.10 明确不做

- 语音 / 视频 / 打断 / 停顿：多模态不在文本管线里；
- SOTOPIA 式开放社交：访谈是有目标的单向采集；
- 自动改人设 / 自动优化提纲：破坏可复现，改提纲 = 换研究对象；
- 让 LLM 给"像不像真人"打分：要训练奖励模型，本地做不到；只做机械可算的指标；
- `necessity` / `justified_skip` / `empathy` 三项：必须人读，脚本不假装能查。

### 12.11 风险

1. **逐 turn 会让受访者越来越"在配合访谈"**（像在考试）。用 `refusing` / `perfunctory` 配额与长度预算硬压，不靠提示词。
2. **人设深度是天花板**：没有 `02_personas/src/<pid>.md`，做完 P0/P1 也只得到"更会说话的问卷"。
3. **引语溯源只防编造与拼接，防不了挑最极端的一句**；选摘偏差仍需抽检。
4. **哈希链挡不住"从一开始就编"**：它只保证档内一致，不保证内容为真——真不真由人设等级与披露承担。

### 12.12 一句话

前三节把"数"做对了；这一节让"话"变真。
而"真"的上限不在对话机制，在**人设里有没有具体经验可讲**——`personas_src` 是唯一能把天花板抬起来的东西。
