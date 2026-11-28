# 公开发布手册 · Publishing to GitHub

目标：把 `ssr-researcher` 从私有开发仓库变成**可被外部检索、可被他人提交、但主线受保护**的公开仓库，
并让 GitHub 的访客能一键跳到 WorkBuddy 里试用专家。

仓库：`https://github.com/Render-ong/ssr-researcher`（当前为 **private**）
本手册分两部分：**A. 仓库侧已完成的准备**、**B. 需要你在 GitHub 上点的操作**。

---

## A. 已在仓库侧完成

| 项 | 状态 | 说明 |
|---|---|---|
| 历史清理 | 已重建为单提交 | 旧历史里的 `.dev-archive/`、`.dev-only/`（决策日志、对话摘要、本机绝对路径）不再存在于公开历史 |
| 敏感信息 | 已处理 | `plugin.json` 的 author 邮箱改为 GitHub noreply；全库无硬编码密钥 |
| `.gitignore` | 已补强 | 运行档案、密钥、虚拟环境、系统垃圾文件 |
| README | 已重写 | 中英双语，顶部工作流图 + 差异化对比 + 引流入口 + 许可边界 |
| 贡献流程 | 已补 | `CONTRIBUTING.md`（含贡献许可条款）、PR 模板、Issue 表单、`SECURITY.md` |
| CI | 已补 | `.github/workflows/ci.yml`，Python 3.10/3.12 跑 64 项测试 + 包结构校验，零第三方依赖 |

> 为什么必须清历史：Git 历史是公开且可克隆的。工作树里删掉的文件，在旧 commit 里依然能被 `git log -p` 翻出来。
> 这类"删了但没删干净"是公开仓库最常见的事故。

---

## B. 需要你操作（按顺序）

### B1. 推送到远程（重建后的历史需要强推）

```bash
cd /path/to/ssr-researcher      # 你的本地克隆目录
git push --force-with-lease origin main
git push origin --tags
```

私有仓库、无 fork、无协作者时强推是安全的。推送后确认远程提交数：

```bash
git rev-list --count origin/main    # 期望 1~2，而不是 8
```

### B2. 切换到公开

Web：**Settings → General → 拉到最底部 Danger Zone → Change repository visibility → Make public**
（需要输入仓库名确认）

命令行（需先安装 `gh` 并 `gh auth login`）：

```bash
gh repo edit Render-ong/ssr-researcher --visibility public --accept-visibility-change-consequences
```

公开后立刻检查 `https://github.com/Render-ong/ssr-researcher/commits/main` 的历史是否只剩下预期提交。

### B3. 填仓库元数据（直接决定能不能被搜到）

```bash
gh repo edit Render-ong/ssr-researcher \
  --description "Simulated-respondent research for WorkBuddy: one isolated agent per persona, real web research, Semantic Similarity Rating instead of LLM-guessed scores." \
  --homepage "https://www.workbuddy.cn/share/asset?shareCode=bH0DnmEEzNBWLDUXeRE0wn&sig=71YweYU5bavthnnG" \
  --add-topic workbuddy,synthetic-users,synthetic-data,market-research,persona-simulation,survey-research,llm-agents,ssr,semantic-similarity-rating,consumer-research,product-research,chinese
```

**About 区的 Homepage 就是引流位**：它会显示在仓库右上角，点进去直达专家页。
Description 里带上 `WorkBuddy` 与 `Semantic Similarity Rating`，这两个词是搜索入口。

### B4. 开 CI（第一次推上去才会有 workflow）

Web：**Actions 标签页 → I understand my workflows, go ahead and enable them**
然后点进 `CI` 手动 `Run workflow` 跑一次，确认绿。

> 分支保护要求"必须先通过某检查"，而检查只有在跑过一次之后才会出现在下拉列表里。**先跑 CI，再配保护**，否则选不到。

### B5. 保护 main，并允许他人提交

推荐用 **Rulesets**（新界面，比经典的 Branch protection rule 更清晰）：

Web：**Settings → Rules → Rulesets → New branch ruleset**

| 配置项 | 值 | 作用 |
|---|---|---|
| Enforcement status | **Active** | 生效 |
| Target branches | Add target → **Include default branch** | 管住 `main` |
| Restrict deletions | ✅ | 防误删主分支 |
| Block force pushes | ✅ | 防改写公开历史 |
| Require a pull request before merging | ✅ | **其他人只能提 PR，不能直接推** |
| → Required approvals | **1** | 有人看过才合 |
| → Dismiss stale approvals | ✅ | 新提交后旧批准失效 |
| → Require review from Code Owners | 可选 | 有 `CODEOWNERS` 时启用 |
| Require status checks to pass | ✅ | 选 `tests (py3.10)` 与 `tests (py3.12)` |
| → Require branches to be up to date | ✅ | 避免"绿着过期" |
| Require conversation resolution | ✅ | 未回复的 review 评论不能合 |
| **Bypass list** | 只留 **Repository admin** | 你自己仍可应急直推；其他人都走 PR |

命令行等价（GitHub REST 的 classic protection；若你已经建了 Ruleset 就不必执行）：

```bash
cat > /tmp/protection.json <<'JSON'
{
  "required_status_checks": {
    "strict": true,
    "contexts": ["tests (py3.10)", "tests (py3.12)"]
  },
  "enforce_admins": false,
  "required_pull_request_reviews": {
    "required_approving_review_count": 1,
    "dismiss_stale_reviews": true,
    "require_code_owner_reviews": false
  },
  "restrictions": null,
  "required_conversation_resolution": true,
  "allow_force_pushes": false,
  "allow_deletions": false
}
JSON

gh api -X PUT repos/Render-ong/ssr-researcher/branches/main/protection \
  --input /tmp/protection.json
```

`enforce_admins: false` 是有意的：公开仓库的 owner 需要一条应急通道（比如 CI 坏了要紧急修文档）。
如果你希望连自己也不能直推，把它改成 `true`，但记得先确认 CI 稳定。

**允许他人提交还需要确认这几项**（Settings → General）：

- ✅ Issues（截图里的 Features 区）
- ✅ Discussions（可选，但公开仓库有它更容易沉淀问答）
- ✅ Allow forking（公开仓库默认开启）
- ✅ Pull requests → **Allow edits by maintainers**（方便你直接改贡献者分支上的小问题）
- ⬜ Projects / Wiki 按需

### B6. 第一个 Release（顺带把专家包挂上去）

```bash
git tag -a v1.2.5 -m "v1.2.5: public release"
git push origin v1.2.5
```

Web：**Releases → Draft a new release → 选 v1.2.5 → 上传 `ai-consumer-sim-researcher.zip` → Publish**

Release 附件是**免克隆安装入口**：访客下载 zip → WorkBuddy 里导入专家包，不用碰命令行。
Release notes 里放一句试用链接，这是第二条引流路径。

### B7. 社交预览图

**Settings → General → Social preview → Upload an image**（1280×640）。
可以直接用 `avatars/expert.png` 占位，或者做一张带标题的横幅。这是链接被分享到微信/X 时的缩略图，
直接影响点击率。

---

## 引流清单（四条路径，都指向同一个链接）

| 位置 | 内容 | 谁看得到 |
|---|---|---|
| README 顶部按钮 | `▶ Try the expert in WorkBuddy` | 所有打开仓库的人 |
| 右侧 About → Homepage | 专家页链接 | 搜索结果页、仓库卡片 |
| Release notes | 试用链接 + zip 附件 | 订阅 release 的人 |
| Issue 表单 config | 「在 WorkBuddy 里直接试用」入口 | 想提问的人（先体验再提问，问题质量更高） |

**注意签名链接的有效期**：`?shareCode=...&sig=...` 是带签名的地址，签名可能过期。
README 里已经在按钮下方写了兜底文案（链接失效就到 WorkBuddy 搜索「模拟真人调研专家」）。
如果你在后台能拿到**不带签名的固定地址**，把 README、`plugin.json` 的 homepage、About 区三处一起换掉，更稳。

---

## 公开后自检（五分钟）

```bash
# 1. 匿名可见？应返回 200 且 private=false
curl -s https://api.github.com/repos/Render-ong/ssr-researcher | head -20

# 2. 历史干净？只应有预期提交
git log --oneline origin/main

# 3. 历史里没有任何开发目录
git log --all --pretty=format: --name-only | sort -u | grep -E "^\.dev-(only|archive)/" && echo "还有残留！" || echo "干净"

# 4. 能克隆（用临时目录，模拟外部访客）
git clone --depth 1 https://github.com/Render-ong/ssr-researcher.git /tmp/visitor-check && ls /tmp/visitor-check
```

再做三件手工确认：

1. 用**未登录的浏览器**（或无痕窗口）打开仓库，确认 About 区的链接可点、README 图片能加载。
2. 用另一个 GitHub 账号（或让朋友）提一个测试 PR，确认：不能直接 push 到 main、CI 会自动跑、合并按钮是灰的。
3. 在 GitHub 搜索 `workbuddy synthetic users`，看能不能搜到仓库（topic 与 description 的可见效果，索引有延迟，通常几小时）。

---

## 常见坑

- **强推后本地与远程分叉**：其他人（或你在别的机器上）已有的克隆会报 `non-fast-forward`，需要重新 clone。
  公开前处理掉最省事。
- **LICENSE 显示"View license"**：PolyForm 不是 OSI 许可，GitHub 的识别器不一定给出 SPDX 名称。
  这不影响使用，README 里已明确写清"不是 OSI 开源"，避免被误解为 MIT/Apache。
- **Actions 默认关闭**：私有仓库转公开后，workflow 需要手动启用一次。
- **主题词滥用**：topics 限 20 个，别塞不相关的热词，容易被降权。
- **不要公开运行档案**：`output/runs/` 里有受访者原始回答，属于你的客户数据。`.gitignore` 已挡住，别手工 `git add -f`。
