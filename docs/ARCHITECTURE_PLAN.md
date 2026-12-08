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

> 状态：**P0 已实施**（2026-12-07 方案定稿同日落地，实施记录见 §12.9b）；**P1 的一半已实施**（第七态 `refusing` + `refusal_cap`，见 §12.9f / §12.9g，仅 `--dialogue` 生效）；P1 剩余两项（BFI-10 人格回溯、跨人设余弦矩阵）与 P2（Twin-2K-500 外部标尺）**未做**——余弦矩阵的阈值经 12 人真跑量过基线后判定暂不上线，见 §12.9g 末。
> 前三节把"数"做对了（区间、校准、披露）；本节要让"话"变真。v1 写在同一天早些时候，被 `AGENTS.md` 逐条审计后改掉了 12 处——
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

**已落地（2026-12-07，记录见 §12.9f）**，落地时比方案多做了三件事：

1. **导入期自检 `check_mode_tables()`**：`ANSWER_MODES` / `DEFAULT_MODE_SHARES` / `MODE_HINTS` / `MODE_LABELS` 少一项时**直接抛 `ValueError`**。因为少一项的后果是静默的——`shares.get(m, 0)` 拿到 0，那个模式永远分到 0 人，不报错不告警，只是那一层负面能力一直空着。
2. **`too_much_refusing` 警告**（`validate.py`，占比 > 20%）：拒答是"这个人不提供数据"，不是"数据难听"；占比过高时有效样本被吃掉一块，与敷衍同一类风险，而镜像的 `too_much_perfunctory` 早就有。
3. **`REFUSAL_CAP` 不写进受访者的提示**：只写主持人任务卡与审计。实测把"最多推掉 2 个"告诉受访者，它每一轮都会附一句「本场拒答计数：1/2」——回答变成了对自己配合度的汇报。**凡是让受访者记账的指令都会污染回答**，这条对其它模式同样成立。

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
   ——**P0 落地后该说明已翻写**：不可削减表改为"这一格现在是通的（仅对话模式）"，偏差表对话行改为**已做**，并明确问卷模式的老档案 `probe_level` 为空、不追溯性补造。

### 12.9b 实施记录（P0 · 2026-12-07）

**没有新增脚本。** 按根规则 C 先试"加子命令"，够用：提纲契约与主持人 lint 归 `validate.py interview`，封存与派生归 `collect_interviews.py`（本来就是唯一合流点），引语扫描归 `run_store.py verify`（本来就是完整性校验）。七个脚本仍是七个。

| 方案条目 | 落点 | 做成了什么 |
|---|---|---|
| §12.2 三个对象 | `templates/guide.json` + `run_store.py` `FOLDERS` / `DIALOGUE_REQUIRED` | `guide.json` 带 `_readme` 说明（qid 必须来自 `questions.json`、同 topic 内每个 qid 只用一次、追问不写进 `questions.json`、`questions_sha256` 取原字节、`max_turns: null` 表示推导）；`04_interviews/transcripts/` 与 `04_interviews/coverage.json` 只在 `interview_mode: true` 时进必需清单 |
| §12.3 主持人 lint | `validate.py gate_interview()` | 提纲契约 7 条（topic 唯一 / `main_qids` 非空且可查 / 跨 topic 不得复用 qid / 全部 qid 覆盖 / `probe_depth_max` 非负整数 / `off_limits` 是字符串数组 / `questions_sha256` 对得上）+ 主持人行为 8 条（`speaker`/`kind` 枚举、`wave_mismatch`、`guide_drift`、`probe_level_mismatch`、`topic_mismatch`、`probe_overrun`、`leading_question`、`double_barreled`、`praise_token`、`echo_back`、`off_limit_probe`、`probe_skipped_on_long_answer`）。**全是字符串匹配、计数、枚举、前缀映射——没有一句判断"这句问得好不好"** |
| §12.5 引语溯源 | `run_store.py` `parse_report_quotes()` / `check_quote()` | `>「…」——p003` 抽出来，去标点空白后必须是该人**某一句**的**连续子串**；下限 `min(20, ceil(0.6 × 该句净字数))`，低于下限只警告 `quote_short`。跨轮拼接被判 `not_found` 并**阻断** |
| §12.6 迁移 | `collect_interviews.py` `write_qa_matrix()` + `run_store.py verify` | `qa_matrix.csv` 加第 10 列 `probe_level`；行数改为"≥ 题数"；每行 `qid` 反查 `questions.json`，查不到即阻断 |
| `guide_sha256` 进 `STUDY_CONTRACT` | `run_store.py` `STUDY_CONTRACT` / `cmd_init --guide` | `init` 时把 `sha256:` 写进 `run.json`，`study check` 跨 run 比对；另加一条阻断：对话模式与问卷模式不能进同一个 study（回答形态不同） |
| §12.7 预算 | `run_survey.py` `dialogue_budget()` | `max_turns = n_main + Σ min(topic.probe_depth_max, --max-probes)`，**不写死 12**；`--max-probes` 默认 10；`turns > 1` 时 `estimate_tokens` 按每场逐轮加输入 |
| §12.4 第七态 | `run_survey.py` `ANSWER_MODES` / `assign_answer_modes`，`collect_interviews.py` `REFUSAL_CAP` 计数 | **已做**，见 §12.9f；**只在 `--dialogue` 生效**——问卷/联合访谈没有 `refused` 通道，份额并回 `deliberate`（§12.9g） |

**两处偏离方案，均已登记进 `AGENTS.md` 偏差表：**

1. **哈希链 `prev` 不在主持人写的时侯加，改在 collect 封存时加。** 方案原文要求"主持人每行自己写 `prev`"，但 **LLM 算不出 sha256**，照写必然整链崩（实验：手写 `prev` 的文件 `chain_broken` 100% 命中）。改为 `seal_transcript()` 在 `collect_interviews.py` 里读文件、逐行补 `prev`、原地重写，三态 `sealed / already_sealed / broken`；主持人任务卡明令"**不要写 `prev`**"。
   **代价写在明处**：`prev` 是封存那刻算的，不是写下那刻算的。封存**之后**改一行仍会被抓（`chain_broken` + `status: invalid`），但"封存之前就已经被人改过"这件事，这套机制查不出来。

2. **双管问题只数问号，不数疑问词。** 方案原文按"疑问词表 + 问号"计数。实测**每句正常中文提问都带 `什么/哪/怎么`**，按词表计数 3/3 全误报，于是收窄为只数 `？`/`?`：两句以上问号才算 `double_barreled`（且只警告不阻断）。"一句里塞两个诉求但只有一个问号"查不出来——那是语义判断，留给不写进脚本的人审。

**P0 验收的实测结果：**

| 验收项 | 结果 |
|---|---|
| 每场覆盖全部 topic 且每 topic ≥1 层追问 | **过**：真实 2 场 × 24 轮问答（48 turn），6/6 topic `covered`、每 topic `probe_level_reached = 1`；`totals` = `turns 48 / exchanges 24 / probes 12` |
| lint 拦下一句诱导提问 | 过：`leading_question` 对「是不是/对不对/你也觉得/难道不…吗」命中即阻断 |
| 伪造一句引语 `verify --strict` 必须拦 | 过：在真实档案上追加一句编造引语 → `rc 2`，「引语无法溯源到 p001 的任何一条回答」 |
| 删一行 transcript，哈希链必须报 | 过：真实档案删第 7 行 → `validate.py interview` `rc 2`（`chain_broken` 3 + `turn_not_monotonic` 1）、`collect` `rc 2` |
| 同一 `personas.csv` 两次分配模式一致 | 过：两次 `run_survey --dialogue` 的 `(id, answer_mode, wave, transcript)` 逐项相同 |

测试从 107 条增至 **121 条**（`DialogueInterviewTests` 14 条，覆盖端到端验证、伪造引语、跨轮拼接、删行、提纲改动、缺 transcript、老档案不追溯、未覆盖 qid、qid 跨 topic 复用、过期哈希、超层 + 禁区追问、`--dialogue --replicates 2` 被拒、**二次 collect 幂等**、**未封存只警告**）。

### 12.9c 端到端冒烟记录（2026-12-07，真跑而非构造）

档案：`.tmpcheck/smoke/`（gitignored）。2 个人设（p001 算账型 / p002 口碑型）× 6 topic × （主问 + 1 层追问）= 24 轮问答。**受访者是真的子代理**：每一轮都是全新子代理、只拿到「人设 + 材料 + 主持人那一句」，看不见提纲、看不见别的问题、看不见别人的回答。主持人由我做，按任务卡的 `ask_id` 规则落 transcript，不写 `prev`。

| 步骤 | 命令 | 结果 |
|---|---|---|
| 提纲契约 | `validate.py interview` | 缺 transcript 前只报 `transcript_missing` + `topic_unasked`，属预期 |
| plan 四问 | `validate.py plan --strict` | `ok`，4 条警告（2 人低于 `min_n=5`、population 未写身份词） |
| 建档 | `run_store.py init --dialogue --guide` | `ok`，`guide_sha256` 入 `run.json` |
| 主持人任务卡 | `run_survey.py --dialogue` | `ok`，`max_turns` 推导为 12 轮 = 24 行 |
| 主持人 lint | `validate.py interview --strict` | `rc 0`；`n_turns 24 / n_asks 12 / n_probes 6`，6/6 `covered` |
| 合流封存 | `collect_interviews.py --strict` | `rc 0`；`seal` 两份都 `sealed`，`chain.ok true` |
| 完整性 | `run_store.py verify --strict --allow-fallback` | `status ok`，`quotes parsed 1 / ok 1`（引语是 p001 第 1 轮原话的连续子串） |

**真跑跑出两个测试没覆盖到的缺陷，都已修：**

1. **未封存的 transcript 被 lint 判死。** `validate.py` 的链检查逐行比 `prev`，而主持人按任务卡**不写** `prev`，于是刚写完的对话一 lint 就报 23 条 `chain_broken`。修法是把链分成两态：全无 `prev` = **未封存**，只记一条 `transcript_unsealed` 警告（链还不存在，查不了篡改是事实，不是错误）；部分有部分没有 = 封存后被改过，仍阻断。这条不改，等于要求"主持人手写 sha256"，那条路本来就走不通。
2. **二次 `collect` 把已封存的档案判成 `broken`。** `with_prev = sum(1 for row if str(row.get("prev") or ""))` 按**真值**数，而链首行的 `prev` 本来就是空串，于是"1 行缺 prev，其余有"→ `broken`。结果是**同一份档案只能 collect 一次**，重跑必须先删档案，断点续跑直接废掉。修法是看**键在不在**（`"prev" in row`），`validate.py` 同一处也照改。

顺带统一了一处口径歧义：**`turns` 数行、`exchanges` 数轮**。预算 `max_turns` 按"轮问答"算（6 主问 + 6 次追问 = 12），而 `coverage.totals.turns` 数的是行（24）。两个数差一倍，只报一个会让 12 轮的合规访谈看起来像超支一倍。现在 `coverage.totals` 两个都报，`validate.py` 的 `n_asks` 与 `n_turns` 同义对齐，任务卡里也写明"一轮问答 = 2 行，整场最多 24 行"。

**这次冒烟没证明的：** 12 人规模下的主持人行为是否退化（2 人与 12 人的差别在于"会不会第 9 个人开始偷懒压缩追问"，这只能靠真跑 12 人看）；`refusing` 第七态与真实嵌入评分（冒烟用 `--allow-fallback` 跳过）——这两项当时属 P1/未做，后来分别补在 §12.9f 与 §12.9g。

### 12.9d 提交前审计（2026-12-07 晚，逐行读 diff + 探针复现）

测试全绿不等于没洞。这一轮把 2070 行新增逐处读过一遍，又用探针在真实档案上复现，找出 6 个真实缺陷——**全部是测试没覆盖到的路径**：

| # | 缺陷 | 后果 | 修法 |
|---|---|---|---|
| 1 | `--replicates` 默认值改为 `None` 后，`--joint-groups` 分支仍写 `range(1, args.replicates + 1)` | **`TypeError` 直接崩**：联合组功能等于废掉（实测复现） | 改用已算好的 `replicates` |
| 2 | 封存后主持人接着往下写，`with_prev < len(rows)` 一律判 `broken` | 中途跑一次 `collect` 就把整场访谈判死，且**补不回来**（重跑只会把改动当新事实再封一次）| 新增"续写"态：前缀自洽 + 尾部无 `prev` → 只给尾部补链，已封存字节不动。`validate.py` 同步为 `transcript_unsealed_tail` 警告（两个脚本对同一份文件不能有两种结论） |
| 3 | `_seal_line` 按白名单挑字段 | 主持人多写的 `note`/`ts` **在封存时被静默抹掉**——封存本该是加锁，不是改记录 | 除 `prev` 外保留所有键 |
| 4 | `coverage.personas.*.wave` 取的是 `key[1]`（= `replicate`，对话模式恒为 1） | 第 2 波的前后测**记成第 1 波**，两波数据分不开 | 从骨架的 `wave` 取；字数门槛也在派生时一并存下，不再二次查表 |
| 5 | 没给 `--guide` 时 `topics_total` 按提纲数 = 0，而 `by_topic` 已从行里长出 topic；`verify` 的 `covered == 0 and topics_total` 因此恒假 | **空账通过校验**："全覆盖"与"一个没问"在文件里长得一样 | 账本记 `guide_given`，`verify` 直接阻断；`collect` 会从档案结构自动找提纲，找不到才告警 |
| 6 | `probe_skipped_on_long_answer` 把"访谈结束"当成"换题"（`nxt is None` 也报），`guide_qid_dup` 的提示打印的是序号而非 topic | 每场访谈末轮必有一条假警告；错误信息读不懂 | 只在真的换题时报；`qid_owner` 存 topic id |

顺带修了两处会让审计读错的地方：对话模式下 `too_short` 拿"整场拼接"比"单次下限"**永远过关**（假保单，改为跳过并在 audit 写明"逐题看 coverage"）；问卷档案的 `optional_missing` 不再列出只有对话模式才该有的两项。

测试 **121 → 127 条**：新增 6 条正好对应上面 6 个缺陷（续写后重新封存且篡改仍被抓、封存保留额外字段、第 2 波记为 2、忘带 `--guide` 仍能找到提纲、末轮不算漏追问、联合组不带 `--replicates` 不崩）。

**仍然没证明的**：12 人规模、真实嵌入评分、`refusing` 第七态——与 §12.9c 相同，本次审计只证明"已写的路径没走偏"，不证明"没写的路径没问题"（前两项后来在 §12.9e–§12.9g 补做）。

### 12.9e 12 人真跑 + 两条对抗验收（2026-12-07 夜）

档案：`.tmpcheck/run12/`（gitignored）。**12 个人设** × 6 topic × （主问 + 1 层追问）= **144 轮问答 = 288 行**，每份 transcript 24 行、`turn` 单调 1..24。

12 个人设给了互不相同、彼此冲突的具体处境：临主路一楼（7 人）/ 靠小区出入口（5 人）；六个原型各 2 人——想换但被二房东和物业卡住的租客、两套空置房每月亏 4500 的房东、按墙厚算过料的装修公司绘图员、因噪音血压升高的退休护士、父母出钱的外卖骑手、被补贴流程绕死的退休职工、怕丢客人的美容店主、以及一个 3 秒说完的赶时间者。**人设深度是天花板**，12 个同壳人设只能测出提示词。

| 步骤 | 命令 | 结果 |
|---|---|---|
| 主持人 lint | `validate.py interview --strict` | `rc 2`；`turns 288 / asks 144 / probes 72 / transcripts 12`；`topics_asked 6`、`topics_reached 6`、`topics_refused 0`；**1 条 `leading_question`（故意留的真阳性，见下）** |
| 合流封存 | `collect_interviews.py --strict` | `rc 0`；12 份全 `sealed`、`chain.ok true`、`guide_given true`；audit `ok` |
| 账本 | `coverage.json` | `topics_covered 6`、`topics_with_gap 6`、`thin_personas ["p002"]`、每 topic `persona_status {covered:11, thin:1}` |
| 完整性 | `run_store.py verify --strict --allow-fallback` | 04 段通过（`topics_with_gap 6`、`thin_personas ["p002"]` 如实挂出，不再误判"没问出可用内容"）；阻断项只剩本归档没跑到 05/06/07 与 disclosure |
| **对抗一：伪造引语** | 在副本里写一句谁都没说过的话署名 p003 → `verify --strict` | **`rc 2` 拦住**：`quotes {parsed 1, ok 0, failed 1}` +「引语无法溯源到 p003 的任何一条回答」 |
| **对抗二：删一行** | 副本里删 p005 第 10 行 → `validate` / `collect` | **`chain_broken 1` + `turn_not_monotonic 1`**；`coverage.chain.ok false`；audit `status invalid`，定位到「p005__w1.jsonl: 第 10 行 prev 与上一行实际哈希不符」 |

**真跑跑出三个测试没覆盖到的缺陷，都已修：**

1. **跨人设折算取"最差"，等于让一个人否决整批。** `build_coverage` 先按人设算每题四态是对的，但折成 topic 时取 `max(rank)`——12 人里只要有 1 个短答，6 个 topic 全判 `thin`，接着撞上 `verify` 的「`topics_covered == 0` 就阻断」，一场 11/12 答得饱满的访谈被判成"没问出可用内容"。修法：**先在人设内把多题折成一个 topic 判定**（题级好坏不能互相抵消），**再跨人设取多数、平票取更差**。同时补三个纯计数字段，让少数派缺口不被多数派吃掉：`persona_status`（几比几）、`thin_personas`（是谁）、`totals.topics_with_gap`（几个 topic 有人没达标，`verify` 直接挂出来但不阻断）。
2. **`topics_covered` 同名不同义。** `validate.py` 的判据是 `asked and not refused`（问到了），`coverage.json` 的是四态（答够了）。同一份归档前者报 6、后者报 0，看着像脚本打架，其实在量两件事。改名为 `topics_reached`。
3. **`thin_personas` 记的是 transcript 主名 `p002__w1`。** 读者是"这个人"，下游按 pid 过滤会全部落空。改为从骨架取 `persona_id`。

**这次真跑暴露的、但没改代码的两件事：**

- **`thin` 是字数代理，不是质量判断。** p002 被分配到 `perfunctory`，门槛 120 字，实测每题 72–114 字——差 6 个字就判薄。但读它的话：「大概五点多到七点多吧，那阵最难受」「本来想的就是六百到九百一平，超过九百我就有点犹豫」「最不放心的是拆旧和安装包不包含进去」——时间窗、价格带、计价口径全是具体的。**短不等于敷衍。** 所以：不因为一个反例去调门槛（那是指标迁就数据），但也不许拿 `thin` 当"回答没用"的同义词。
- **字数门槛是按"被分配的模式"取的，而模式只是一句指令。** p002 被指派 `perfunctory` 却答得很配合，门槛按 120 而非 300 算，判定就此偏离实际行为。要改就得改 `run_survey.py` 的门槛取值口径，会动到所有历史归档的账本结论，不在本轮。

**故意留下的一句诱导提问。** p009 那场「老李家要是这一年真出了毛病，你**是不是**就不换了？」是我写的，被 `leading_question` 拦下，**没有改**：它是 P0 验收「lint 拦下一句诱导提问」在真数据上的证据，p009 的回应「那倒不至于不换」就是被诱导后的反驳。代价是这份归档 `--strict` 永远 `blocked`——真实生产里该做的是**重问那个 turn**，而封存后的 transcript 不可改（改了就是篡改，哈希链会报），只能整场重跑。这条留作"阻断路径确实会阻断"的活样本。

**这次真跑没证明的**：真实 SSR 评分（`--allow-fallback`）、`refusing` 第七态（当时 P1 未做，见 §12.9f；真 SSR 见 §12.9g）、一个 run 容纳多波（§12.11 第 5 条），以及"12 人规模下主持人是否退化"——后者只得到弱证据：11 人仍逐题追问、无模板化痕迹，但 p011 在第 12 轮后开始跳出角色写「（说明：本轮只作为受访者作答，未改动任何文件）」，p009 在第 13 轮后加了「【我这样说对吗？】」。**约 12 轮之后受访者开始配合这个"访谈任务"本身**，见 §12.11 第 1 条。

### 12.9f 第七态 `refusing` + `refusal_cap`（2026-12-07 夜，P1 的一半）

**分配层（真跑）**：同一份 brief / guide / plan，只换 `personas.csv` 行数跑两次 ——

| n | 分配结果 | `refusing` |
|---|---|---|
| 6 | `deliberate 2 / affective 1 / herd 1 / perfunctory 1 / refusing 1`（七种装不下六个，`constrained` 没有）| **1 人（p002）** |
| 12 | `deliberate 6 / 其余六种各 1` | **1 人（p002）** |

同一个 pid 两次都是 `refusing`（哈希定序，与行序无关）。任务卡里两处都在：主持人段的「整场最多拒 2 个 topic」、受访者段的拒答口吻。

**数据层（真跑）**：1 人设（58 岁戒备型房东）× 4 topic，其中 3 个敏感（收入明细 / 家庭分歧 / 被坑经历）、1 个中性（现在的窗哪里难受）。受访者由子代理扮演并逐轮续接，**真的拒了 2 个、答了 2 个**（8 行）。

| 检查 | 结果 |
|---|---|
| `coverage.by_topic` | `T1 refused`（`refusal_turns [2]`）、`T2 refused`（`[4]`）、`T3/T4 thin`；`totals.refusals 2` |
| `qa_matrix.csv` | **只有 2 行**（q3、q4）——拒答题不进"未答"，拒答不是缺失 |
| `audit.coverage.refusal_topics` | `{"p001": 2}`：正好卡在上限，**不告警** |
| 对抗副本（把 q3 也标拒 → 3 个 topic） | `refusal_over_cap {"p001": 3}` + 警告「1 个人设拒答超过上限 2 个 topic（p001 拒了 3 个）：拒答要留，但不能一个人把整场推光」 |
| `validate.py plan`（`refusing: 1.0`） | `too_much_refusing` 命中 |

**真跑抓到的两个问题，都改了：**

1. **可数的配额会污染回答。** 第一版把「整场最多推掉 2 个话题」写进了受访者的倾向提示。结果它每一轮都在正文后附一段「本场拒答计数：1/2 ……给主持人的线索：……」，第 3 轮明明在回答也要声明「配额已用完，本题未再拒答」。**让受访者记账，它就会把回答写成对自己的汇报。** 改成受访者只说"只有个别话题会这样"，数字只留在主持人卡与审计里。那 4 轮原话**原样留在档案里**，它就是这条结论的证据。
2. **单人档案的告警文案出错**：`n_personas=1` 时算出"只有 p001 一个人薄，其余 0 人达标"。改成"没有第二个人可对照"。

**没证明的**：多人混合下 `refusing` 与其他模式的交互（一个人既拒答又敷衍时四态怎么折）；`refusal_cap` 只能在访谈后由审计看见，脚本**拦不住**正在进行的访谈；BFI-10 人格回溯与跨人设余弦矩阵（P1 的另两项）没做。

**兼容性（会改变既有行为，必须知道）：**

1. **保底会覆盖 `plan.json` 里 `refusing: 0` 的写法——仅限对话模式。** 旧计划只写了六种倾向，`refusing` 缺失 → 归一化后是 0 → 但 `n ≥ 4` 且 `--dialogue` 时保底仍会塞进 1 个拒答人，从分得最多的那个模式借。这是有意的（6 人一场否则永远测不到拒答），但它意味着**同一份旧 plan.json 现在会分出一个不同的人**。问卷模式不会再塞拒答人（见 §12.9g）。
2. **`4 ≤ n < 7` 的旧档案重跑会得到不同的模式分配。** 归档里的 `responses.json[].answer_mode` 不受影响（已经写死了），但拿旧脚本结果去对新脚本结果做"同输入同输出"比对会不一致。改动只发生在保底真正借人的那几个人身上；`n ≥ 7` 且份额齐全时与旧行为一致（旧默认 `perfunctory 0.05` → 新 `0.04`，个别 n 的取整会差一个人）。

### 12.9g 第七态的两个泄漏（2026-12-07 夜，代码审查后修掉）

§12.9f 的真跑证明了"拒答能被记进账本"，但只在**对话模式、6~12 人**这一个满足条件的格子里证明过。换两个参数就漏：

| 缺陷 | 现场 | 根因 | 修法 |
|---|---|---|---|
| **第七态外溢到问卷模式** | 12 人同一份 plan 不带 `--dialogue` 跑：`answer_modes` 仍分到 `refusing 1`，`p002.md` 里出现「碰到就直说『这个我不想细说，换个话题』」 | `MODE_HINTS["refusing"]` 由 `style_block()` 无条件注入；而问卷模式**没有 `refused` 通道**（`collect_interviews.py` 只在 `derive_from_transcript` 里读 `refused`）。那句拒答会被当成普通短答写进 `response`，再被 `score_ssr` 当成真实态度，账本里一个字都查不到 | `assign_answer_modes(..., allow_refusing=bool(args.dialogue))`：非对话模式把拒答份额并回 `deliberate`，不派保底，输出里报 `refusing_downgraded: true` + 一句解释。**不静默改写成 `perfunctory`**——那是另一种谎 |
| **n=4 时 `deliberate` 被保底抽空** | 真实 CLI 4/5/6 人：`n=4` 得到 `affective 1 / herd 1 / perfunctory 1 / refusing 1`，基线 0 人 | 保底借人平票时按 `ANSWER_MODES` 顺序取，`deliberate` 恒在第 0 位；而 n=4 要保两次底 | 平票改取**份额最小**的（`(alloc, -norm, -index)`）。n=4 现在是 `deliberate / affective / perfunctory / refusing`，n≥5 分配不变 |

同一个函数里还补了入口校验：`answers.modes` 出现未知键（`refuse` 而不是 `refusing`）、负值或 >1 直接 `SystemExit`。负值原本会被 `sum(v > 0)` 漏掉，实测 `{"deliberate":0.5,"refusing":-0.5}` 出来是"全员认真算账"，不报错。

**顺带补的一条**：对话模式的任务卡现在带一行 `> 提纲指纹 sha256:…`。`run_survey` 的续跑判据只是"transcript 在不在"，所以提纲改过之后旧卡会被静默沿用——卡里问的是旧题，账本按新提纲核算，两边对不上而没有任何一处报错。现在只要有 transcript 而卡上的指纹对不上，就报 `task_stale: [pid…]`；**不自动覆盖**（会打断进行中的访谈）。

**再顺带一条（同类的静默跳过）**：开对话模式要动**两个**开关——`run_survey --dialogue` 产出 transcript，`run_store init --dialogue` 才把 `interview_mode` 写进 `run.json`。只做了前者，`verify` 会把哈希链 / 提纲指纹 / 引语溯源**整段跳过**，而档案看起来齐备。现在 `verify` 会交叉核对：`04_interviews` 里已有 transcript 或 `coverage.json`、`manifest.json` 又写着 `dialogue`，而 `run.json.interview_mode` 不是 true → 直接报问题。只在"对话产物确实在"时触发——升级前的老档案连 transcript 都没有，没有可跳过的东西，所以不会被追溯判死（`test_archive_without_interview_mode_is_not_retro_failed` 仍然绿）。

**这次没修的**：`refusal_cap` 仍然只能在事后由审计看见（它本质上是提示词约束，脚本拦不住正在进行的访谈）；`thin` 仍是字数代理。

**顺带补做的两条验证（同一次审查）**：

1. **真实 SSR 评分链路第一次在对话数据上跑通**。此前所有烟测都用 `--allow-fallback`（词典近似，`is_true_ssr: false`）。这次把 `requirements.txt` 里的 `semantic-similarity-rating`（`--no-deps` 装，另补 `beartype`）装进环境，模型 `BAAI/bge-small-zh-v1.5` 命中本地缓存，`--backend local` 直接出真值：

   | 步骤 | 结果 |
   |---|---|
   | `score_ssr --backend local` | `is_true_ssr: true`、`n_reference_sets: 6`、`n_responses: 12`、`mean 2.4275` |
   | `run_store analyze` | `ci95 [2.3565, 2.499]`、`n_eff 12.0`、`deff 1.0`、`mdd 0.1028`、`ρ 0.7（assumed）` |

   **仍未校准**：没有真人基准，`ρ` 是假设值，`mdd` 随 `ρ` 变。这条只证明"transcript → response → 真 SSR → 区间"这条链能走通，**不证明分数可信**。

2. **跨人设同质度的基线，是量出来的，不是拍的**。12 份真实回答两两余弦：`mean 0.791 / max 0.883 / min 0.646`；把 12 份换成同一段文本做对照得 `1.000`。也就是说，**若按方案 §12.4 的「平均 >0.85 报警」上线，这批正常数据里有 5/66 对会落在 0.85 以上**——阈值没校准，装上去就是一台误报机器。所以跨人设余弦矩阵**暂不做**：先有这个基线，再谈阈值（真实待检的失败形态是"12 个人一个腔调"，那种样本的余弦应该接近对照组的 1.0，与 0.79 的正常簇有明显间隔，但间隔多大要再攒几批数据）。

### 12.9h 提交前复查（2026-12-07 夜）

**验收**：`unittest discover` 139 条全绿（1 条因本机没装本地 embedding 模型跳过）、`tests/validate_local.py` `LOCAL VALIDATION OK`。12 人真实档案重跑一遍：`validate.py interview` 0 error / 0 warning；`collect_interviews.py` 二次幂等（`already_sealed 12`、`chain.ok true`、`turns 288 / exchanges 144 / probes 72`、`topics_covered 6`）；`verify` 的 `interview` 段如实挂出 `topics_with_gap 6`、`thin_personas ["p002"]`，没有新增阻断项。

**代码修了 3 处（都不是新功能）**：

1. 封存用 `write_text` 在 Windows 会把 `\n` 翻成 `\r\n`：链按行内容算，读时通用换行归一，所以不会断；但文件级 sha256 会随平台变，同一份档案在 Windows 封存、Linux 校验就是两个指纹。加 `newline="\n"` 固定证据字节。
2. `build_coverage` 里 `per_qid_main` 只写不读，删掉。
3. 主持人卡「不少于 120 字（敷衍型人设按其三分之一，骨架里已算好）」把**已经折过**的下限写成一条还能再除一次的规则，主持人会读成 40 字。改成按 `mode` 说清「这已经是三分之一下限，不要再除」。

**文档修了 5 处不一致**：`SKILL.md` §6e 表格仍写「六态」，且误称「提纲 = 主持人 + 全部受访者共用同一份」（受访者看见提纲就等于背台词，与同节正文、任务卡、受访者模板直接冲突）；Agent MD 与 `MARKETPLACE_DEPLOYMENT.md` 仍写「六种回答方式」；§12 状态行仍说 P1 全未做（第七态已在 §12.9f/§12.9g 落地）；README 的 64 tests / 74 badge 与目录树缺 `guide.json`、`transcripts/`、`coverage.json`；「每人至少 2 次独立回答」没写 `--dialogue` 的例外。历史小节里「当时未做/没证明」的表述统一加上了指向 §12.9f/§12.9g 的注记，避免被读成当前状态。

**当时测试套件没覆盖、那轮用探针逐项复核过的 4 个行为**：`too_much_refusing`（占比 21% 命中）、问卷模式 `refusing_downgraded: true` 且份额并回 `deliberate`、陈旧任务卡 `task_stale: ["p001"]` + 说明文字、单人拒 3 个 topic 时 `refusal_over_cap {"p001": 3}` 且告警。这四项当时只在 gitignored 的一次性脚本里验过，不在当时的 139 条测试里；**§12.9i 已把它们补成正式单测**，不再是覆盖缺口。

### 12.9i 独立复核后的口径收口（2026-12-08）

外部复核给 8.8/10，指出一条本轮新能力带出的真实读数问题：**只答了 4/6 题的人，其 `response` 仍与完整回答同权计入 `overall.mean_score`，而 `summary.json` 没告诉读者这件事**。独立核验后，复核的表述有两点要修正：

1. `refused_qids` 并没有丢：`collect_interviews.py` 写进 `responses.json`，`score_ssr.normalize_response` 把 extra 原样塞进 `meta`，`scores.json[*].meta` 里一直带着它。缺的是 `run_store.py analyze` **不消费、不呈现**——这是呈现缺口，不是数据缺失，所以修复不必改 collect 或评分链路。
2. 复核建议的「输出完整回答者 / 含拒答者两套均分」会撞口径：`overall.mean_score` 是 `survey_pmf × LIKERT` 的 **PMF 聚合**，不是逐行 `score` 的算术平均。按 `refused_qids` 分组对 `rows[*].score` 求平均，得到的两个数字与 overall 不同定义、不可比——正是 §12.9g 刚修掉的「同名不同义」。

**所以只做兼容版**：`analyze` 新增 `summary.coverage_split`（`available` / `n_full` / `n_partial` / `partial` 逐人清单 / `note`），有含拒答样本时往 `warnings` 加一条口径警示；`templates/report.md` 要求报告如实写出人数与清单。**`overall.mean_score` 一个数未动、评分内核未动、不产出任何分层均分**；问卷模式与旧归档没有该键时 `available=false`，不把「不知道」写成「0 个拒答」。要真正分层比较，须按组重新聚合 PMF，那属于改评分内核，留到有真实数据时再定。

同时把复核点名的 4 条防御路径补成正式单测（`too_much_refusing` 正反两面、`refusing_downgraded` 且断言 manifest 一致、`task_stale` 且断言旧卡未被覆盖、`refusal_over_cap {"p001": 3}`），外加 `coverage_split` 自身两条（含拒答 / 旧档案）：共 7 条，`unittest discover` **146 条全绿（1 跳过）**。此前「只有真跑、没有回归」的格子已关闭。

**仍未做**（复核建议 3）：3–5 个概念 × 30–50 人的真人锚定实验。Agent 只能准备协议与校验器，替代不了真人被试，且与本次打包上传解耦。

### 12.10 明确不做

- 语音 / 视频 / 打断 / 停顿：多模态不在文本管线里；
- SOTOPIA 式开放社交：访谈是有目标的单向采集；
- 自动改人设 / 自动优化提纲：破坏可复现，改提纲 = 换研究对象；
- 让 LLM 给"像不像真人"打分：要训练奖励模型，本地做不到；只做机械可算的指标；
- `necessity` / `justified_skip` / `empathy` 三项：必须人读，脚本不假装能查。

### 12.11 风险

1. **逐 turn 会让受访者越来越"在配合访谈"**（像在考试）。用 `refusing` / `perfunctory` 配额与长度预算硬压，不靠提示词。**12 人真跑已观察到**：p011 在第 12 轮后跳出角色写「（说明：本轮只作为受访者作答，未改动任何文件。）」，p009 在第 13 轮后加「【我这样说对吗？】」。两句都原样留在档案里——改写就是伪造。轮数越长越容易发生，所以 `probe_depth_max` 不只是预算，也是防漂移上限。
2. **人设深度是天花板**：没有 `02_personas/src/<pid>.md`，做完 P0/P1 也只得到"更会说话的问卷"。
3. **引语溯源只防编造与拼接，防不了挑最极端的一句**；选摘偏差仍需抽检。
4. **哈希链挡不住"从一开始就编"**：它只保证档内一致，不保证内容为真——真不真由人设等级与披露承担。
5. **一个 run 只放一波**：`--wave` 只改 transcript 名字与行内波次，`responses.json` / `coverage.json` / `qa_matrix.csv` 都是一个 run 一份。在同一个 run 里跑第二波会覆盖第一波的骨架与账本，而第一波的 transcript 还留着——档案看起来齐备，实际没进评分。这条已经写进 `SKILL.md` §6e；真正的修法（一个 run 容纳多波）会牵动 `responses.json` 的主键与评分口径，不在本轮范围。
6. **"追问"能不能成立，取决于受访者的会话有没有延续。** 每轮新开子代理，受访者就不记得上一轮说过什么，那层追问只是"另一个人重新编一个答案"，`probe_level` 记成 1 了也白记。12 人真跑靠续接同一会话才得到真追问（p001 因此能分清「整块晃」和「缝里抖」，p004 能指出缝的具体位置）。**这是任务卡没说、脚本查不到、但决定数据真假的一条**；已补进 `SKILL.md` §6e 与任务卡（`resume` 用同一个 agent）。脚本无法验证它——`transcript` 只能证明两句话前后相邻，不能证明后一句记得前一句。

### 12.12 一句话

前三节把"数"做对了；这一节让"话"变真。
而"真"的上限不在对话机制，在**人设里有没有具体经验可讲**——`personas_src` 是唯一能把天花板抬起来的东西。

### 12.13 模型异质性：多模型臂的管线支持（2026-12-08）

**动因**：§12.9g 量出的跨人设余弦基线（mean 0.791 / max 0.883，同文本对照组 1.000）说明 12 个子代理共享同一基座——同模型的用词习惯、价值倾向、句式节奏一致，人设提示词只改「口吻」改不了「世界观」。换模型是唯一能结构性拉低这条基线的办法；它提升的是**独立性**（跨人设相关性下降 → n_eff 更可信），不是准确度。

**先实验，后默认**：对照臂复用 §12.9g 的 12 人单模型档；用户从 `/model` 里选 3 个**不同厂商家族**的 flash 档模型（同家族拉不动异质性）；先 4 人试水再放量到 24 场。实验判据：跨人设余弦从 0.79 降到 0.6–0.7、同人设跨模型配对均分差 <0.2 档、分群排序（Spearman）不翻转。**排序翻转 = 原结论依赖模型，比提升更重要。**

**管线支持已做**（默认行为不变，旧档案不追溯）：

- `personas.csv` 可选 `model` 列 → `run_survey.py` 全量登记进 `manifest.models`（没填记 null；列不存在时 manifest 不含该键）；
- `analyze` 在 model 列存在时自动追加 `model` 维度（与其它维度同一套整簇重抽），并写 `summary.models` 计数，多模型时发警告；
- `study check` 把分配内容哈希纳入 `STUDY_CONTRACT`（`models_sha256`）：两方案分配不同、或一半有记录一半没有，都阻断；
- `verify` 对账（幽灵 pid / 漏登记都拦），多模型报告缺「模型异质性」一节直接阻断；
- 报告模板与 `AGENTS.md` 口径同步新增「模型效应与人设效应必须分开读」。

**三个必须防的陷阱**（实验与进管线后都成立）：

1. **平衡分配，不随机**：模型效应与人设效应会混杂——模型 A 整体偏乐观时，「这群人更乐观」和「模型 A 更乐观」分不开；每个模型要覆盖每种原型/回答方式至少一个。平衡靠人排 CSV，脚本不替人做。
2. **评分尺子不变，回答分布会漂**：统一 embedding + 锚定句没变，但不同模型的措辞习惯带来系统性分数偏移——必须用同人设跨模型配对差量出来，不能假装没有。
3. **可复现**：模型名进 `manifest.models` 与 `STUDY_CONTRACT` 指纹，档案才表达得了「每人不同模型」。

**登记在案的缺口**：扇出时传给子代理的 `model` 参数 = `manifest.models` 登记值，这一步是 Agent 的扇出纪律，脚本证明不了（见 `AGENTS.md` 偏差登记表）；`uncertainty.coverage.model` 仍为 `not_covered`——混模型也没覆盖「模型选择空间」的不确定性，口径不动。
