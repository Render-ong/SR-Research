# Embedding 模型配置指南（面向新用户）

本文件供专家在对话中引用，也供用户自行查阅。目标：**用户只装了 WorkBuddy、打开本专家，不需要懂 Python、不需要提前下载模型、不需要准备任何 Key，就能跑出一份真正的 SSR 调研报告。**

---

## 一、先说结论：三条路，按这个顺序自动选

| 顺序 | 路径 | 用户要做什么 | WorkBuddy 要做什么 |
|---|---|---|---|
| ① 默认 | **本地模型**（零配置） | 什么都不用做 | 首次自动准备依赖、下载默认模型，之后离线运行 |
| ② 可选 | **云端 embedding API** | 自己申请一个免费 Key，把 Key 发给专家 | 帮用户从下面三家选一家、指引获取、配好参数 |
| ③ 进阶 | **用户自带模型** | 给出本地模型目录 | 用 `--local-model-path` 指向它 |

专家在第一次评分前，按下面的流程自动判断，不要一上来就问用户"你有 Key 吗 / 你下好模型了吗"。

---

## 二、WorkBuddy 自带的模型能不能直接用？（如实说明）

**不能作为 embedding 后端直接使用。**

- WorkBuddy 内置的大模型是**对话/生成模型**，供专家自己思考、写文案、扮演模拟用户；它不向专家包里的本地 Python 脚本暴露一个 `/v1/embeddings` 数值向量接口。
- WorkBuddy 的"免密钥大模型调用"（云服务）是**给网站 / 小程序接后端用的**，需要用户自己开通云开发、创建应用、按量计费，不适用于本地评分脚本，也不该要求市场调研用户去开通。
- 所以：**访谈环节用 WorkBuddy 自身 LLM（零 Key），评分环节用本地模型或用户自己的 embedding API。** 这两件事分开，不要混淆。

结论：本专家自带一条完全离线、零 Key 的本地路径，这就是默认路径 ①。

---

## 三、路径 ①：本地模型（默认，零配置）

### 默认模型

| 项 | 值 |
|---|---|
| 默认模型 | `BAAI/bge-small-zh-v1.5`（中文、512 维、约 90 MB） |
| 是否需用户指定 | **不需要**，脚本已内置默认值 |
| 是否可修改 | **可以**。用 `--local-model <模型名>` 换其它 sentence-transformers 模型，或 `--local-model-path <本地目录>` 指向已下载好的目录 |
| 运行方式 | 首次联网下载，之后完全离线、不消耗任何额度 |

### 下载地址（给用户看，或由 WorkBuddy 自动下载）

| 用途 | 地址 |
|---|---|
| Hugging Face 官方 | `https://huggingface.co/BAAI/bge-small-zh-v1.5` |
| 国内镜像（推荐，通常可直接访问） | `https://hf-mirror.com/BAAI/bge-small-zh-v1.5` |
| 魔搭 ModelScope | `https://www.modelscope.cn/models/AI-ModelScope/bge-small-zh-v1.5` |
| 镜像环境变量 | `HF_ENDPOINT=https://hf-mirror.com` |

**首选做法：由 WorkBuddy 自己执行安装与下载，不要让用户手动下载。** 三条命令（用户只需确认"允许联网安装/下载"）：

```bash
python -m pip install -r requirements.txt
python -m pip install "git+https://github.com/pymc-labs/semantic-similarity-rating.git"
HF_ENDPOINT=https://hf-mirror.com python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('BAAI/bge-small-zh-v1.5')"
```

- Windows PowerShell 用 `$env:HF_ENDPOINT="https://hf-mirror.com"` 代替前缀。
- 装完先跑一条冒烟：`score_ssr.py --text "我想买" --backend local --allow-download --out <临时路径>`；能出分就说明环境可用。
- 若网络确实不通，再给用户上面的下载地址，让其手动下载后用 `--local-model-path` 指定目录。

### 评分命令

```bash
python skills/ssr-market-research/scripts/score_ssr.py \
  --responses $RUN/04_interviews/responses.json --scale purchase_intent \
  --out $RUN/05_scores/scores.json --backend local --strict --allow-download --show-trace
```

- `--allow-download` 表示"缓存里没有就下载"，这是**由专家主动加的**，等于替用户完成下载；未加时严格离线、不偷偷联网。
- 换模型：`--local-model <名字>`；指定目录：`--local-model-path <目录>`。

---

## 四、路径 ②：云端 embedding API（用户可选）

当用户想要更快的速度、不想下载模型，或本地网络访问不了模型站点时，用这条。**WorkBuddy 负责推荐三家、指引用户去注册获取 Key、并配好参数；Key 由用户自己申请和填写，专家不代填、不写死任何密钥。**

三家都提供 **OpenAI 兼容的 `/v1/embeddings` 接口**，可直接被本专家的 `--backend openai` 使用；都支持国内直连，且都有免费或低门槛额度（以各家官网当时的价格页为准）。

### ① 硅基流动 SiliconFlow（首选推荐：中文好、免费额度、国内直连）

| 项 | 值 |
|---|---|
| 注册 / 获取 Key | `https://cloud.siliconflow.cn` → 注册登录 → 完成实名认证 → 「API 密钥」页新建密钥 |
| 接口地址 | `https://api.siliconflow.cn/v1/embeddings` |
| 模型名 | `BAAI/bge-m3`（免费向量模型，中英文均佳） |
| 注意 | 价格页标注「免费」的模型才免费；带 `Pro/` 前缀的是收费版；免费模型有速率限制，需实名认证 |

```bash
python skills/ssr-market-research/scripts/score_ssr.py --responses $RUN/04_interviews/responses.json \
  --out $RUN/05_scores/scores.json --backend openai --strict \
  --embedding-api-url "https://api.siliconflow.cn/v1/embeddings" \
  --embedding-api-key "用户给的Key" --embedding-model "BAAI/bge-m3"
```

### ② 智谱 AI 开放平台（bigmodel）

| 项 | 值 |
|---|---|
| 注册 / 获取 Key | `https://open.bigmodel.cn` → 注册登录 → 「API Keys」管理页创建 |
| 接口地址 | `https://open.bigmodel.cn/api/paas/v4/embeddings` |
| 模型名 | `embedding-3`（或 `embedding-2`） |
| 注意 | 提供 OpenAI 兼容接口；`embedding-3` 默认 2048 维、维度可选，按官网计费/免费额度为准 |

```bash
python skills/ssr-market-research/scripts/score_ssr.py --responses $RUN/04_interviews/responses.json \
  --out $RUN/05_scores/scores.json --backend openai --strict \
  --embedding-api-url "https://open.bigmodel.cn/api/paas/v4/embeddings" \
  --embedding-api-key "用户给的Key" --embedding-model "embedding-3"
```

### ③ 阿里云百炼 DashScope

| 项 | 值 |
|---|---|
| 注册 / 获取 Key | 阿里云百炼控制台 → 「API-Key 管理」创建（即 `DASHSCOPE_API_KEY`） |
| 接口地址（华北2/北京，OpenAI 兼容模式） | `https://dashscope.aliyuncs.com/compatible-mode/v1/embeddings` |
| 模型名 | `text-embedding-v3` |
| 注意 | 不同地域的兼容模式地址可能不同；以控制台给出的为准；有免费额度，按官网为准 |

```bash
python skills/ssr-market-research/scripts/score_ssr.py --responses $RUN/04_interviews/responses.json \
  --out $RUN/05_scores/scores.json --backend openai --strict \
  --embedding-api-url "https://dashscope.aliyuncs.com/compatible-mode/v1/embeddings" \
  --embedding-api-key "用户给的Key" --embedding-model "text-embedding-v3"
```

> 也可用环境变量统一配置：`SSR_EMBEDDING_API_KEY` / `SSR_EMBEDDING_MODEL` / `OPENAI_EMBEDDINGS_URL`。三种写法效果相同，专家按用户方便的方式选一种即可。

### 申请 Key 的通用指引（专家照着引导用户）

1. 打开上表对应官网，用手机号注册登录；
2. 完成实名认证（国内平台通常必需）；
3. 进入「API 密钥 / API-Key 管理」页，点「新建密钥」；
4. **创建后立即复制保存**——多数平台只完整显示一次；
5. 把 Key 发给专家（建议用完即删，不要发到公开场合）；
6. 专家用上面的命令评分，不把 Key 写进任何文件。

安全提醒：免费档的数据可能被服务商用于模型改进，敏感/未公开的产品资料不要通过免费云端通道发送；这种情况改用本地路径 ①。

---

## 五、常见坑

- **不要假设用户已有环境**：陌生用户装好 WorkBuddy 后，Python 依赖与模型默认都没有。先执行第三节的三条命令并跑一条冒烟，再决定走哪条路。
- **国内访问 Hugging Face 常超时**：下载命令已默认设置 `HF_ENDPOINT=https://hf-mirror.com`；若仍失败，改用路径 ② 云端 API，或按第三节的下载地址手动下载后指定目录。
- **评分内核不在 PyPI**：`semantic-similarity-rating` 需从 GitHub 源码安装，手动安装命令见 `requirements.txt`。
- **不同 embedding 模型的分数不可横向比较**：换模型后，概念 A/B 必须用同一模型重跑；`summary.json` 里记录 `embedding_model`，对比前先核对一致。
- **`--strict` 必须一直带着**：任何真 SSR 后端都不可用时直接失败，绝不静默降级到词典近似。
