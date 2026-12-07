# 专家市场版默认口径

上传 WorkBuddy 市场后，专家按以下策略运行。面向的是**只装了 WorkBuddy、什么都没配的新用户**：打开专家就能开始调研。设置动作由 WorkBuddy 代劳，本文件只记录默认口径。

展示名：**模拟真人调研专家**；花名：**生成式市场调研专家**。（注意字段映射：专家中心卡片的大标题读 plugin.json 的 `profession` 字段，「花名」标签读 `displayName` 字段——与直觉相反，正式名要写进 `profession`。）定位不是"只做市场调研"，而是"用 AI 模拟真人完成任何可判断型调研"。

## 第一原则：零配置，不拿开发环境要求用户

- 绝不假设用户已安装任何 Python 依赖、已下载模型、已持有 API Key。
- 绝不把开发机器上的解释器路径、环境名、缓存位置、本机验证结果讲给用户。
- 首次评分前由专家主动执行三条命令（装依赖、装 SSR 内核、用国内镜像下载默认中文模型），用户只需同意联网。命令见 `references/EMBEDDING_SETUP.md`。
- 用户问起配置时才展开该文件（下载地址、三家云端 API 获取步骤），不要一上来甩一堆配置要求。

## 默认口径

**任何调研都先写一份 `01_brief/plan.json`**（决策句、判据、人群、研究地、回答方式），由专家按 `references/STUDY_PLAN.md` 的示例直接写，不生成草稿脚本；写完立刻跑 `validate.py plan --plan 01_brief/plan.json --report 01_brief/plan_check.json --strict`（此时人设/问题还没写，别带 `--personas` / `--questions`），人设与问题写完后带全参再跑一次覆盖它，把最可能错的两点写进 `self_check.likely_failures`。`plan.json` / `plan_check.json` / `questions.json` 是归档必填，`verify --strict` 会查。快速模式也一样，只是计划可以更短。**这是"问对问题/人/地方/决策类型"的唯一机械保障，不允许跳过。**

0. **调研类型不设限**：先按设计五问（决策 / 角色 / 刺激物 / 量化 / 用途）判断这是什么调研，再从 `references/RESEARCH_PLAYBOOKS.md` 找最接近的示例卡改写。示例库没有的类型，由专家直接写 `questions.json`、用 `--scale custom` 自定义量表、按 `templates/report.md` 自拟章节，**不得因为"不在模板里"而拒绝**。市场调研与定价研究只是案例。
1. **评分**：首次由专家执行环境命令 → `score_ssr.py --text ... --out smoke.json --allow-download` 冒烟 → 正式评分 `--backend local --strict --allow-download`（默认模型 `BAAI/bge-small-zh-v1.5`，可改，零 Key）。`--out` 是必填参数，冒烟也躲不过去。一律带 `--strict`，没有真 SSR 后端时直接失败，不用 fallback 出结论。
2. **联网检索**：默认用 WorkBuddy 内置联网能力逐人检索 → 用该角色口吻写 2–4 句 brief → 写进 research pack → `run_survey.py --research ... --research-strict`。不要求用户准备搜索 API Key。
3. **问法**：由专家按五问写 `questions.json`，通过 `--questions` 传入。省略时脚本只用 6 问示例集；正式研究不得省略。
4. **访谈**：一位受访者一个独立无状态子代理（一人一份 task 文件），子代理只看到自己的人设与资料，写完 `results/<id>.json` 后由 `collect_interviews.py --strict` 汇总。不要求用户准备 LLM API Key。**开跑前必须提示 token 成本**（单人单次约 3k–8k tokens，50 人 × 2 轮约 30–80 万），建议先小样本 + 单轮 + 轻量模型。
   - **回答个性化**：任务文件按规则给出每轮情境示例（今日状态 / 刚发生的小事），要求各轮换时间、金额、场景、开头方式，不复用上一轮整句。不再从固定情境池抽取，也不需要 `--seed`。
   - **带计划跑**：`run_survey.py --plan` 注入判据、七种回答方式倾向（含拒答，仅 `--dialogue` 生效）与联网核实规则；`collect_interviews.py --plan` 出判据覆盖 / 回答方式 / `【核实过】` 来源四分类。允许敷衍与非理性（跟风、喜好、习惯），敷衍者不因字数少被判不合格；声称核实却给不出来源的单列为疑似编造。对话模式（`--dialogue`）另走逐轮主持人任务卡 + transcript 哈希链，见 `SKILL.md` §6e。
5. **存档**：每次调研一个目录 `output/runs/<run_id>/`，由 `run_store.py init` 建立（含 `research_type`）、`run_store.py analyze --dims` 派生统计事实与任意维度分群、`run_store.py verify --strict --zip` 体检打包。人设、每人资料与来源、逐轮访谈原文、评分、分群、定性分析、报告全部在内；报告末尾必须附归档清单。研究简报写入 `01_brief/brief.md`。
6. **分析与报告可变**：分群维度用 `analyze --dims` 指定；定性分析由专家写入 `06_analysis/qualitative.md` 并在报告中内联；报告由专家按 `templates/report.md` 写，章节按决策裁剪。**不要所有调研都输出同一份固定报告。**
7. **不做 connector**：第一版只有 Agent + Skill + 本地脚本。任何 API Key 都由用户自己配置，专家包内不写任何密钥。

## embedding：默认本地零配置，云端为可选

| 路径 | 触发条件 | 用户要做什么 | WorkBuddy 做什么 |
|---|---|---|---|
| 本地模型（默认） | 用户初次使用 | 什么都不用做 | 执行 `references/EMBEDDING_SETUP.md` 的三条命令；评分加 `--allow-download` |
| 云端 API（可选） | 用户主动要、或本地下载不通 | 自己到服务商申请免费 Key，把 Key 发给专家 | 推荐三家、指引注册获取、配好参数后评分 |
| 自带模型（进阶） | 用户已有模型目录 | 给出本地目录 | 用 `--local-model-path` 指向它 |

- **默认模型 `BAAI/bge-small-zh-v1.5`，不用用户指定，且可修改**：`--local-model` / `--local-model-path`。
- 下载地址（Hugging Face 官方 / hf-mirror 国内镜像 / 魔搭 ModelScope）与镜像设置见 `references/EMBEDDING_SETUP.md`。
- 云端三家（均 OpenAI 兼容 `/v1/embeddings`、国内直连、有免费或低门槛额度，以官网为准）：**硅基流动 `BAAI/bge-m3`（首选免费）**、**智谱 `embedding-3`**、**阿里云百炼 `text-embedding-v3`**。注册与 Key 获取步骤见同一文件。Key 由用户自己填，不代填、不写死、不写入文件。
- **WorkBuddy 内置模型不能当 embedding 后端**：它只供专家思考与扮演模拟用户，不向本地脚本提供向量接口。故访谈零 Key、评分靠本地模型或用户自己的 embedding API。

## 运行时硬规则

- `plan.json` 由专家写、`validate.py plan --report` 自检；`plan.json` / `plan_check.json` / `questions.json` 三份缺一，`run_store.py verify --strict` 直接失败；自检 `status=blocked` 同样失败。`validate.py questions --plan` 独立复核判据覆盖，枚举拼错、地点留空、某类人无人命中都属于硬错误。**自检分两遍**：写完计划先只带 `--plan` 跑一遍（人设/问题还没写，带 `--personas` / `--questions` 会因读不到文件报错），人设与问题齐了再带全参跑一遍覆盖 `plan_check.json`。
- 质量抽检表 `06_analysis/quality_review.md` 也是归档必填：条数按**非空回答条数（人数 × 轮次）**的 10% 算、至少 3 条，`verify` 只数第一张表（所以抽检表必须是该文件第一张表）。报告必须写明**人设库回流结论**（已回流/未回流及原因），`verify` 会在报告里搜"回流"。
- 回答按题结构化：子代理输出 `qa[]`（每题 `qid` + `answer`）与整段 `response`（评分只用这段；子代理漏写时脚本按骨架题序代拼）；合流生成 `04_interviews/qa_matrix.csv`（一题一行，UTF-8 BOM，Excel 可开，路径固定，无开关）。报告必须含**附录：问答对照**（人设表 / 提问表 / 逐人问答表），三张表照 CSV 抄、不许手打。`verify` 会查 `qa_matrix.csv` 行数是否等于 `responses.json` 的题数总和（少了/多了/混进 legacy 整段行都拦）、报告是否出现"问答对照"；**只在 `responses.json` 带 `qa[]` 时启用，旧档案自动跳过**。
- `score_ssr.py` 永远带 `--strict`；`fallback` 只能用于流程冒烟测试，不得进入报告结论。
- `run_survey.py` 只有 subagent 一种模式：一人一份任务文件、一人一个独立子代理，子代理之间零共享。
- `collect_interviews.py` 必须带 `--strict`：缺失、空答、纯数字、占位、跨人设雷同都不得进入评分；多轮高度雷同（3-gram ≥75%）至少报警，正式研究建议加 `--strict-diversity`。
- 不允许"所有文件平铺在 `output/`"：一次研究一个档案目录，`verify` 的索引与报告归档章节都指向它。
- research pack 按 `persona_id` 分组；`--research-strict` 在有人缺 brief/片段时直接失败，缺资料的人设不得进入正式研究。
- 逐人查询必须不重复，brief 必须用该角色口吻写；不得给所有人共用同一段摘要。
- 每次报告都输出真人验证清单，并声明合成反馈不等于真人证据。
- 报告必须按决策裁剪，不得把"价格敏感点""购买意向"等市场调研专有章节塞进政策、B2B、体验类报告。
- 政策/公共议题类只能用于内部预演，报告必须写明"不得对外声称代表公众意见"；体验类必须写明"不替代真人可用性测试"。
- 人设里没有某个分群字段时，`analyze` 会跳过该维度并在输出里体现，不得静默编造分组。

## 打包前检查

```bash
python tests/validate_local.py                     # 结构 + 文档标记 + 脱敏 + 示例契约
python tests/validate_local.py --deployed          # 已部署副本是否残留开发目录（可选路径参数）
python -m unittest discover -s tests -p "test_*.py" -v
```

## 发布顺序（顺序错了会白跑）

1. **部署到市场目录**：`~/.workbuddy/plugins/marketplaces/my-experts/plugins/ai-consumer-sim-researcher`。**用解压覆盖，不要用文件夹递归复制**——递归复制会把 `.dev-*`、`__pycache__`、`.screenshots` 一起带进去，而这些不一定被官方打包脚本排除干净：

   ```bash
   # 先清干净旧副本（只删这个专家自己的目录）
   rm -rf ~/.workbuddy/plugins/marketplaces/my-experts/plugins/ai-consumer-sim-researcher
   unzip -q <新 zip> -d ~/.workbuddy/plugins/marketplaces/my-experts/plugins/
   ```

   最小脚本集部署（不打包时的替代做法）也可以用 `rsync --exclude` 显式排除 `.dev-*` / `__pycache__` / `.pytest_cache` / `.screenshots`。

2. **官方校验与注册只能在市场目录里跑**：`validate_expert.py` 认定的"专家目录"是带 `.codebuddy-plugin/plugin.json` 的市场副本；在开发源目录（本仓库根，不带市场父级结构）跑会直接报"不在专家目录下"，这不是 bug。

3. **打包**：`register_expert.py` 要在 `.../my-experts/plugins` 下执行（它只写 marketplace.json 的 name/source/description）。打包用官方 `package_expert.py`，**两个位置参数**：`package_expert.py ai-consumer-sim-researcher <输出目录>`；它**不支持 `--out`**，传了会生成一个叫 `--out` 的垃圾目录。

4. 打完核对 zip：条目数与市场目录一致，且不含 `.dev-*` / `__pycache__` / `*.pyc` / `.pytest_cache`。

开发期资料（旧稿、论文 PDF、历次检查包）留在源目录的隐藏目录里，不进市场目录，也不进 zip。

