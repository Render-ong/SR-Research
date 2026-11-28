# 人设设计原则

人设不是装饰，而是 SSR 方法里决定“产品区分能力”的关键变量。

实践经验：如果去掉人口属性，合成问卷的分布看起来仍可能合理，但区分不同产品的能力会明显下降。

## 基础字段

每个人设至少包含：

```text
id, age, income, location, occupation, role,
budget, scenario, pain_point, info_source,
research_angle, archetype
```

说明：

- `role`：决策角色，如自住业主、父母、企业采购、装修负责人；
- `budget`：预算范围，不要只写收入；
- `scenario`：具体使用场景；
- `pain_point`：与产品相关的痛点；
- `info_source`：信息来源，如朋友推荐、短视频、线下门店、行业论坛；
- `research_angle`：该人设的联网检索角度（价格行情 / 真实吐槽 / 安装售后 / 本地市场 / 竞品对比 / 场景痛点 / 标准政策 / 人群讨论 / 信息来源 / 近期资讯），供 Agent 为这个人写差异化查询；
- `archetype`：客户原型名，可用于分群报告。

## 按调研类型扩展字段

标准字段是**下限**，不是上限。`run_survey.py` 会把 CSV 里多写的列自动渲染进访谈提示词，`run_store.py analyze --dims` 也能直接按这些列分群，所以不同调研可以用不同的人设结构：

| 调研类型 | 建议新增字段 | 为什么 |
|---|---|---|
| B2B 采购 | `company_size`、`department`、`seniority`、`purchase_authority`、`procurement_process`、`kpi` | 个人意愿 ≠ 组织会买；否决权与流程决定结论 |
| 政策/社区方案 | `stakeholder_role`、`stance`、`trust_in_institution`、`affected_degree` | 同一方案对不同利益相关方影响完全不同 |
| 留存/流失 | `tenure`、`usage_frequency`、`switch_trigger`、`switching_cost` | 流失是时间与触发点问题，不是态度问题 |
| 体验/流程 | `digital_literacy`、`device`、`attention_context` | 卡点往往来自熟练度与设备，不是意愿 |
| 定价 | `payment_context`、`budget_owner` | 一次性/分期/报销会改变价格判断 |
| 品牌/文案 | `brand_awareness`、`category_habit`、`info_source` | 联想与既有品类习惯决定怎么解读 |

写法：在 CSV 里直接加列即可；不同行可以只给部分字段（缺失的会渲染为空，不报错）。基础字段仍然必须齐全。`templates/persona_dimensions.json` 与 `persona_dimensions.generic.json` 是**字段与取值的参考示例**，不是脚本配置。

## 由 Agent 直接写 CSV：优先原型模式

手写 8 个人设只够演示。正式研究由 Agent 直接生成 30–100 行 `personas.csv`——它比随机组合更会写出自洽的人，也不需要维护配置文件。

优先按**原型**组织：每个 archetype 自带一整套相互配套的取值（年龄、收入、职业、场景、痛点），按预期占比决定每个原型写几行，每个原型至少出现一次。不要对每个字段独立随机——独立随机会生成"62 岁产品设计师担心商铺营业时段施工"这类矛盾人设；人设一旦不可信，回答会趋同或乱编理由，直接削弱 SSR 的产品区分能力。

**可复现性靠文件，不靠 seed**：人设写好后保存到 `$RUN/02_personas/personas.csv`；概念对比必须原样复用这份 CSV。不要在第二轮重新生成人设。

## 门窗/建材类产品推荐字段

```text
house_type
floor
noise_source
renovation_stage
decision_role
install_concern
```

示例：

```text
house_type: 自建房 / 商品房 / 老房翻新
floor: 低楼层 / 高楼层 / 临街
noise_source: 马路 / 广场 / 工地 / 邻里
renovation_stage: 未装修 / 硬装中 / 入住后改造
decision_role: 自己决定 / 夫妻共同 / 父母影响 / 装修师傅影响
install_concern: 漏水 / 施工破坏 / 工期 / 售后 / 隔音效果
```

## 不要这样写

```text
30 岁白领，收入中等，住城市，想买好产品。
```

太抽象，没有预算、场景和痛点，会导致所有 AI 回答趋同。

## 推荐这样写

```text
35 岁女性，昆明自建房业主，家庭年收入 25 万元，负责装修决策。
临街卧室夜间车流噪音明显，预算 800–1500 元/平方米。
最担心安装后漏水和隔音达不到预期，信息来源是朋友推荐和短视频案例。
```

## 人设数量

- 快速试水：20–30 人；
- 常规初筛：50–100 人；
- 正式比较：100 人以上，并配合真人校准。

CSV 有多少行就跑多少人。实际成本按"人设数 × `--replicates`（默认 2）× 版本数"计算子代理次数：50 人 × 2 轮 × 2 个版本 = 200 个子代理，另外每个人设还要 2 条以上检索查询。

人数不是越多越好：人设维度覆盖不足时，把 8 个模板复制成 100 行只会制造虚假的样本量。优先扩展**原型与维度取值**，再扩人数。

## 分群原则

至少保留这些分组标签，方便报告按人群拆解：

- 年龄：18–29 / 30–44 / 45–59 / 60+
- 收入或预算：低 / 中 / 高
- 地区：按业务实际覆盖城市
- 决策角色：自住业主 / 装修负责人 / 采购 / 租户
- 使用场景：噪音 / 保温 / 防尘 / 安全 / 美观

## 持久人设库与回流（人设校准回路）

人设不该每次从猜开始。约定一个跨次复用的 `personas_lib.jsonl`（不进单次研究档案，路径由用户指定或放工作区根）：

```json
{"id": "p_zhuchuang_001", "archetype": "自住业主", "age": "38", "income": "月 2.5 万",
 "location": "昆明", "occupation": "教师", "scenario": "临街卧室噪音",
 "pain_point": "关窗后仍能听见喇叭声", "grounding_sources": "kFang.com/bbs/12345; 昆明统计年鉴2025",
 "study_types": ["concept", "pricing"], "added_at": "2026-11-27", "source_run": "run_20261127_a1"}
```

- **写之前先查库**：目标人群与库中相近原型重叠时，复用其字段并按本次调研扩展，不要从零重造；
- **来源强制**：每个人设的 `grounding_sources` 至少一条真实来源（论坛吐槽、问答、评论、统计年鉴）；`validate.py quota` 会把无来源的人设单列警告"只能当假设"，并按维度算配额偏差；
- **归档前回流**：把本次验证过的人设（来源完整、抽检 ≥3 分、无串扰记录）按 id 去重追加回库，记录 `study_types` 与 `source_run`；**报告里必须写明回流结论（已回流/未回流及原因）**——`run_store.py verify` 会检查这份声明，漏写会被拦；
- **真实资料从哪来**：针对目标群体联网检索（吐槽帖、问答区、评论区、人口/行业统计），LLM 负责把这些碎片组织成自洽人设，而不是凭空编造；
- 库会越用越准：真人验证（HUMAN_VALIDATION.md）的反馈也回流到库里的人设参数。
