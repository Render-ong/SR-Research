# 公开发布手册 · Publishing to GitHub

目标：把 `SR-Research` 从私有开发仓库变成**可被外部检索、可被他人提交、但主线受保护**的公开仓库，
并让 GitHub 的访客能一键跳到 WorkBuddy 里试用专家。

仓库：`https://github.com/Render-ong/SR-Research`（原名 `ssr-researcher`）
本手册分两部分：**A. 仓库侧已完成的准备**、**B. 需要你在 GitHub 上点的操作**。

> 本机**没有安装 `gh` CLI**，下面每一步都写成点击路径，不需要命令行。
> 括号里的命令只给以后装了 `gh` 的环境参考。

---

## A. 已在仓库侧完成

| 项 | 状态 | 说明 |
|---|---|---|
| 历史清理 | 已重建为单提交 | 旧历史里的 `.dev-archive/`、`.dev-only/`（决策日志、对话摘要、本机绝对路径）不再存在于公开历史 |
| 旧标签 | 已删除 | 远程只剩 `v1.2.5`，旧版本标签会把旧历史重新暴露出来 |
| 敏感信息 | 已处理 | `plugin.json` 的 author 邮箱改为 GitHub noreply；全库无硬编码密钥 |
| 仓库改名 | 已改引用 | 介绍文档与链接改为 `SR-Research`（Simulated Respondent Research）；专家包内的名称不改 |
| `.gitignore` | 已补强 | 运行档案、密钥、虚拟环境、系统垃圾文件 |
| README | 已重写 | 中英双语，顶部工作流图 + 差异化对比 + 引流入口 + 许可边界 |
| 贡献流程 | 已补 | `CONTRIBUTING.md`（含贡献许可条款）、PR 模板、Issue 表单、`SECURITY.md` |
| CI | 已补 | `.github/workflows/ci.yml`，Python 3.10/3.12 跑 64 项测试 + 包结构校验，零第三方依赖 |

> 为什么必须清历史：Git 历史是公开且可克隆的。工作树里删掉的文件，在旧 commit 里依然能被 `git log -p` 翻出来。
> 这类"删了但没删干净"是公开仓库最常见的事故。

---

## B. 需要你操作（按顺序）

### B0. 改仓库名（先做，后面所有链接都依赖它）

**Settings → General → 最上方 Repository name → 输入 `SR-Research` → 点右边的 Rename**

三个注意：

1. **大小写会保留**。GitHub 只是把名字的每个字都做大小写不敏感比较，显示与 URL 用你写的 `SR-Research`。
2. **旧地址会自动 301 跳到新地址**。`github.com/Render-ong/ssr-researcher` 依旧能打开、能 clone，所以别处已经发出去的链接不会断（前提是没人再新建一个叫 `ssr-researcher` 的仓库把你的名字占回去）。
3. **改完要更新本地 remote**，否则本地还推旧名（能推，但日志与徽章会不一致）：

```bash
git remote set-url origin https://github.com/Render-ong/SR-Research.git
git remote -v
```

改名不影响 Issues、Actions 历史、Stars、Topics、Release，只改地址。

### B1. 推送到远程（重建后的历史需要强推）

```bash
cd /path/to/SR-Research      # 你的本地克隆目录
git push --force-with-lease origin main
git push origin v1.2.5
```

私有仓库、无 fork、无协作者时强推是安全的。推送后确认远程提交数：

```bash
git rev-list --count origin/main    # 期望 1~2，而不是 8
```

### B2. 切换到公开

Web：**Settings → General → 拉到最底部 Danger Zone → Change repository visibility → Make public**
（需要输入仓库名确认）

公开后立刻检查 `https://github.com/Render-ong/SR-Research/commits/main` 的历史是否只剩下预期提交。

### B3. 填元数据（决定能不能被搜到）—— 网页操作，2 分钟

Description / Website / Topics 三个东西在**同一个弹窗**里，别到处找：

1. 打开仓库首页 `https://github.com/Render-ong/SR-Research`
2. 右侧 **About** 标题右边的**齿轮图标 ⚙**（鼠标移上去才明显）→ 弹出 `Edit repository details`
3. **Description** 粘贴（英文命中搜索关键词，155 字符，未超 350 上限）：

```
Simulated Respondent Research for WorkBuddy: one isolated agent per persona, real web research, Semantic Similarity Rating instead of LLM-guessed scores.
```

4. **Website** 粘贴引流链接（这就是 About 区右上角那个可点的 Homepage）：

```
https://www.workbuddy.cn/share/asset?shareCode=bH0DnmEEzNBWLDUXeRE0wn&sig=71YweYU5bavthnnG
```

5. **Topics** 一个一个加：在输入框里敲 `workbuddy` → **回车确认** → 再敲下一个。共 12 个：

```
workbuddy
synthetic-users
synthetic-data
market-research
persona-simulation
survey-research
llm-agents
ssr
semantic-similarity-rating
consumer-research
product-research
chinese
```

6. 点 **Save changes**。回到首页确认 About 区出现描述、链接和 12 个 topic 标签。

Topics 的规则（踩过就知道）：只能小写字母/数字/连字符、单个 ≤50 字符、整仓最多 20 个。
**别为了搜索量塞无关热词**，主题词与内容不匹配会被降权。

> 有 `gh` 的环境可以一条命令搞定（本机没装，仅备忘）：
> ```bash
> gh repo edit Render-ong/SR-Research \
>   --description "Simulated Respondent Research for WorkBuddy: ..." \
>   --homepage "https://www.workbuddy.cn/share/asset?..." \
>   --add-topic workbuddy,synthetic-users,...
> ```

### B4. 启用 Actions —— 网页操作，1 分钟

私有仓库转公开后，workflow 是**关闭**状态，不点一次永远不会跑。

1. 打开仓库顶部的 **Actions** 标签
2. 顶部会出现一条横幅：`Workflows aren't being run on this repository`，右边按钮 **I understand my workflows, go ahead and enable them** → 点它
   （如果没看到横幅，说明已启用，直接下一步）
3. 左侧列表点 **CI** → 页面右侧有蓝色下拉 **Run workflow** → 分支选 `main` → 绿色 **Run workflow**
4. 刷新几秒，出现一条运行记录；点进去能看到两个 job：`tests (py3.10)`、`tests (py3.12)`，各约 30–60 秒
5. 两个都变绿 ✅ 才算过；点 **Summary** 里能看到 146 tests OK + 包校验输出

**为什么必须先手动跑一次**：B5 的分支保护要让"必须通过 CI"生效，需要在 status checks 下拉里勾选检查名，
而下拉只列出**曾经跑过至少一次**的检查。仓库刚公开、还没跑过时，下拉是空的，你会以为功能坏了。

如果 Actions 页面提示不能运行（企业策略/额度），去 **Settings → Actions → General**，把
`Allow all actions and reusable workflows` 选上再重试。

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
| Require status checks to pass | ✅ | 选 `tests (py3.10)` 与 `tests (py3.12)`（先做完 B4 才有得选） |
| → Require branches to be up to date | ✅ | 避免"绿着过期" |
| Require conversation resolution | ✅ | 未回复的 review 评论不能合 |
| **Bypass list** | 只留 **Repository admin** | 你自己仍可应急直推；其他人都走 PR |

`enforce_admins: false` 是有意的：公开仓库的 owner 需要一条应急通道（比如 CI 坏了要紧急修文档）。
如果你希望连自己也不能直推，把 admin 从 bypass 列表里去掉，但记得先确认 CI 稳定。

**允许他人提交还需要确认这几项**（Settings → General，Features 区逐个打勾）：

- ✅ Issues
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
如果你在后台能拿到**不带签名的固定地址**，把 README、About 区两处一起换掉，更稳。

---

## 公开后自检（五分钟）

```bash
# 1. 匿名可见？应返回 200 且 private=false
curl -s https://api.github.com/repos/Render-ong/SR-Research | head -20

# 2. 历史干净？只应有预期提交
git log --oneline origin/main

# 3. 历史里没有任何开发目录
git log --all --pretty=format: --name-only | sort -u | grep -E "^\.dev-(only|archive)/" && echo "还有残留！" || echo "干净"

# 4. 能克隆（用临时目录，模拟外部访客）
git clone --depth 1 https://github.com/Render-ong/SR-Research.git /tmp/visitor-check && ls /tmp/visitor-check
```

再做三件手工确认：

1. 用**未登录的浏览器**（或无痕窗口）打开仓库，确认 About 区的链接可点、README 图片能加载。
2. 用另一个 GitHub 账号（或让朋友）提一个测试 PR，确认：不能直接 push 到 main、CI 会自动跑、合并按钮是灰的。
3. 在 GitHub 搜索 `workbuddy synthetic users`，看能不能搜到仓库（topic 与 description 的可见效果，索引有延迟，通常几小时）。

---

## 常见坑

- **改名后旧链接还在用**：这是 GitHub 的 301 重定向在起作用，正常。只有当你以后新建一个叫 `ssr-researcher`
  的仓库时，这个重定向才会被顶掉、旧链接开始指向新仓库——所以别用旧名建新仓库。
- **强推后本地与远程分叉**：其他人（或你在别的机器上）已有的克隆会报 `non-fast-forward`，需要重新 clone。
  公开前处理掉最省事。
- **LICENSE 显示"View license"**：PolyForm 不是 OSI 许可，GitHub 的识别器不一定给出 SPDX 名称。
  这不影响使用，README 里已明确写清"不是 OSI 开源"，避免被误解为 MIT/Apache。
- **Actions 默认关闭**：私有仓库转公开后，workflow 需要手动启用一次，见 B4。不跑第一次，分支保护里选不到检查。
- **主题词滥用**：topics 限 20 个，别塞不相关热词，容易被降权。
- **不要公开运行档案**：`output/runs/` 里有受访者原始回答，属于你的客户数据。`.gitignore` 已挡住，别手工 `git add -f`。
