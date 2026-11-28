# 示例：产品概念测试（隔音窗）

## 研究问题

同样一批客户，面对两个卖点表达，哪个更容易被接受。

- 对象：昆明自建房业主，临街噪音困扰
- 要比较：概念 A「隔音 90%」vs 概念 B「夜里能睡着」
- 量表：`purchase_intent`（1=肯定不会买，5=肯定会买）
- 人设：`templates/personas.csv`，8 人，每人 2 次回答
- 决策类型：`--research-type concept`（自由标签；`plan.json` 的 `decision.type` 只能写枚举 `value`，写错会被 `invalid_enum` 拦住）

## 概念卡 A

```text
产品/概念：临街隔音窗，主打实验室隔声量 90%
一句话价值主张：用数据证明的隔音效果
价格：800–1500 元/平方米
目标客户：昆明自建房业主
使用场景：卧室临街，夜间车流噪音
核心卖点：隔声量 90%、免费上门测量
可能顾虑：安装漏水、效果达不到预期
竞品参照：本地普通断桥铝窗
```

## 概念卡 B

```text
产品/概念：临街隔音窗，主打“装上后夜里能睡着”
一句话价值主张：解决睡眠困扰，而不是堆参数
价格：800–1500 元/平方米
目标客户：昆明自建房业主
使用场景：卧室临街，夜间车流噪音
核心卖点：睡眠改善、免费上门测量、5 年质保
可能顾虑：效果无法验证、价格偏高
竞品参照：本地普通断桥铝窗
```

## 运行命令

每个概念一个独立档案目录，人设 / 计划 / 问题 / research pack 复用同一份（概念对比必须同人设、同资料、同问法）。

```bash
S=skills/ssr-market-research/scripts
BASE=output/runs/20261127-concept
A="$BASE/A"

# 0) 建档案 A（概念卡与研究简报可直接从模板复制进来，人设用 templates/personas.csv）
python $S/run_store.py init --run-dir "$A" --name "概念A-参数型" \
  --research-type concept --scale purchase_intent \
  --price "800–1500 元/平方米" --replicates 2 \
  --brief skills/ssr-market-research/templates/concept_card.md \
  --personas skills/ssr-market-research/templates/personas.csv
```

接着由 Agent 在 `$A/01_brief/` 写四份文件：`brief.md`（改自复制过来的概念卡）、`plan.json`（计划契约）、`questions.json`（问法，结构见 `references/STUDY_PLAN.md` 的「题怎么挂到判据上」，每条挂一个 `criterion`）、`quota.json`（配额）。`plan.json` 的完整示例见 `references/STUDY_PLAN.md`。

```bash
# 1) 先只自检计划本体（此时 questions/personas 还没齐，别带那两个参数）
python $S/validate.py plan --plan "$A/01_brief/plan.json" \
  --report "$A/01_brief/plan_check.json" --strict

# 2) 问题、人设、配额都写完后，带全参再跑一次（覆盖上一步的 plan_check.json）
python $S/validate.py plan --plan "$A/01_brief/plan.json" \
  --personas "$A/02_personas/personas.csv" \
  --questions "$A/01_brief/questions.json" \
  --report "$A/01_brief/plan_check.json" --strict
python $S/validate.py questions --questions "$A/01_brief/questions.json" \
  --plan "$A/01_brief/plan.json" --strict
python $S/validate.py quota --personas "$A/02_personas/personas.csv" \
  --quota "$A/01_brief/quota.json" --report "$A/01_brief/quota_report.json" --strict

# 3) 逐人检索结果写成一份 research pack，落在 03_research/
#    Agent 按 references/PROMPT_TEMPLATES.md §7 检索并用该角色口吻写 2–4 句 brief，
#    结构见 templates/research_pack.example.json
#    路径：$A/03_research/research_pack.json

# 4) 一人一份独立访谈任务（计划、问题、资料全部注入）
python $S/run_survey.py \
  --brief "$A/01_brief/brief.md" --personas "$A/02_personas/personas.csv" \
  --plan "$A/01_brief/plan.json" \
  --questions "$A/01_brief/questions.json" \
  --price "800–1500 元/平方米" --scale purchase_intent --replicates 2 \
  --research "$A/03_research/research_pack.json" --research-strict \
  --tasks-dir "$A/04_interviews" \
  --out "$A/04_interviews/responses.json" --prompts-out "$A/04_interviews/prompts.jsonl"

# 5) 一人一个子代理：读 tasks/<id>.md → 写 results/<id>.json；然后汇总体检
python $S/collect_interviews.py \
  --responses "$A/04_interviews/responses.json" \
  --results-dir "$A/04_interviews/results" \
  --plan "$A/01_brief/plan.json" \
  --audit-out "$A/04_interviews/audit.json" --strict --strict-diversity

# 6) 评分
python $S/score_ssr.py \
  --responses "$A/04_interviews/responses.json" --scale purchase_intent \
  --out "$A/05_scores/scores.json" --backend local --strict --allow-download

# 7) 统计事实 → 抽检 → 定性 → 报告 → 校验
python $S/run_store.py analyze --run-dir "$A" --dims archetype,income,role --bootstrap 200
#    Agent 抽检 3+ 条回答写 06_analysis/quality_review.md
#    Agent 读 summary.json + responses.json 写 06_analysis/qualitative.md
#    Agent 按 templates/report.md 写 07_report/report.md（含"人设库回流"一节 +
#    "附录：问答对照"三张表，表从 04_interviews/qa_matrix.csv 抄，不手打）
python $S/run_store.py verify --run-dir "$A" --strict
```

一人一子代理会按人数线性放大 token 消耗；先用 8 人 + `--replicates 1` 跑通流程，再放大到正式样本。

概念 B 重复上述步骤（`B="$BASE/B"`，概念卡换成 B、`--name` 换成"睡眠型概念B"）。**对比由 Agent 写**：读 A、B 的 `05_scores/summary.json` 与访谈原文，输出 `$BASE/comparison.md`；不需要额外脚本。写"差异明显"前先看两组 `ci95` 是否重叠（`references/RESEARCH_PLAYBOOKS.md` §5.1）。

> 两次必须用**同一批人设、同一份 plan.json、同一套问题、同一份 research pack、同一个 embedding 模型**；换任何一项，差异就不再来自概念本身。

## 如何解读

- 只看相对排序，不看绝对分数代表销量。
- 档位抄 `summary.json` 的 `overall.verdict`，不按平均分自己重算。
- 检查“稳定性”一节：组内标准差大的人设，其反馈不要当成稳定结论。
- 把分群偏好与真实客户结构对照：如果 AI 偏好的人群根本不是你的客户，结论无效。
- 真人验证：找 10–15 位（快速）或 30–50 位（稳妥）临街自建房业主，用同样概念卡和问法复测。
