# SSR 方法论说明

## 1. SSR 解决什么问题

直接让 LLM 给 1–5 分，会出现两个问题：

- 回答集中在 3 分附近；
- 回答分布过窄，难以反映真实消费者差异。

语义相似度评分（SSR）的做法是：

1. 先让合成消费者用自然语言表达态度；
2. 把文本编码成向量；
3. 与 1–5 分对应的锚定语句计算余弦相似度；
4. 把相似度转成 Likert 上的概率分布（PMF）；
5. 多组锚定语句取平均。

## 2. PMF 计算

对一条文本响应 r 和某一组锚定语句 σ1…σ5：

```text
gamma(r, sigma_k) = (1 + cosine(emb(r), emb(sigma_k))) / 2
```

取最小相似度 gamma_min，然后：

```text
p(k) = (gamma_k - gamma_min) / sum_j(gamma_j - gamma_min)
```

评分组件的精确实现（`similarities_to_pmf`）：

```text
cos        = (1 + cosine(emb(r), emb(sigma_k))) / 2     # 形状 (n_responses, 5)
cos_min    = 每行最小值
cos_sum    = 每行之和
numerator  = cos - cos_min
denominator= cos_sum - 5 * cos_min + epsilon
p(k)       = numerator_k / denominator
若 epsilon > 0，在最小相似度位置额外加 epsilon
若 temperature != 1.0，再执行 p_new ~ p_old^(1/T) 并重归一化
```

多组锚定语句的 PMF 取算术平均；整体问卷 PMF 是所有回答 PMF 的逐点平均。**至少使用 4 组锚定语句**；少于 4 组会对锚定措辞过度敏感。本项目购买意向默认 6 组。

embedding 模型会直接改变分数，**不同模型 / 不同锚定语句之间不可横向比较**。评分组件 text mode 默认 `all-MiniLM-L6-v2`；本项目中文量表默认用本地 `BAAI/bge-small-zh-v1.5`。

云端三条路（都是 OpenAI 兼容 `/v1/embeddings`，走 `--backend openai` 加 `--embedding-api-url` / `--embedding-model`）：**硅基流动 `BAAI/bge-m3`**（首选，中文好、有免费额度、国内直连）、**智谱 `embedding-3`**、**阿里云百炼 `text-embedding-v3`**。具体 Key 获取与命令行见 `references/EMBEDDING_SETUP.md`。别用 `text-embedding-3-small` 这类英文为主的模型跑中文访谈——它会系统性压低同义表达之间的相似度。

## 3. 指标解释

- **PMF**：单个受访者或整体问卷在 1–5 分上的概率分布。
- **Mean score**：PMF 与 [1,2,3,4,5] 的加权平均。
- **KS similarity**：合成分布与真人分布的相似度。**当前脚本不产出这个指标**——它需要同一批人设的真人回答作对照，属于 `references/HUMAN_VALIDATION.md` 的手工比对环节。报告里不要写"KS 相似度 0.8x"这类数字。

注意：这些指标描述的是合成分布与真人分布的接近程度，不是销量或需求的预测准确率。

## 4. 量表与锚定语句

不同研究问题必须用不同量表。本项目内置 8 套中文锚定语句：购买意向 6 组、定价 5 组，其余各 4 组，每组 5 句；另有一套弃用的 `pricing-v1`（4 组，锚定句含价格词）只用于复现旧档案。

| 量表 | 1 分 | 5 分 | 示例锚定句（第 1 组） |
|---|---|---|---|
| `purchase_intent` | 肯定不会买 | 肯定会买 | 我肯定不会买 / 我大概不会买 / 我可能会也可能不会买 / 我大概会买 / 我肯定会买 |
| `appeal` | 完全没有吸引力 | 非常有吸引力 | 完全不吸引我 / 不太吸引我 / 一般 / 比较吸引我 / 非常吸引我 |
| `pricing` | 完全不能接受 | 完全能接受 | 我完全不能接受这个条件 / 我大概不会接受这个条件 / 我说不好能不能接受这个条件 / 我大概能接受这个条件 / 我很乐意接受这个条件（尺子里不含价格词） |
| `pricing-v1`（弃用） | 贵得无法接受 | 非常划算 | 贵得无法接受 / 明显偏贵 / 价格还算合理 / 比较划算 / 非常划算（只用于复现旧档案） |
| `relevance` | 完全不相关 | 极其相关 | 跟我完全无关 / 跟我关系很小 / 跟我有一些关系 / 跟我关系很大 / 跟我极其相关 |
| `attitude` | 完全负面/反对 | 完全正面/支持 | 我非常反感 / 我有点不太接受 / 我态度中立 / 我比较认可 / 我非常认可 |
| `trust` | 完全不信 | 完全相信 | 我完全不信 / 我不太信 / 我将信将疑 / 我比较信 / 我完全相信 |
| `clarity` | 完全看不懂 | 一眼就懂 | 完全看不懂 / 大部分没看懂 / 看懂一半 / 基本看懂了 / 完全看懂了 |
| `agreement` | 完全不同意 | 完全同意 | 我完全不同意 / 我偏向不同意 / 我部分同意 / 我基本同意 / 我完全同意 |

### 自定义锚定语句

`--scale custom --custom-anchors <file.json>`，文件格式：

```json
{
  "scale_label": "1=完全不会推荐，5=一定会推荐",
  "sets": {
    "set1": ["完全不会推荐", "大概不会推荐", "说不准", "大概会推荐", "一定会推荐"],
    "set2": ["我绝不会向别人提起", "我很少会提起", "我可能会提起", "我经常会提起", "我会主动推荐"]
  }
}
```

规则：

- 至少 4 组，每组必须正好 5 句；
- 语句要短、通用，不要写进具体产品名或价格；
- 5 句的顺序必须对应 1→5 分；
- 自定义量表必须在报告中写明两端含义。

## 5. 方差与重复采样

工作流要求**每位人设至少 2 次独立回答**，用回答间方差估计稳定性。

本项目在 `run_survey.py` 中用 `--replicates 2` 实现，响应 JSON 里带 `replicate` 字段；`run_store.py analyze` 会按 `persona.id` 分组计算组内标准差，并给出“稳定性较高 / 中等 / 较低”的定性判断，写入 `05_scores/summary.json`。

注意：这里估计的是**合成回答的文本映射稳定性**，不是真人抽样误差，不能当作置信区间。

### 5.1 区间与有效样本量（`analyze`，默认开启）

`run_store.py analyze` 默认对**人设整簇**做 percentile bootstrap（2000 次，`seed=20261127`，同数据重跑结果一致），写进 `summary.json` 的 `uncertainty`；`--no-bootstrap` 只出点估计。

**为什么必须按人设重抽**：同一人设的多轮回答不是独立证据。按回答重抽会把每一轮当成一条新证据，区间因此窄 1.5–2.5 倍——旧实现就是这么错的（`run_store.py` 的 docstring 曾自己承认"CI is narrower than a person-level resample"）。整簇重抽把一个人的多轮绑在一起，才对应设计效应的定义单位。

四个数一起读：

| 字段 | 含义 | 误用后果 |
|---|---|---|
| `n_eff` | 有效样本量 = `n / deff` | **这才是样本量**；拿调用次数当样本量会高估 5–8 倍 |
| `deff` | 设计效应 = `1 + (m̄−1)·ρ` | 忽略它就无法解释"多轮"为什么没带来成倍信息 |
| `rho` / `rho_source` | 同一人设轮次间相关 | 每人 <3 轮时只能按 0.7 假设，标 `assumed`，报告须写"需核实" |
| `mdd` | 可检测差异 = `crit·√2·SD/√n_eff` | 分差小于它时排名是噪声，不许写"更高/更低" |
| `ci_method` | 区间怎么来的（见下） | 决定这个区间能不能用来比较 |

`rho` 在"≥5 个簇且每人 ≥3 轮"时按一元随机效应估计（`MSB`/`MSW`）；否则退化到假设值。**`m=2` 时估计不稳，不要假装估出来了。**

- **`n_boot` 少于 200 会被强制提到 200**：分位数尾部太稀时区间会明显偏窄（150 次时实际覆盖率约 71%，100 次约 50%）。
- **`k = 1` 时 `ci95` 为 `null`**（`ci_method="no_ci"`）：一个簇的重抽每次抽到它自己，分位区间退化成 `[m, m]`——那不是"很准"，是"根本没估"。联合组各算一个簇，所以它们的区间也是 `null`。
- **`2 ≤ k < 10` 时标 `bootstrap_t_widened`**：半宽按 `t(k−1)/1.96` 放大（`ci_widen_factor`），原始分位区间留在 `ci95_boot_only`，区间夹在量表 `[1,5]` 内并记 `ci_clamped`。`k` 个簇的重抽均值只有有限个支撑点（`k=2` 时 3 个），分位区间覆盖率远低于名义 95%，**簇数少不是重抽能修的**。少簇的区间只说明"不知道"，不能拿它证明差异。
- **`k ≥ 10` 才是纯分位区间**（`bootstrap_percentile`，`mdd_z = 1.96`），这个 10 与 `P(rank1)` 要求的最小人设数一致。
- **簇间方差为 0 时同样不给区间与 `mdd`**（`ci_method="no_ci"`, `ci_reason="zero_variance"`）：所有人设得分完全一致时，分位区间宽度恒为 0、`mdd` 也变成 0。前者被读成"零误差"，后者让任何极差都"可检出"，两个都是假精度。零方差在实践里通常意味着评分退化或人设同质化，先查这个。
- `coverage` 明写覆盖范围：`persona: measured`，`model` / `anchor: not_covered`。**区间不覆盖锚定误差与真人抽样误差**，写"95% 置信度下真实人群均值落在…"是错的。
- 判定口径写死在 `references/RESEARCH_PLAYBOOKS.md` §5.1：两组 `ci95` **不重叠**且分差 **≥ `mdd`** 才可写"差异明显"。

## 5.2 分档（`overall.verdict`）

`analyze` 会给出一个启发式分档：`≥4.0` 强信号 / `≥3.5` 偏正面 / `≥3.0` 中性偏弱 / `<3.0` 弱信号，写进 `summary.json` 的 `overall.verdict`（含 `band` / `mean` / `rule` / `note`）。**这是本项目工作流内部的沟通口径，不是行业标准，也不是真实市场表现预测**；报告一律抄这个字段，不按平均分自己重算，避免同一次调研出现两个档位。

## 6. 本项目的后端（都有没有在算真正的 SSR？）

关键实现：评分组件 `ResponseRater` 支持**预计算 embedding 模式**——只要参考语句 DataFrame 带 `embedding` 列，它就不会加载自己的 MiniLM 模型，而是直接用你给的向量执行上面第 2 节的公式。本项目借此把"embedding 从哪来"和"SSR 怎么算"解耦：

```text
任意 embedding 源 → 预计算向量 → ResponseRater(embedding mode) → 评分公式 PMF
```

| 后端 | embedding 来源 | 是否真 SSR | 依赖 |
|---|---|---|---|
| `local`（默认） | 本地 sentence-transformers，默认 `BAAI/bge-small-zh-v1.5`（可改） | ✅ | 首次自动下载模型，之后完全离线 |
| `openai` | OpenAI 兼容 `/v1/embeddings`，模型名由用户填 | ✅ | 用户自己的 API Key + 网络 |
| `official` | 官方 text mode，自动加载 `all-MiniLM-L6-v2` | ✅ | 需要能下载模型 |
| `auto` | 依次尝试 local → openai → official | ✅（成功时） | 结果带 `backend_trace` |
| `fallback` | 无，纯关键词词典 + 高斯近似 | ❌ **不是 SSR** | 无 |

**首次使用不需要用户手动装任何东西**：由 Agent 执行 `references/EMBEDDING_SETUP.md` 里的三条命令，装依赖、用国内镜像下载默认模型并跑一条冒烟。默认模型名不用指定，可用 `--local-model` / `--local-model-path` 修改；下载地址、三家云端 API 的获取步骤见同一文件。

若手动安装，评分组件只能从 GitHub 源码装（PyPI 无此包）：

```bash
pip install git+https://github.com/pymc-labs/semantic-similarity-rating.git
```

结果 JSON 字段：

- `is_true_ssr`：是否为语义向量评分；
- `ssr_engine`：`ssr_embedding_mode` / `ssr_text_mode` / `none`；
- `embedding_model`、`embedding_dim`、`n_reference_sets`；
- `backend_trace`：auto 模式下各后端的成功/失败原因。

`--strict` 会在没有任何真 SSR 后端可用时直接失败，避免静默产出无效数字。版本对比前先核对两份 `summary.json` 的 `is_true_ssr`、`embedding_model` 与 `scale` 一致；不一致时不得放在一起比较。

### 为什么 fallback 不算 SSR

fallback 只统计正向/负向关键词，用 `tanh` 映射到一个目标分数，再套高斯权重生成 PMF。它没有 embedding、没有余弦相似度、没有锚定语句参与，因此：

- 换一套同义表述就可能得到不同分数；
- 对反讽、条件句、长段理由无法理解；
- 分布形状是人为设定的，不是语义相似度推出来的。

它唯一的价值是：在没有模型、没有网络时验证"脚本能不能从头跑到尾"。**任何使用 fallback 的报告都必须显式声明"不是 SSR，仅流程测试"。**

## 7. 限制

- 锚定语句是人工设计的，对结果有影响，针对具体品类做过优化的语句未必适用于其他品类；
- embedding 模型与语言匹配会显著影响结果，跨模型分数不可比；
- 人设信息缺失会削弱产品区分能力；
- 不同人口子群的稳定性不一致，不能作为细分市场的定论；
- 对缺乏公开讨论的冷门品类不可靠；
- 无法捕捉真实预算、库存、渠道、文化、营销曝光；
- 分数描述的是态度分布，不是销量或需求规模预测准确率；
- 不能替代真人研究。
