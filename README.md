<div align="center">

<img src="avatars/expert.png" width="120" alt="SR Research avatar">

# SR Research

**Simulated Respondent Research for [WorkBuddy](https://www.workbuddy.cn)** — one isolated agent per persona,
real web research per respondent, and Semantic Similarity Rating instead of asking the model for a number.

[![CI](https://github.com/Render-ong/SR-Research/actions/workflows/ci.yml/badge.svg)](https://github.com/Render-ong/SR-Research/actions/workflows/ci.yml)
[![tests](https://img.shields.io/badge/tests-146%20passing-brightgreen)](#tests)
[![python](https://img.shields.io/badge/python-3.10%2B-blue)](#run-the-scripts-directly-cli)
[![license](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-orange)](LICENSE)

**[▶ Try the expert in WorkBuddy](https://www.workbuddy.cn/share/asset?shareCode=bH0DnmEEzNBWLDUXeRE0wn&sig=71YweYU5bavthnnG)** ·
[中文说明](#中文说明) · [Method](#how-it-actually-works) · [Contributing](CONTRIBUTING.md)

<sub>If the link above has expired (it is a signed link), open WorkBuddy → 专家 → search <b>模拟真人调研专家</b>.</sub>

</div>

---

## What this is

A WorkBuddy expert package that runs a **simulated-respondent study** on almost anything you can describe:
a product concept, a price, a piece of copy, an internal policy, a B2B purchase chain, a packaging change.

You describe the decision you need to make. The expert designs a machine-checked study plan, writes a panel of
personas, gives **each persona its own isolated subagent and its own web research**, collects long-form answers,
and converts them into a 1–5 score distribution with Semantic Similarity Rating (SSR) — free text first,
embedding similarity against fixed anchors second, so the number never comes from the model's own guess —
then writes a report with a full, re-checkable archive.

**It is a directional screen, not a forecast.** Read [Limits](#limits) before using it for anything that matters.

## Why not just ask an LLM "would you buy this?"

Because that produces a number with no provenance. This package is opinionated about three things:

| Most "AI user research" setups | This package |
|---|---|
| One chat, many personas, answers bleed into each other | One subagent per persona, fresh context, no shared state — cross-talk is structurally impossible |
| Personas invented from the model's imagination | Each persona researches its own angle on the web, then writes its own brief in its own voice |
| Model outputs "4.2 / 5" | Model outputs free text only; the score comes from embedding similarity against 5 anchor statements per scale |
| A report you have to trust | Raw answers, per-person sources, scores, statistics, sha256 manifest — all on disk |

## How it actually works

```mermaid
flowchart LR
    A[decision + criteria<br/>plan.json] --> B[validate.py<br/>machine checks]
    B --> C[personas +<br/>per-person research]
    C --> D[run_survey.py<br/>one task file per persona]
    D --> E[isolated subagents<br/>long-form answers]
    E --> F[collect_interviews.py<br/>merge + audit + qa matrix]
    F --> G[score_ssr.py<br/>embedding → PMF]
    G --> H[run_store.py analyze<br/>distribution, segments,<br/>persona-cluster CIs + n_eff]
    H --> I[report.md + verified archive]
```

Only **seven scripts**: five for one run, two for a multi-stimulus study. Each one does only what must be
deterministic:

| Script | Responsibility |
|---|---|
| `validate.py` | The mechanical gate: plan self-check, criteria coverage, quota sanity, score comparability, `interview` guide contract + interviewer lint |
| `run_survey.py` | Fan-out and isolation: one task file per persona; joint-group interviews; resume; `--dialogue` host cards |
| `collect_interviews.py` | The single merge point: per-question `qa`, whole-answer `response`, QA matrix CSV, audit; transcript sealing + `coverage.json` in dialogue mode |
| `score_ssr.py` | Real SSR: embeddings → similarity → PMF, 8 built-in scales + custom anchors |
| `run_store.py` | `init` / `analyze` (persona-cluster bootstrap, n_eff, wave shift, joint groups) / `verify` (archive integrity) / `study init|check` (one premise set across stimuli) |
| `compare_stimuli.py` | Paired cluster bootstrap across stimuli: `P(rank1)`, `mdd`, three-state ranking gate |
| `calibrate.py` | Synthetic vs human: attainment / Spearman / KS / MAPE + bias, ceiling source, holdout |

Everything that needs judgment — the plan, the personas, the questions, the qualitative read, the report — is
written by the agent, not by a template engine. That is deliberate: WorkBuddy already knows how to reason; the
scripts exist only to make the numbers reproducible.

## Quick start

### In WorkBuddy (recommended)

Open the expert and say what you need to decide:

```text
I want to test which of two soundproof-window selling points lands better
with owners of self-built houses in Kunming, budget 800–1500 CNY/m².
```

The expert runs: plan → self-check → brief → personas → per-person research → interviews → merge → SSR score →
statistics → report → integrity check → human-validation checklist.

Cost scales with panel size. Start with **10–15 personas, one round**; scale to 50–100 × 2 rounds only after the
first read looks coherent.

### Run the scripts directly (CLI)

```bash
git clone https://github.com/Render-ong/SR-Research.git
cd SR-Research
python -m pip install -r requirements.txt
python -m pip install "git+https://github.com/pymc-labs/semantic-similarity-rating.git"
HF_ENDPOINT=https://hf-mirror.com python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('BAAI/bge-small-zh-v1.5')"
```

Default embedding model is `BAAI/bge-small-zh-v1.5`; cloud embeddings (SiliconFlow / Zhipu / DashScope) are
supported — see [EMBEDDING_SETUP.md](skills/ssr-market-research/references/EMBEDDING_SETUP.md).

### Two interview modes

The default is a one-shot questionnaire: one task file per persona, `--replicates 2` independent re-answers.
Pass `--dialogue` for a turn-by-turn interview instead — a host asks one question at a time, the respondent
sees only that turn, and the transcript is sealed with a hash chain before it is collapsed into scores. It needs
`01_brief/guide.json` plus `run_store.py init --dialogue`; see [SKILL.md §6e](skills/ssr-market-research/SKILL.md).
In dialogue mode `--replicates` must be 1 (use `--wave` with separate run dirs for pre/post), and the seven
answer modes include `refusing`, whose declined topics are recorded in `coverage.json` instead of being scored.

## Repository layout

```text
.codebuddy-plugin/plugin.json         expert manifest (name, version, license, prompts)
agents/ai-consumer-sim-researcher.md  the expert's persona, boundaries, delivery rules
skills/ssr-market-research/           SKILL.md + scripts + references + templates + examples
avatars/expert.png                    expert avatar (512×512)
docs/MARKETPLACE_DEPLOYMENT.md        runtime defaults of the marketplace build
docs/GITHUB_PUBLISH.md                how this repository is published and protected
tests/                                pipeline tests + local package validator
CONTRIBUTING.md, SECURITY.md          contribution terms, vulnerability reporting
.github/                              CI workflow, issue forms, PR template
requirements.txt                      optional deps for CLI use (local embeddings)
LICENSE                               PolyForm Noncommercial 1.0.0
```

## Tests

```bash
python -m unittest discover -s tests -p "test_*.py" -v   # 146 tests, stdlib only
python tests/validate_local.py                            # package structure, links, avatar, metadata
```

The suite covers the full pipeline end to end — plan gating, fan-out isolation, merge/audit, SSR scoring,
bootstrap CIs over personas, archive verification, cross-stimulus ranking gates, calibration states, and the failure modes that used to be silent (mismatched question ids,
legacy answers mixed into a per-question archive, mis-parsed income buckets).

It also pins the dialogue-era paths that previously had only manual verification — refusal-cap
overage, questionnaire-mode downgrade of `refusing`, stale task-card fingerprints, the refusal-share
gate — plus the `coverage_split` read-out. `run_store.py analyze` reports how many responses came
from partial coverage (refused topics) **without recomputing any score**: `overall.mean_score` is a
PMF aggregate, so a per-group arithmetic mean would not be comparable with it.

One test skips when no local embedding model is installed; everything else runs with **no third-party packages**.

## Limits

- Synthetic respondents are not people. They cannot replace real research, usability tests or A/B tests.
- Anchor wording and embedding model change the scores. Scores from different models are **not** comparable.
- It cannot know real budgets, channel economics, inventory, or media exposure. High-ticket, high-experience,
  heavily local products are only screened, never decided.
- Local embeddings need a ~90 MB model download on first use; cloud backends need your own key.
- The signature claim to keep: **directional early screen**. Validate with 10–15 real people quickly, 30–50 for
  anything you will act on.

## License

[**PolyForm Noncommercial License 1.0.0**](LICENSE) — source-available, **not** an OSI-approved open-source license.

| Use | Cost |
|---|---|
| Personal, study, research, teaching, hobby projects | Free |
| Charities, schools, public research, public safety/health, environmental orgs, government | Free |
| Internal business use, client work, embedding in a commercial product | **Commercial license required** |
| SaaS / hosted service, resale | **Commercial license required** |

Commercial licensing: **renderong@kmqingduan.cn**

Output produced by the expert is AI-simulated inference and does not constitute evidence about a real population.

## Contributing

Issues and pull requests are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md). `main` is protected: PRs need a
green CI run and one review. Security reports: [SECURITY.md](SECURITY.md).

If this saved you a week of guessing, a ⭐ helps other people find it.

---

# 中文说明

> 装好 WorkBuddy、打开本专家，就能让几十位背景各异的 AI 受访者**分别接受独立访谈**，
> 把自由文本用语义相似度映射成可比较的分数，产出一份带完整档案的调研报告。
> **不限于市场调研**：产品概念、价格、文案、流程、渠道、B2B 采购、政策/制度/内部方案征询都能用。

**在 WorkBuddy 里直接试用 →** [打开专家](https://www.workbuddy.cn/share/asset?shareCode=bH0DnmEEzNBWLDUXeRE0wn&sig=71YweYU5bavthnnG)
（链接为签名地址，若失效请在 WorkBuddy「专家」里搜索「**模拟真人调研专家**」）

## 核心特点

1. **零配置**——依赖、模型、Key 都由专家按需处理；用户只需同意联网，不需要提前懂 Python。
2. **先设计再执行**——先写一份 `plan.json` 契约：决策句、判据、人群、研究地、回答方式，写完就机械自检（判据有没有被问到、每类人真有人、地点/类型冲不冲突），再定问法与人设。
3. **每个人独立**——一位受访者 = 一个独立无状态子代理，只拿到自己的人设与资料，结构上不可能串人。
4. **资料真实且不同**——用内置联网能力逐人检索，再由每个角色用自己的口吻写 brief。
5. **不是让 AI 打分**——先收自由文本，再用 embedding + SSR 公式做语义相似度评分，输出 1–5 分概率分布。
6. **一次调研 = 一个可复查档案**——原始回答、逐人资料、来源、评分、统计、报告全部落盘，并做 sha256 完整性校验。

## 它做什么 / 不做什么

**适合**：概念与方案筛选、需求摸底、定价与付费意愿、定位与文案、渠道与触点、体验预期、流失原因、B2B 采购链、政策/内部方案征询、真人调研前的反对意见预演。

**不适合**：预测销量/市场规模/真实付款率；最终定价或投产决策；法律、监管、医疗、金融高风险决策；把合成引语冒充真人评价；跳过真人验证；把政策类模拟意见说成民意。

**结论永远是早期方向性初筛**，最终判断必须由真人校准：快速验证 10–15 人，稳妥验证 30–50 人。

## 快速开始（WorkBuddy 内）

直接对专家说：

```text
我想测试两个隔音窗卖点哪个更容易被昆明自建房业主接受，预算 800-1500 元/平方米。
```

专家会先问清决策、角色、刺激物、量化和用途，再依次完成：建档案 → **写研究计划并自检** → 写简报 → 写人设 → 逐人检索 → 一人一子代理访谈（判据/回答方式/联网核实按计划注入） → 汇总体检 → SSR 评分 → 统计/定性/报告 → 完整性校验 → 真人验证清单。

访谈成本随人数线性增长：首次建议 10–15 人 + 单轮，再放大到 50–100 人 × 2 轮。

## 管线（7 个脚本：5 个执行层 + 2 个 study 层）

```text
plan.json（Agent 写 + validate 自检）
研究简报 + 人设 CSV + 问题清单 + 逐人资料包 + 联合分组（可选）
  → validate.py              计划自检 + 判据覆盖 + 配额 + 可比性（机械关卡）
  → run_survey.py --plan     一人一份 tasks/<pid>.md（注入判据/回答方式/联网规则）
  │                          --joint-groups 受控联合访谈（一组一份任务）
  │                          --resume 断点续跑（跳过已完成的人）
  → 子代理逐人作答           results/<id>.json（单人一人一个；联合组一个子代理扮全组）
  → collect_interviews.py --plan  合流 + 硬拦截 + 逐题 qa + 判据/方式/核实三张表 + qa_matrix.csv
  → score_ssr.py             embedding + SSR 公式 → scores.json
  → run_store.py analyze     分布 / 稳定性 / 分群 / 按人设整簇自举（n_eff、deff、ρ、mdd）/ --against 波次位移 → summary.json
  → Agent 写                 quality_review.md 抽检表 + qualitative.md + report.md
  → run_store.py verify      必填检查 + 抽检条数 + 回流声明 + 问答对照 + 模型三关（附录 A 驱动模型列 / 主持人模型 / 扇出回执对账）+ INDEX.md + sha256 manifest + zip
```

多方案（对比/价格阶梯）在这一层外面再套一个 study，**run 结构不变**：

```text
  → run_store.py study init/check   建 study.json、校验所有人设/问题/量表/锚定/嵌入真的一致（sha256）
  → compare_stimuli.py              配对整簇重抽 → 每方案 mean/ci95/n_eff/mdd/P(rank1) + 排名三态闸门
  → calibrate.py                    合成 vs 真人：达成率/ρ/KS/MAPE+偏差方向/留出 → 四态结论（缺基线写未校准）
```

| 脚本 | 职责 |
|---|---|
| `skills/ssr-market-research/scripts/validate.py` | 唯一的机械关卡：计划四问自检、判据覆盖、配额偏差与来源、分数可比性、题级分诊、锚定体检 |
| `skills/ssr-market-research/scripts/run_survey.py` | 扇出与隔离：一人一份任务文件，禁止跨人泄漏；联合访谈分组；断点续跑 |
| `skills/ssr-market-research/scripts/collect_interviews.py` | 唯一合流点：回填整段 `response` 与逐题 `qa`、生成 `qa_matrix.csv`、体检 |
| `skills/ssr-market-research/scripts/score_ssr.py` | 真正的 SSR 评分：8 个内置量表 + 自定义锚定 |
| `skills/ssr-market-research/scripts/run_store.py` | `init` 建档案、`analyze` 统计事实（整簇自举 / 波次位移）、`verify` 校验/索引/打包、`study init/check` 管多方案前提 |
| `skills/ssr-market-research/scripts/compare_stimuli.py` | 跨方案配对重抽、`P(rank1)`、`mdd`、排名三态闸门 |
| `skills/ssr-market-research/scripts/calibrate.py` | 合成 vs 真人四指标校准与四态结论 |

计划、人设、问法、研究 brief、抽检表、定性分析、报告、人设库回流由 Agent 完成，脚本不做这些。**计划不是可跳过的文档**：`plan.json`、`plan_check.json`、`questions.json`、`quality_review.md` 都是归档必填，`verify --strict` 还会检查自检没有被拦、抽检表不少于 `max(3, 10%)` 条（**分母 = 非空回答条数 = 人数 × 轮次**，不是人数）、报告写明了人设库回流结论；逐题档案另查 `qa_matrix.csv` 行数是否等于题数总和（少了/多了/混进 legacy 整段行都拦）与报告"问答对照"附录（旧档案自动跳过）。计划规范与完整示例见 [STUDY_PLAN.md](skills/ssr-market-research/references/STUDY_PLAN.md)。

## 环境准备（首次，CLI 用户）

WorkBuddy 内由专家自动执行；手动运行时：

```bash
python -m pip install -r requirements.txt
python -m pip install "git+https://github.com/pymc-labs/semantic-similarity-rating.git"
HF_ENDPOINT=https://hf-mirror.com python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('BAAI/bge-small-zh-v1.5')"
```

Windows PowerShell 用 `$env:HF_ENDPOINT="https://hf-mirror.com"`。默认模型 `BAAI/bge-small-zh-v1.5`，可改。云端 embedding（硅基流动/智谱/阿里云百炼）与镜像细节见
[EMBEDDING_SETUP.md](skills/ssr-market-research/references/EMBEDDING_SETUP.md)。

## 研究档案目录

```text
output/runs/<run_id>/
  00_meta/run.json                 运行参数（含 research_type）
  00_meta/INDEX.md                 人读索引（verify 生成）
  00_meta/manifest.json            文件清单 + sha256（verify 生成）
  01_brief/brief.md                研究简报（归档必填）
  01_brief/plan.json               研究计划契约（Agent 写，归档必填）
  01_brief/plan_check.json         计划自检报告（validate plan --report，归档必填）
  01_brief/questions.json          本次问题清单（归档必填）
  01_brief/guide.json              访谈提纲：topic / 主问 / 追问方向 / 禁区 / 层数上限（对话模式必有）
  01_brief/quota.json              设计配额（可选）
  01_brief/joint_groups.json       联合访谈分组（可选，需要组内协商时）
  02_personas/personas.csv         人设库（复用即复现）
  03_research/research_pack.json   逐人 brief + 片段（可选）
  04_interviews/tasks/*.md         一人一份子代理任务（对话模式下是主持人任务卡）
  04_interviews/results/*.json     子代理原始输出（对话模式不产生）
  04_interviews/transcripts/*.jsonl 逐轮对话记录 <pid>__w<n>.jsonl（对话模式必有，封存时补哈希链）
  04_interviews/dispatch_log.jsonl  扇出回执：每个子代理一行 pid/model_arg/session_id/kind/ts（主代理写，verify 与 manifest.models 对账）
  04_interviews/coverage.json      探测账本：逐 topic 四态 + 拒答 + 逐文件链（对话模式必有）
  04_interviews/prompts.jsonl      每轮完整提示词（可选）
  04_interviews/responses.json     合并回答（response 供评分，qa 为逐题，归档必填）
  04_interviews/qa_matrix.csv      逐题问答矩阵（collect 生成，一题一行，Excel 可开）
  04_interviews/audit.json         汇总体检（归档必填）
  05_scores/scores.json            完整 SSR 结果（归档必填）
  05_scores/summary.json           统计事实：分布/稳定性/置信区间/分群/联合组单列/位移表/资料层（归档必填）
  06_analysis/quality_review.md    质量抽检表（Agent 写，归档必填）
  06_analysis/qualitative.md       定性分析（Agent 写）
  06_analysis/segments.json        任意维度分群（analyze 生成）
  06_analysis/followups.md         追问摘录（可选，6d 追问时）
  07_report/report.md              最终报告（Agent 写，归档必填）
  99_logs/run.log                  操作日志
```

`run_store.py` 的 `REQUIRED` / `OPTIONAL` 是这套目录的唯一事实源。

持久人设库 `personas_lib.jsonl`（跨次调研复用，不进档案）：写人设前先查库，归档前把验证过的人设回流进去——真实语料 → 本次人设 → 检验 → 沉淀。

## 方法铁律

- 不让 AI 直接输出 1–5 分；分数必须来自语义相似度映射。
- 每个量表至少 4 组锚定语句，每组正好 5 句、方向一致。
- 每人至少 2 次独立回答；多轮不能只换措辞（`--strict-diversity` 拦截）。**例外：对话模式 `--dialogue`** 是一人一场逐轮访谈，`--replicates` 会被拒；稳定性改由加人设或分波次（两个 run 目录）解决。
- 一人一个子代理、一个全新上下文；禁止合并多人到同一对话。受控例外只有两个：联合访谈（`tasks/J*.md`，组内协商）与合流后的追问深挖（同一人设另起子代理、只进定性不进评分）。
- 比较版本必须复用同一批人设 CSV、同一套问法、同一份资料、同一评分内核。
- `fallback` 后端只能冒烟，不能进入结论；`--strict` 禁止静默降级。
- 报告不得预测销量/规模/真实付款率，不得把合成引语写成真人证言。

## 已知局限

- 合成受访者不是真人，不能替代真人调研、可用性测试或真实 A/B。
- 锚定语句与 embedding 模型会影响分数；不同模型/锚定之间的分数不可横向比较。
- 无法感知真实预算、渠道、库存、营销曝光和文化语境；高客单、重体验、强本地化产品只能做第一轮筛选。
- 本地 embedding 首次需下载约 90 MB 模型；云端依赖用户 Key 与网络；联网检索依赖搜索可用性。
- 人设与检索结果不会自动回流成人设库：回流由 Agent 在归档前手工执行（追加 `personas_lib.jsonl`），`verify` 只检查报告里有没有写明回流结论；**未回流必须在报告"人设库回流"一节写清原因**（没通过标准／本轮没跑）。

## 文档

- [SKILL.md](skills/ssr-market-research/SKILL.md)：完整工作流与命令
- [Agent MD](agents/ai-consumer-sim-researcher.md)：专家人格、决策边界与交付规范
- [references/](skills/ssr-market-research/references/)：方法、人设、提示词、研究增强、真人验证
- [templates/](skills/ssr-market-research/templates/)：简报、概念卡、人设、报告骨架
- [examples/](skills/ssr-market-research/examples/)：概念测试与定价研究案例（示例，不是唯一用法）

## 许可

本专家包以 **PolyForm Noncommercial License 1.0.0** 发布，全文见 [LICENSE](LICENSE)。

- **免费**：个人学习、研究、教学、测试、业余项目；慈善机构、教育机构、公共研究机构、公共安全与卫生机构、环保组织、政府机构的使用。
- **需要商业授权**：企业内部使用（含内部业务与内部调研）、为客户代做项目、集成进商业产品或服务、SaaS 或托管服务、二次销售、用于获客/定价/营销等经营决策支持。

商业授权联系：**renderong@kmqingduan.cn**

**这不是 OSI 认可的开源许可**——源码公开可读可改，但商业使用需另行付费授权。本专家产出的调研结果是 AI 模拟推断，不构成真实人群证据。

## 致谢与引用

评分内核采用 **Semantic Similarity Rating（SSR）** 思路：先让受访者用自然语言作答，再用 embedding 把回答与
锚定语句做语义相似度匹配，得到 1–5 分的概率分布——而不是让模型直接报分。工程流程参考了公开的
synthetic-user research 实践，并结合中文问卷场景做了适配。

引用本项目：

```bibtex
@misc{sr-research,
  title  = {SR Research (Simulated Respondent Research): simulated-respondent research for WorkBuddy},
  author = {Renderong},
  year   = {2026},
  url    = {https://github.com/Render-ong/SR-Research}
}
```
