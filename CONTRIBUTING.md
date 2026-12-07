# 贡献指南 · Contributing

Thanks for wanting to improve SR Research (Simulated Respondent Research). This project is **source-available under a noncommercial
license** and is also offered commercially — so contribution licensing matters here. Please read
[贡献许可](#贡献许可--contributor-license-grant) before opening a PR.

- 提交前请先开 Issue 说明动机（小改动可以直接 PR）。
- `main` 分支受保护：不能直接 push，必须通过 PR，CI 全绿 + 1 次 review 才能合并。
- 讨论请用中文或英文，代码注释与文档用中文（对外 README 保持中英双语同步）。
- **动手前先读 [`AGENTS.md`](AGENTS.md)**：它定了「什么交给 Agent、什么写成脚本」的判断标准，以及四条不可削减项。违反它的 PR 会被要求重做。

---

## 可以贡献什么

| 类型 | 说明 |
|---|---|
| Bug 修复 | 有复现步骤最好；能顺带补一个失败转通过的测试最受欢迎 |
| 方法与文档 | `skills/ssr-market-research/references/` 下的方法论、提示词模板、报告骨架 |
| 新量表 / 新锚定 | `score_ssr.py` 内置量表是产品能力，新增需说明适用场景与锚定构造方式 |
| 平台适配 | 其他 embedding 后端、其他调研类型的工作流 |
| 翻译 | 英文文档与中文文档要同步，不接受只改一边 |

**不建议**：重构整套脚本接口（会破坏已归档调研的可复现性）、把判断类工作塞进脚本（本项目原则是脚本只做确定性计算，判断交给 agent）、引入重量级依赖。

## 开发环境

```bash
git clone https://github.com/Render-ong/SR-Research.git
cd SR-Research
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt
```

跑测试（**不需要**第三方包，纯标准库即可，约 50 秒）：

```bash
python -m unittest discover -s tests -p "test_*.py" -v
python tests/validate_local.py
```

`requirements.txt` 里的 embedding 相关依赖只有在你真的跑评分时才需要；没有本地模型时相关用例会自动 skip。

## 提交前自检清单

- [ ] `python -m unittest discover -s tests -p "test_*.py"` 全绿（新增行为要有对应测试）
- [ ] `python tests/validate_local.py` 通过（它会查 frontmatter YAML、头像 512×512、断链、机器路径泄漏）
- [ ] 改动涉及专家包结构时，`python tests/validate_local.py --deployed` 也通过
- [ ] 没有提交 `.dev-only/`、`.dev-archive/`、`output/`、`runs/`、`*.zip`、API Key、真实受访者数据
- [ ] 改了口径（比如校验阈值、归档必填项）就同步文档：`README.md`、`SKILL.md`、`references/`、`agents/*.md`
- [ ] 版本号与 `CHANGELOG` 类说明（若你改的是行为，请在 PR 描述里写清影响面）

> 仓库里有一条历史教训：`SKILL.md` 的 frontmatter 描述里出现未加引号的 `": "`，YAML 解析失败，整个专家包被判资产无效。
> `validate_local.py` 现在会拦住它，别绕过。

## 分支与 PR 流程

```bash
git checkout -b fix/qa-matrix-row-count
# 改代码 + 补测试
git commit -m "fix(collect): qa_matrix 行数按题数总和校验"
git push origin fix/qa-matrix-row-count
```

1. 从 `main` 开分支，名字用 `fix/` `feat/` `docs/` 前缀。
2. PR 描述写清楚：**问题是什么、改了什么、怎么验证的**（贴测试输出最好）。
3. 等 CI（`.github/workflows/ci.yml`）变绿。
4. 一次 review 通过后由维护者 squash 合并。

提交信息用 Conventional Commits：`feat(scope):`、`fix(scope):`、`docs:`、`refactor(scope):`、`test:`、`chore:`。
scope 用 `run_survey` / `collect` / `score` / `store` / `validate` / `readme` 这类模块名。

## 贡献许可 · Contributor License Grant

本项目以 [PolyForm Noncommercial 1.0.0](LICENSE) 发布，同时由版权方提供**商业授权**。为了让这两条路径都合法，
你提交贡献即表示同意以下条款（inbound = outbound + 商业再许可）：

1. 你确认该贡献由你原创，或你已获得足够权利提交它，且不侵犯第三方权利。
2. 你授予版权方（Renderong）一项**永久的、全球范围的、非独占的、免版税的、不可撤销的**许可，
   允许其使用、复制、修改、分发你的贡献，**并可将你的贡献以包括商业许可在内的任何条款再许可**。
3. 你保留自己贡献的著作权；该贡献同时按本项目当前许可证向公众提供。
4. 你理解贡献会被公开记录（Git 历史、PR、issue），请勿在贡献中放入个人隐私或商业机密。

如果你代表公司贡献，请确保你有权代表该公司做出上述授权。不同意上述条款的改动，请不要提交 PR
（可以只开 Issue 描述需求，由维护者实现）。

## 行为准则 · Code of Conduct

- 对事不对人。技术分歧用证据说话（复现步骤、测试结果、文档条款）。
- 不欢迎：人身攻击、歧视性言论、未经允许公开他人隐私、把合成调研结果冒充真人证据。
- 维护者有权关闭不符合上述要求的 issue / PR，并说明理由。

## 安全问题

请**不要**在公开 issue 里贴漏洞细节或密钥，走 [SECURITY.md](SECURITY.md) 的私下渠道。
