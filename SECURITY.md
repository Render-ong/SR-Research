# 安全策略 · Security Policy

## 报告漏洞

**不要**在公开 issue / PR / 讨论里披露安全细节。请走私下渠道：

- 首选：GitHub → **Security** 标签页 → **Report a vulnerability**（Private vulnerability reporting）
- 备用：邮件 `renderong@kmqingduan.cn`，主题前缀 `[SECURITY] ssr-researcher`

请尽量包含：受影响的脚本与版本、复现步骤、影响面（例如能否读取本地文件、能否把密钥写进档案）、
以及你建议的修复方向。我们会在 **72 小时内**确认收到，并在修复发布后于 release notes 里致谢（除非你要求匿名）。

## 支持范围

| 版本 | 是否接收安全修复 |
|---|---|
| 最新 release（当前 1.2.x） | ✅ |
| 更早版本 | ❌ 请先升级 |

## 本项目的安全边界（设计如此，不是漏洞）

理解这些可以减少误报：

- **脚本只读写你显式传入的路径**（`--out`、`--responses`、`--run-dir` 等），不会扫描家目录或联网上传档案。
- **联网只发生在两处**：`score_ssr.py` 调你配置的 embedding 接口；agent 的逐人检索走宿主（WorkBuddy）的搜索能力。
- **密钥只从参数或环境变量读取**（`--embedding-api-key`、`OPENAI_API_KEY`、`SSR_EMBEDDING_API_KEY`），
  不落盘、不写入 `manifest.json`、不写进报告。**请不要把密钥写进 `plan.json`、`brief.md` 或人设文件**——那些会进归档。
- **档案里会有受访者原始回答与检索留痕**：如果你用真实客户资料做访谈，`output/runs/` 属于敏感数据，
  不要提交到仓库，分享档案前先脱敏。
- **`fallback` 评分后端只用于冒烟**，它不产生可用的 SSR 分数；不要把它当作"轻量版"上线。

## 供应链

- 依赖仅 `numpy` / `polars` / `sentence-transformers` / `semantic-similarity-rating`（后两者只在真实评分时需要），
  外加测试用的标准库。没有 postinstall 脚本，没有自动更新机制。
- 五个脚本均为纯 Python 标准库实现（延迟导入可选依赖），你可以直接审计每一条命令。
