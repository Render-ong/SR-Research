# 研究计划：把"问对"变成一份能被检查的契约

这一步在写人设之前做。`plan.json` 不是给人看的文档，是给后面每一步读的契约：

- `validate.py plan` 检查它自己有没有漏洞；
- `run_survey.py --plan` 把判据和回答方式注入每个人的任务文件；
- `collect_interviews.py --plan` 核对回答有没有真谈到判据、有没有写核实来源。

计划写了却没人执行，比不写更糟——它只是制造了严谨的假象。所以这一层只有一条规则：**能被机械核对的，交给 `validate.py`；需要判断的，由你自己在 `self_check` 里写清楚。**

## 两套"类型"词汇别混：`decision.type` 是枚举，`--research-type` 是自由标签

| 你在做什么 | `run_store.py init --research-type`（自由标签，随便写） | `plan.json` 的 `decision.type`（**枚举，拼错直接被拦**） |
|---|---|---|
| 概念 / 卖点 / 文案选哪个 | `concept` | `value`（比价值主张）或 `message`（比表达） |
| 定价 / 价格带 / 承受上限 | `pricing` | `price` |
| 政策稿 / 内部方案 | `policy` | `policy` |
| 使用体验 / 可用性 | `experience` | `experience` |
| B2B 采购决策 | `b2b` | `b2b` |
| 其他 / 说不清 | 任意 | `general` |

合法枚举只有 7 个：`price` / `value` / `message` / `policy` / `b2b` / `experience` / `general`。`--research-type` 只写进 `00_meta/run.json` 当标签，**不参与任何校验**，所以写 `concept`、`pricing` 都没问题；但 `decision.type` 写 `concept` 或 `pricing` 会报 `invalid_enum` 被拦——这两套词不是同一套。

`decision.type` 还会影响检查项：`price` 若判据里找不到"参照/上限/替代/放弃"这类词，会出 `price_criteria_missing_anchors` 警告；`price`、`policy`、`b2b` 三类关掉联网核实会出 `facts_not_checked` 警告（这三类不联网核实基本等于瞎猜）。都是警告不是错误，但要在报告限制里交代为什么留着。

## 一份示例（大理旅居月租）

看结构，不要照抄内容。换一个调研对象，就换掉所有名词和数字。

```json
{
  "decision": {
    "question": "要不要把现在的合租换成大理整租一居、3800 元/月？",
    "type": "price",
    "unit": "individual",
    "who_decides": "本人",
    "who_pays": "本人",
    "trigger": "现有租约到期",
    "alternatives": ["继续合租", "换更远的单间"],
    "criteria": [
      {"id":"c1","label":"现状成本","question":"你现在每月住这块花多少？","terms":["房租","每月","合租"],"test":"能说出现有月支出","why":"没有现状就没有参照"},
      {"id":"c2","label":"参照价","question":"同样的钱还能租到什么？","terms":["参照","比","同样"],"test":"能给出至少一个对比对象","why":"价格判断需要参照"},
      {"id":"c3","label":"支付上限","question":"最多能承受每月多少？","terms":["上限","最多","月"],"test":"能说出具体上限","why":"确定价格天花板"},
      {"id":"c4","label":"放弃条件","question":"贵到什么程度就不做了？","terms":["放弃","不做","拒绝"],"test":"能说出放弃条件","why":"避免样本偏正面"}
    ],
    "not_to_conclude": ["不能预测成交率", "不能代表未覆盖人群"]
  },
  "place": {
    "mode": "bounded",
    "site": "大理",
    "aliases": ["大理市"],
    "dependency": ["房租", "气候", "通勤"]
  },
  "people": {
    "population": "在大理旅居 1-12 个月、自己付房租的外地人",
    "mobility": "temporary",
    "n_target": 12,
    "must_include": ["旅居"],
    "must_exclude": ["本地常住"],
    "segments": [
      {"id":"s1","label":"远程工作者","share":0.5,"min_n":5,"match_terms":["远程","在家办公"],"why":"收入来源在外地","recruit":"旅居社群","screen":["住多久","谁出钱"]},
      {"id":"s2","label":"间隔期旅居","share":0.5,"min_n":5,"match_terms":["间隔","gap","休息"],"why":"预算结构不同","recruit":"青旅前台","screen":["住多久","谁出钱"]}
    ]
  },
  "answers": {
    "modes": {"deliberate":0.55,"affective":0.12,"herd":0.1,"habit":0.08,"constrained":0.05,"perfunctory":0.04,"refusing":0.06},
    "web_check": true,
    "allow_non_rational": true
  },
  "self_check": {
    "likely_failures": ["旅居人群未必愿意透露真实预算", "远程工作者的收入可能在样本里偏高"]
  }
}
```

## 你只需要推导四件事

不要背字段表。每写一份计划，问自己四个问题，答案落到对应位置：

1. **问对问题** → `decision`：这次到底定什么？哪 3–5 条判据算答到了？其中必须有一条问**放弃条件**。别问"复购率""转化率"这类受访者不可能知道的指标。
2. **问对人** → `people.population` + `segments`：谁必须在场、每类为什么不能少、现实中从哪找到、用什么问题筛出真人。
3. **问对地方** → `place`：结论依赖这个地方吗？依赖就写 `bounded` + 具体地名 + 依赖项；不依赖写 `independent`。迁移人群没研究地是硬错误。
4. **问对决策类型** → `decision.type` + `unit`：是定价、概念、文案、流程、政策还是采购？一个人拍板，还是一家人/一个组织协商？类型错了，整个访谈会用错推理方式。枚举值写错（如 `prcie`、`bnoundd`）会被 `invalid_enum` 直接拦住——因为拼错的值原本会静默退化成"无类型/不限地点"，绕过全部相关检查。合法值：`type` = price/value/message/policy/b2b/experience/general；`unit` = individual/couple/household/organization/community；`place.mode` = bounded/independent；`mobility` = none/migrant/temporary/seasonal。

写完再攻击自己一遍：`self_check.likely_failures` 里至少写两条"这份研究最可能错在哪"。脚本查不到这个，只有你能查。

## 判据怎么写才有用

一条判据 = 一句可回答的问题 + 几个`terms` + 一句`test`。

- `question`：受访者能经历、能回忆的事，不是内部指标。
- `terms`：这期材料里才会出现的词。`collect_interviews` 靠它在回答里找"有没有真的谈到这条"——写"怎么""什么"这种通用词等于没写。
- `test`：出现什么才算答到。一句话即可，例如"能说出一个参照价和一个上限"。

判据也要被问到。`validate.py plan --questions questions.json` 会检查每条判据至少有一题能命中它的 `terms`；一条都没问到，直接拦住。

## 题怎么挂到判据上（questions.json）

问题清单是对象数组，`qid` 是逐题回答、问答矩阵、报告附录提问表三处的唯一连接键：

```json
{"questions": [
  {"qid": "q1", "text": "听到这个价格，你第一反应是什么？", "criterion": "c1"},
  {"text": "这个数和你的预算差多少？", "criterion": "c2"},
  "什么情况下你会当场放弃？"
]}
```

- `qid` 可以省略：按题序自动补 `q1..qN`；显式写就要唯一，重复的会被自动改名（`q1` → `q1-2`），改名后报告里的题号也跟着变。
- 题号只用字母、数字、`_`、`-`，最长 12 字符（中文题号会被清洗掉）；`[q1]` 这样的写法会被规范成 `q1`。
- `criterion` 填 plan.json 里的判据 `id`，只用于"提问表 → 对应判据"这一列和一条 warning；填错不阻断，但附录那一列会是空的。
- 题面字段可以是纯字符串，也可以是 `{"text": ...}`；写成 `{"question": ...}` 也能读，但**空题面会被跳过并让后面的题号顺移**，脚本会警告你。

## 回答方式与联网：不是所有人都认真算账

`answers.modes` 是七种倾向的占比（认真算账 / 凭感觉 / 跟风 / 习惯 / 受限 / 敷衍 / 拒答）。`run_survey.py --plan` 按人设 id 稳定分配，同一个人全程同一种倾向，可复现。这是倾向不是剧本：任务文件里写明"情境明显不同就按情境走"。敷衍者最低字数降到 120，不算"没算账"，抽检时别因为他写得少就判不合格。

**拒答（`refusing`）是第七种，它测试的是负面能力**：这个人会推掉个别话题（收入明细、家里矛盾、被坑的经历），直说「这个我不想细说，换个话题」。两件事要分开看：

- **占比不能高**：> 20% 时 `validate.py plan` 报 `too_much_refusing`。拒答是"这个人不提供数据"，分母还在、可用回答少了一块，和敷衍同一类风险。
- **上限是 2 个 topic**（`REFUSAL_CAP`）：一个人把整场推光等于零数据。这个数字只写进主持人任务卡与审计，**不写进受访者的提示**——把可数的配额告诉受访者，它会每轮附一句「本场拒答计数：1/2」，回答就变成对自己配合度的汇报。
- **人少也保得住**：`n ≥ 7` 时七种各至少 1 人；`4 ≤ n < 7` 时至少保 `refusing` 与 `perfunctory` 各 1 人（其余按最大余数补），否则 6 人一场永远测不到拒答。
- **记账**：拒答进 `coverage` 的 `refused` 四态与 `refusal_turns`，**不进 `qa_matrix` 的"未答"**——拒答不是缺失。超上限的人记在 `audit.coverage.refusal_over_cap`。
- **只在 `--dialogue` 下成立**：拒答要有一行能标 `"refused": true`，只有逐轮 transcript 有。问卷与联合访谈一次答完，那句拒答会被当成普通短答进 `response`、进评分，账本里查不到——所以这两种模式把拒答份额并回认真算账，输出里报 `refusing_downgraded: true`。要测拒答，用对话模式跑。


`web_check: true` 时，任务文件给每个子代理一段联网规则：最多查 3 次，只查会改变判断的事实；每轮末尾写一行 `【核实过】事实｜来源 域名`，或者诚实地写 `未查到` / `未联网`。`collect_interviews --plan` 把结果分四类统计，**声称核实却给不出来源的单独列出**。

## 怎么跑

```bash
S=skills/ssr-market-research/scripts

# 1) 你（WorkBuddy 的 Agent）按上面的示例直接写 01_brief/plan.json，然后自检计划本体。
#    此时人设与问题还没写，别带 --personas / --questions（脚本读不到文件会直接报错）。
#    --report 产出的 plan_check.json 是归档必填文件，别省
python $S/validate.py plan --plan 01_brief/plan.json \
  --report 01_brief/plan_check.json --strict

# 2) 问法设计完、人设写完后，带全参再跑一次同一个关卡（覆盖上一步的 plan_check.json）：
#    这一遍才查判据覆盖、分段是否真有人、配额偏差
python $S/validate.py plan --plan 01_brief/plan.json \
  --personas 02_personas/personas.csv --questions 01_brief/questions.json \
  --report 01_brief/plan_check.json --strict
python $S/validate.py questions --questions 01_brief/questions.json \
  --plan 01_brief/plan.json --strict
python $S/validate.py quota --personas 02_personas/personas.csv \
  --quota 01_brief/quota.json --report 01_brief/quota_report.json --strict

# 3) 访谈与合流时把计划带上
python $S/run_survey.py --brief ... --personas ... --plan 01_brief/plan.json \
  --questions 01_brief/questions.json --tasks-dir ... --out ...
python $S/collect_interviews.py --responses ... --results-dir ... \
  --plan 01_brief/plan.json --audit-out ... --strict
```

`quota.json` 也由你直接写，只要一份最小示例就够（维度名 = 人设列名，取值写成百分比）：
```json
{
  "tolerance": 0.1,
  "source": "国家统计局 2025 城镇居民年龄结构（示例：网上查到后标注来源）",
  "dimensions": {
    "archetype": {"field": "archetype", "distribution": {"远程工作者": 0.5, "间隔期旅居": 0.5}},
    "age": {"field": "age", "distribution": {"18-29": 0.45, "30-44": 0.4, "45+": 0.15}}
  }
}
```

`distribution` 尽量填**真实人群结构**（普查、行业报告、平台公开统计），并把依据写进 `source`——这样偏差校验才是"是否符合真实人群"，而不是"是否符合我们自己拍脑袋的比例"。拿不到真实结构时就写设计配额并在 `source` 注明"设计配额"，报告限制里说明。
配额漂移只出警告，`--strict` 不会因此退出 2——要不要补人由你判断，并在报告限制里说明。

## 边界

`validate.py` 只做机械检查：字符串、比例、词覆盖。它判断不了"这条判据是否真的支撑那个决定""这个收入在这座城市是否合理"。错误码（`no_decision_question`、`criterion_unasked`、`segment_uncovered`、`site_mismatch` 等）必须先改；警告要么改，要么在报告的限制说明里写清为什么保留。

`errors` 会拦住写入（`--strict` 退出 2），`warnings` 不会。这不是可以忽视警告——是提醒你判断该不该改。
