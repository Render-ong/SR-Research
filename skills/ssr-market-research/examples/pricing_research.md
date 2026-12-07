# 示例：定价研究（三档价格）

## 研究问题

同一个隔音窗方案，在 800 / 1200 / 1500 元每平方米三档下，哪一档开始明显劝退？结论只用来判断"哪档不成立"，不能直接定最终价。

- 量表：`pricing`（默认锚定就是 `templates/anchors/pricing-v2.json` 的五组，1=完全不能接受，5=完全能接受；锚定句**不含价格/品牌词**）
- 决策类型：`price`
- 人设：同一批 20–30 人，三档都跑同一批人设
- 每人 2 次回答
- **一档 = 一个 run = 一个 study 里的 stimulus**（绝不把三档塞进同一轮）

> 单价必须和真实报价同一量纲。把元/平方米写成元/件，或把 19/49/99 元的小商品价套到门窗上，价格锚点会整体错位，结论直接作废。

## 运行命令

每档价格一个独立档案目录，人设 / 计划 / 问题 / 研究资料全档复用（价格对比必须同人设、同资料、同问法、同模型）。

```bash
S=skills/ssr-market-research/scripts
STUDY=output/studies/20261127-pricing
BASE=$STUDY/runs
SHARED=$STUDY/_shared                              # 三档共用的计划/问法/配额/资料
PERSONAS=output/personas_30.csv                   # 同一批人设，先一次性写好
PLAN=$SHARED/plan.json

python $S/run_store.py study init --study-dir "$STUDY" --study-id 20261127-pricing
# 尺子先用默认的 pricing（= pricing-v2 五组）跑一次体检，确认没人改过锚定句
python $S/validate.py anchors \
  --file skills/ssr-market-research/templates/anchors/pricing-v2.json --strict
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
  #    --anchor-set-id 是给 study check 看的：三档必须写同一个值，否则合并统计不成立
  python $S/run_store.py init --run-dir "$RUN" --name "定价测试-${price}" \
    --research-type price --scale pricing \
    --price "$price" --replicates 2 \
    --anchor-set-id builtin-pricing-v2 \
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

  # 3) 评分（默认 pricing 尺子已不含价格词；自己改过锚定才需要 --scale custom）
  python $S/score_ssr.py \
    --responses "$RUN/04_interviews/responses.json" \
    --scale pricing \
    --out "$RUN/05_scores/scores.json" --backend local --strict --allow-download

  # 4) 统计事实 → 抽检 → 定性 → 报告 → 校验
  python $S/run_store.py analyze --run-dir "$RUN" --dims income,archetype,role
  #    Agent 抽检 3+ 条回答写 06_analysis/quality_review.md
  #    Agent 读 summary.json + responses.json 写 06_analysis/qualitative.md
  #    Agent 按 templates/report.md 写 07_report/report.md（含"人设库回流"一节 +
#    "附录：问答对照"三张表，表从 04_interviews/qa_matrix.csv 抄，不手打）
  python $S/run_store.py verify --run-dir "$RUN" --strict
done

# 5) 三档一起算：前提一致性 → 跨方案统计 → 排名闸门
python $S/run_store.py study check --study-dir "$STUDY" --strict
python $S/compare_stimuli.py --study-dir "$STUDY"
```

**对比由脚本算，不由 Agent 拍。** 上面第二步在 `study.json` 的 `stimuli` 里写清三个 `run_dir`（`study check` 会比对人设/问题/量表/锚定的 sha256，改一个人设就阻断），`compare.json` 给出每档 `mean / ci95 / n_eff / mdd / p_rank1` 与三态 `gate`。**`gate.status = no_ranking` 时不许写"哪档更好"**，只能写"同档 / 本次无法区分"——三档的极差常常小于 `mdd`，这正是定价题最容易造假的地方。相邻档是否"差异明显"仍按 `references/RESEARCH_PLAYBOOKS.md` §5.1 判断。

有真人价格阶梯数据时补一步校准（没有就写"未校准"）：

```bash
python $S/calibrate.py --synthetic "$STUDY/08_compare/compare.json" \
  --real "$STUDY/00_baseline/real.json" \
  --out "$STUDY/09_calibration/calibration.json"
```

**成本提醒**：3 档 × 30 人 × 2 轮 = 180 个子代理，token 消耗很大。价格阶梯这种多档扫描建议先 **15 人 + `--replicates 1`** 找出"大概从哪一档开始崩"，再对最关键的 1–2 档用正式样本复测。每档必须复用同一份 research pack 与同一份 plan，否则差异来自资料或问法，而不是价格。

## 如何解读

- 看均值下滑从哪一档开始，**先看 `compare.json` 的 `gate` 允不允许排**，再看 `segments.income`。
- 看“价格敏感点”里是否出现“超预算”“不值”“压力大”等具体表述。
- 不要用这个结果直接定最终价；它只能告诉你哪档明显不成立，**也不给绝对价点**。
- 档位抄 `summary.json` 的 `overall.verdict`，不要按平均分自己重算。
- 真人验证：找有预算决策权的人做价格阶梯测试，确认 AI 判断的方向。
