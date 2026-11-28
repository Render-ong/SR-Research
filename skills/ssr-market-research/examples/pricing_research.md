# 示例：定价研究（三档价格）

## 研究问题

同一个隔音窗方案，在 800 / 1200 / 1500 元每平方米三档下，哪一档开始明显劝退？结论只用来判断"哪档不成立"，不能直接定最终价。

- 量表：`pricing`（1=贵得无法接受，5=非常划算）
- 决策类型：`price`
- 人设：同一批 20–30 人，三档都跑同一批人设
- 每人 2 次回答

> 单价必须和真实报价同一量纲。把元/平方米写成元/件，或把 19/49/99 元的小商品价套到门窗上，价格锚点会整体错位，结论直接作废。

## 运行命令

每档价格一个独立档案目录，人设 / 计划 / 问题 / 研究资料全档复用（价格对比必须同人设、同资料、同问法、同模型）。

```bash
S=skills/ssr-market-research/scripts
BASE=output/runs/20261127-pricing
SHARED=$BASE/_shared                              # 三档共用的计划/问法/配额/资料
PERSONAS=output/personas_30.csv                   # 同一批人设，先一次性写好
PLAN=$SHARED/plan.json
```

计划、问题、配额、研究资料**只写一次**，放在 `$SHARED` 下，三档都指向它：

```bash
# Agent 写：$SHARED/plan.json          决策句 + 判据 + 人群 + 研究地 + 回答方式（示例见 references/STUDY_PLAN.md）
# Agent 写：$SHARED/questions.json     价格阶梯问法（"这个价你会怎么想"而不是"你能接受吗"），结构见 references/STUDY_PLAN.md
# Agent 写：$SHARED/quota.json         维度 = 人设列名，取值写百分比
# Agent 写：$SHARED/research_pack.json 逐人检索结果（结构见 templates/research_pack.example.json）

# 1) 先自检计划本体
python $S/validate.py plan --plan "$PLAN" \
  --report "$SHARED/plan_check.json" --strict

# 2) 问题与人设齐了以后带全参再跑一次，并核对问法与配额
python $S/validate.py plan --plan "$PLAN" --personas "$PERSONAS" \
  --questions "$SHARED/questions.json" --report "$SHARED/plan_check.json" --strict
python $S/validate.py questions --questions "$SHARED/questions.json" --plan "$PLAN" --strict
python $S/validate.py quota --personas "$PERSONAS" --quota "$SHARED/quota.json" \
  --report "$SHARED/quota_report.json" --strict
```

然后逐档跑：

```bash
for price in "800元/平方米" "1200元/平方米" "1500元/平方米"; do
  name=$(echo "$price" | tr -cd '0-9')
  RUN="$BASE/price_${name}"

  # 0) 建档案：复用同一批人设，计划/问题/配额/资料复制进本档
  python $S/run_store.py init --run-dir "$RUN" --name "定价测试-${price}" \
    --research-type price --scale pricing \
    --price "$price" --replicates 2 \
    --brief skills/ssr-market-research/templates/concept_card.md \
    --personas "$PERSONAS"
  cp "$PLAN" "$SHARED/questions.json" "$SHARED/quota.json" \
     "$SHARED/plan_check.json" "$RUN/01_brief/"
  cp "$SHARED/research_pack.json" "$RUN/03_research/"

  # 1) 一人一份访谈任务（计划、问题、资料全部注入）
  python $S/run_survey.py \
    --brief "$RUN/01_brief/brief.md" \
    --personas "$RUN/02_personas/personas.csv" \
    --plan "$RUN/01_brief/plan.json" \
    --questions "$RUN/01_brief/questions.json" \
    --price "$price" --scale pricing --replicates 2 \
    --research "$RUN/03_research/research_pack.json" --research-strict \
    --tasks-dir "$RUN/04_interviews" \
    --out "$RUN/04_interviews/responses.json" \
    --prompts-out "$RUN/04_interviews/prompts.jsonl"

  # 2) 一人一个子代理写 results/<id>.json，然后汇总体检
  python $S/collect_interviews.py \
    --responses "$RUN/04_interviews/responses.json" \
    --results-dir "$RUN/04_interviews/results" \
    --plan "$RUN/01_brief/plan.json" \
    --audit-out "$RUN/04_interviews/audit.json" --strict --strict-diversity

  # 3) 评分
  python $S/score_ssr.py \
    --responses "$RUN/04_interviews/responses.json" --scale pricing \
    --out "$RUN/05_scores/scores.json" --backend local --strict --allow-download

  # 4) 统计事实 → 抽检 → 定性 → 报告 → 校验
  python $S/run_store.py analyze --run-dir "$RUN" --dims income,archetype,role --bootstrap 200
  #    Agent 抽检 3+ 条回答写 06_analysis/quality_review.md
  #    Agent 读 summary.json + responses.json 写 06_analysis/qualitative.md
  #    Agent 按 templates/report.md 写 07_report/report.md（含"人设库回流"一节 +
#    "附录：问答对照"三张表，表从 04_interviews/qa_matrix.csv 抄，不手打）
  python $S/run_store.py verify --run-dir "$RUN" --strict
done
```

**对比由 Agent 写**：读三档的 `05_scores/summary.json`（尤其 `segments.income`）与访谈原文，输出 `$BASE/price_comparison.md`；不需要额外对比脚本。相邻两档是否"差异明显"按 `references/RESEARCH_PLAYBOOKS.md` §5.1 的阈值判断（`ci95` 不重叠才可写）。定价的价值判断链（竞品价 → 价值点 → 愿意付的上限）见同文件 §1.2。

**成本提醒**：3 档 × 30 人 × 2 轮 = 180 个子代理，token 消耗很大。价格阶梯这种多档扫描建议先 **15 人 + `--replicates 1`** 找出"大概从哪一档开始崩"，再对最关键的 1–2 档用正式样本复测。每档必须复用同一份 research pack 与同一份 plan，否则差异来自资料或问法，而不是价格。

## 如何解读

- 看均值下滑从哪一档开始，以及哪个收入组的下滑幅度最大。
- 看“价格敏感点”里是否出现“超预算”“不值”“压力大”等具体表述。
- 不要用这个结果直接定最终价；它只能告诉你哪档明显不成立。
- 档位抄 `summary.json` 的 `overall.verdict`，不要按平均分自己重算。
- 真人验证：找有预算决策权的人做价格阶梯测试，确认 AI 判断的方向。
