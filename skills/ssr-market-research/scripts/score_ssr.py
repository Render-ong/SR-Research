#!/usr/bin/env python3
"""Score synthetic consumer free-text responses with Semantic Similarity Rating.

Research-grade backends all use the semantic similarity rating formula:
embeddings -> (1+cosine)/2 -> subtract row minimum -> normalise -> average
across reference statement sets. Pre-computed embeddings are fed into
``ResponseRater`` in *embedding mode* so no default MiniLM model is downloaded.

Backends
--------
local     : local sentence-transformers model, resolved from the Hugging Face
            cache. Default BAAI/bge-small-zh-v1.5 (Chinese, fully offline).
openai    : OpenAI-compatible /v1/embeddings API. Default
            text-embedding-3-small.
official  : ResponseRater text mode (needs all-MiniLM-L6-v2 download).
fallback  : lexical approximation, for pipeline smoke tests ONLY. NOT SSR.
auto      : local -> openai -> official -> fallback, with explicit warnings.

Use --strict to abort instead of silently producing fallback numbers.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

LIKERT = [1, 2, 3, 4, 5]

DEFAULT_LOCAL_MODEL = "BAAI/bge-small-zh-v1.5"
DEFAULT_API_EMBEDDING_MODEL = "text-embedding-3-small"
DEFAULT_OFFICIAL_MODEL = "all-MiniLM-L6-v2"

PURCHASE_INTENT_SETS: Dict[str, List[str]] = {
    "buy_intent": [
        "我肯定不会买这个产品",
        "我大概不会买这个产品",
        "我可能会也可能不会买这个产品",
        "我大概会买这个产品",
        "我肯定会买这个产品",
    ],
    "interest": [
        "我完全没有购买兴趣",
        "我有一点购买兴趣",
        "我有中等程度的购买兴趣",
        "我很有购买兴趣",
        "我有极其强烈的购买兴趣",
    ],
    "appeal_as_intent": [
        "这个产品对我完全没有吸引力",
        "这个产品对我的吸引力很有限",
        "这个产品对我有一些吸引力",
        "这个产品对我相当有吸引力",
        "这个产品对我非常有吸引力",
    ],
    "consideration": [
        "我没有任何考虑购买它的理由",
        "我只会在极少情况下考虑购买它",
        "如果条件合适我会考虑购买它",
        "如果需要这类产品我大概率会购买它",
        "我会主动寻找并购买它",
    ],
    "likelihood": [
        "我几乎不可能购买它",
        "我购买它的可能性很低",
        "我说不准会不会购买它",
        "我购买它的可能性较高",
        "我几乎一定会购买它",
    ],
    "decision": [
        "我不会买",
        "我偏向不买",
        "我还不确定",
        "我偏向购买",
        "我一定会买",
    ],
}

APPEAL_SETS: Dict[str, List[str]] = {
    "appeal_direct": ["完全不吸引我", "不太吸引我", "感觉一般", "比较吸引我", "非常吸引我"],
    "like": ["我一点都不喜欢", "我有点喜欢", "我感觉一般", "我相当喜欢", "我非常喜欢"],
    "attraction": ["这对我来说毫无吸引力", "吸引力有限", "有一定吸引力", "相当有吸引力", "极具吸引力"],
    "attention": ["我不会想多看一眼", "偶尔会留意一下", "会把它放在备选里", "会主动去了解", "会立刻想拥有"],
}

# 定价尺子：锚定句里**不得出现**被测物。v1 的五句全是「贵/价格/划算/预算」，
# 与回答共享主题词，余弦里有一部分在测「有没有聊到钱」而不是「接不接受」。
# v2 把价格语义从尺子拿掉，价格只出现在被测的方案文本里；五组同向（接不接受）。
PRICING_SETS: Dict[str, List[str]] = {
    "acceptance": ["我完全不能接受这个条件", "我大概不会接受这个条件",
                   "我说不好能不能接受这个条件", "我大概能接受这个条件",
                   "我很乐意接受这个条件"],
    "fairness": ["这对我是明显不公平的", "这对我是有点不公平的",
                 "这对我也就算个公道", "这对我是比较公道的", "这对我是非常公道的"],
    "willingness": ["我不会为它掏这笔钱", "我大概不会为它掏这笔钱",
                    "我要再想一想才能决定", "我愿意为它掏这笔钱",
                    "我会毫不犹豫掏这笔钱"],
    "choice_stance": ["我会直接放弃这个选项", "我倾向于放弃这个选项", "我拿不定主意",
                      "我倾向于选这个选项", "我会直接选这个选项"],
    "recommendation": ["我会劝别人别选它", "我不会主动提起它", "别人问起我会如实说",
                       "我会向别人推荐它", "我会主动向别人推荐它"],
}

# v1 只为一件事存在：复现 2026-12 之前的老档案（那些 scores.json 就是用这套尺子
# 算出来的）。`validate.py anchors` 会把它判死，这是对的——不要在新研究里用它。
PRICING_V1_SETS: Dict[str, List[str]] = {
    "value_for_money": ["贵得无法接受", "明显偏贵", "价格还算合理", "比较划算", "非常划算"],
    "acceptance": ["这个价格我绝不会考虑", "这个价格我大概不会考虑", "这个价格我可以考虑", "这个价格我大概率会接受", "这个价格我很乐意接受"],
    "budget_fit": ["远超我的预算", "略超我的预算", "在我的预算之内", "低于我的预算预期", "远低于我的预算预期"],
    "worth": ["完全不值这个价", "价值明显低于价格", "价值和价格基本相当", "价值明显高于价格", "物超所值"],
}

RELEVANCE_SETS: Dict[str, List[str]] = {
    "relevance": ["跟我完全无关", "跟我关系很小", "跟我有一些关系", "跟我关系很大", "跟我极其相关"],
    "usage": ["我完全用不上", "我很少用得上", "我可能会用得上", "我经常用得上", "我离不开它"],
    "problem_fit": ["这解决不了我的任何问题", "能解决我一小部分问题", "能解决我一部分问题", "能解决我大部分问题", "完全击中我的痛点"],
    "need": ["我没有任何相关需求", "我有轻微相关需求", "我有一般相关需求", "我有强烈相关需求", "我有迫切相关需求"],
}

ATTITUDE_SETS: Dict[str, List[str]] = {
    "overall": ["我非常反感这个方案", "我有点不太接受", "我态度中立", "我比较认可", "我非常认可"],
    "impression": ["印象很差", "印象偏负面", "没什么特别印象", "印象不错", "印象非常好"],
    "willingness": ["我完全不想参与", "我不太想参与", "我可以试试看", "我愿意参与", "我很想参与"],
    "support": ["我明确反对", "我偏向反对", "我不置可否", "我偏向支持", "我明确支持"],
}

TRUST_SETS: Dict[str, List[str]] = {
    "credibility": ["我完全不信", "我不太信", "我将信将疑", "我比较信", "我完全相信"],
    "honesty": ["我觉得在骗人", "我觉得有夸大", "我说不准", "我觉得基本实在", "我觉得非常实在"],
    "reliability": ["我绝不敢依赖它", "我不太敢依赖", "有一定把握", "我比较放心", "我完全放心"],
    "evidence": ["拿不出任何可信证据", "证据很弱", "证据一般", "证据比较充分", "证据非常扎实"],
}

CLARITY_SETS: Dict[str, List[str]] = {
    "comprehension": ["完全看不懂", "大部分没看懂", "看懂一半", "基本看懂了", "完全看懂了"],
    "next_step": ["完全不知道要我做什么", "不太清楚下一步", "大概知道但不确认", "清楚下一步", "非常清楚"],
    "wording": ["表述很绕", "表述有点含糊", "表述一般", "表述比较清楚", "表述非常清楚"],
    "effort": ["要费很大劲才能理解", "要仔细看才懂", "看一遍基本能懂", "很容易理解", "一眼就懂"],
}

AGREEMENT_SETS: Dict[str, List[str]] = {
    "agree": ["我完全不同意", "我偏向不同意", "我部分同意", "我基本同意", "我完全同意"],
    "accept": ["我绝对不能接受", "我不太能接受", "我可以勉强接受", "我基本能接受", "我完全能接受"],
    "fairness": ["非常不公平", "有点不公平", "还算公平", "比较公平", "非常公平"],
    "reasonableness": ["完全不合理", "不太合理", "有一定道理", "比较合理", "非常合理"],
}

SCALES: Dict[str, Dict[str, Any]] = {
    "purchase_intent": {"label": "1=肯定不会买，5=肯定会买", "sets": PURCHASE_INTENT_SETS},
    "appeal": {"label": "1=完全没有吸引力，5=非常有吸引力", "sets": APPEAL_SETS},
    "pricing": {"label": "1=完全不能接受，5=完全能接受",
                "sets": PRICING_SETS,
                # 内容变了，id 必须跟着变：否则老档案（v1）与新档案（v2）共用
                # 一个 id，study check 会把两把尺子当成同一把。
                "anchor_set_id": "builtin-pricing-v2"},
    "pricing-v1": {"label": "1=贵得无法接受，5=非常划算（已弃用，仅用于复现旧档案）",
                   "sets": PRICING_V1_SETS,
                   "anchor_set_id": "builtin-pricing-v1"},
    "relevance": {"label": "1=完全不相关，5=极其相关", "sets": RELEVANCE_SETS},
    "attitude": {"label": "1=完全负面/反对，5=完全正面/支持", "sets": ATTITUDE_SETS},
    "trust": {"label": "1=完全不信，5=完全相信", "sets": TRUST_SETS},
    "clarity": {"label": "1=完全看不懂，5=一眼就懂", "sets": CLARITY_SETS},
    "agreement": {"label": "1=完全不同意/不能接受，5=完全同意/能接受", "sets": AGREEMENT_SETS},
}

POSITIVE_TERMS = [
    "会买", "购买", "想买", "想试", "感兴趣", "值得", "不错", "喜欢",
    "考虑", "尝试", "可以", "合适", "划算", "便宜", "信赖", "需要",
    "必要", "打动", "优势", "愿意", "接受", "合理", "积极", "期待",
]
NEGATIVE_TERMS = [
    "不会", "不买", "不考虑", "不感兴趣", "不需要", "不值得", "不愿意",
    "不接受", "太贵", "贵", "没兴趣", "没必要", "担心", "不信任", "犹豫",
    "算了", "放弃", "差", "拒绝", "偏高", "压力大", "不划算", "不现实",
]
STRONG_POSITIVE = ["一定", "肯定", "非常", "强烈", "积极", "马上", "立刻"]
STRONG_NEGATIVE = ["绝对", "肯定不", "完全不", "非常贵", "无法接受", "不会考虑"]

FALLBACK_LEXICONS: Dict[str, Dict[str, List[str]]] = {
    "purchase_intent": {"pos": POSITIVE_TERMS, "neg": NEGATIVE_TERMS},
    "appeal": {"pos": ["吸引", "喜欢", "想看", "感兴趣", "打动", "出彩", "亮点"],
               "neg": ["不吸引", "没吸引", "无感", "不喜欢", "一般", "平庸", "没兴趣"]},
    "pricing": {"pos": ["划算", "便宜", "实惠", "合理", "值得", "物超所值", "性价比"],
                "neg": ["太贵", "贵", "偏贵", "无法接受", "不值", "超预算", "压力大"]},
    "relevance": {"pos": ["需要", "相关", "用得上", "解决", "痛点", "必要", "离不开"],
                  "neg": ["无关", "用不上", "不需要", "没必要", "关系不大", "不相关"]},
    "attitude": {"pos": ["认可", "支持", "赞同", "不错", "挺好", "接受", "满意"],
                 "neg": ["反对", "反感", "不接受", "抵触", "不认可", "很差", "失望"]},
    "trust": {"pos": ["可信", "相信", "实在", "放心", "靠谱", "扎实"],
              "neg": ["不信", "怀疑", "夸大", "骗", "不靠谱", "存疑", "吹"]},
    "clarity": {"pos": ["清楚", "明白", "看懂", "易懂", "明确", "一目了然"],
                "neg": ["看不懂", "含糊", "绕", "不清楚", "没懂", "费劲", "懵"]},
    "agreement": {"pos": ["同意", "支持", "接受", "合理", "公平", "赞成"],
                  "neg": ["不同意", "反对", "不能接受", "不合理", "不公平", "抵触"]},
}


# --------------------------------------------------------------------------
# Input loading
# --------------------------------------------------------------------------

def anchor_digest(sets: Any) -> str:
    """Content hash of the ruler: whitespace/indent insensitive, one word breaks it.

    Hashing the raw file bytes would also change when someone only re-indents the
    JSON, and `study check` would then report "锚定集不一致" for two identical
    rulers — a confusing message about a non-problem. Hash the parsed content.
    """
    return hashlib.sha256(
        json.dumps(sets, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def load_reference_sets(scale: str, custom_path: Optional[str]) -> Tuple[Dict[str, List[str]], str, Dict[str, str]]:
    """Return (sets, label, anchor_meta).

    anchor_meta carries the thing study check actually needs: a hash of the
    ruler's *content*. The id is typed by a human at `init` and can be wrong or
    stale; the hash changes the moment one anchor sentence changes, so a study
    that mixed two versions of the same id is still caught.
    """
    anchor_id = ""
    if scale == "custom":
        if not custom_path:
            raise ValueError("--scale custom requires --custom-anchors")
        raw = Path(custom_path).read_bytes()
        obj = json.loads(raw.decode("utf-8"))
        sets = obj.get("sets")
        label = obj.get("scale_label", "自定义量表")
        anchor_id = str(obj.get("anchor_set_id") or Path(custom_path).stem)
    else:
        cfg = SCALES[scale]
        sets = cfg["sets"]
        label = cfg["label"]
        anchor_id = str(cfg.get("anchor_set_id") or f"builtin-{scale}")

    if not isinstance(sets, dict) or len(sets) < 4:
        raise ValueError("SSR requires at least 4 reference statement sets")
    for set_id, sentences in sets.items():
        if not isinstance(sentences, list) or len(sentences) != 5:
            raise ValueError(f"reference set '{set_id}' must contain exactly 5 statements")
        if not all(isinstance(s, str) and s.strip() for s in sentences):
            raise ValueError(f"reference set '{set_id}' contains empty statements")
    return sets, label, {"anchor_set_id": anchor_id, "anchor_sha256": anchor_digest(sets)}


def normalize_response(item: Any, idx: int) -> Tuple[str, Dict[str, Any]]:
    if isinstance(item, str):
        return item, {}
    if not isinstance(item, dict):
        raise ValueError(f"response item #{idx} must be str or dict")
    text = item.get("response") or item.get("text") or ""
    if not isinstance(text, str):
        raise ValueError(f"response item #{idx} has non-string response")
    persona = item.get("persona") or {}
    if not isinstance(persona, dict):
        persona = {}
    extra = {k: v for k, v in item.items() if k not in {"response", "text", "persona"}}
    meta = {"persona": persona, **extra}
    return text, meta


def load_responses(path: Optional[str], inline_texts: Optional[List[str]]) -> List[Tuple[str, Dict[str, Any]]]:
    if path:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        items = data.get("responses", []) if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise ValueError("responses JSON must be a list or an object with a responses list")
        return [normalize_response(item, i) for i, item in enumerate(items)]
    if inline_texts:
        return [(t, {}) for t in inline_texts]
    raise ValueError("provide --responses or at least one --text")


def assert_non_empty(responses: List[Tuple[str, Dict[str, Any]]]) -> None:
    empty = [i + 1 for i, (text, _) in enumerate(responses) if not text.strip()]
    if empty:
        raise SystemExit(
            f"Refusing to score {len(empty)} empty response(s) (indices {empty[:10]}). "
            "Every respondent must have free-text answers; fill them in with "
            "collect_interviews.py before scoring."
        )


# --------------------------------------------------------------------------
# Embedding providers
# --------------------------------------------------------------------------

def find_local_st_model(preferred: Optional[str] = None) -> Optional[str]:
    """Locate a complete sentence-transformers model in the local HF cache."""
    hf_home = os.environ.get("HF_HOME")
    cache = Path(hf_home) / "hub" if hf_home else Path.home() / ".cache" / "huggingface" / "hub"
    if not cache.exists():
        return None

    found: List[Tuple[str, str]] = []
    for model_dir in sorted(cache.glob("models--*--*")):
        parts = model_dir.name.split("--")
        if len(parts) < 3:
            continue
        name = "/".join(parts[1:])
        snapshots = model_dir / "snapshots"
        if not snapshots.exists():
            continue
        for snap in sorted(snapshots.iterdir()):
            if not snap.is_dir():
                continue
            has_weights = (snap / "model.safetensors").exists() or (snap / "pytorch_model.bin").exists()
            if (snap / "modules.json").exists() and has_weights and (snap / "tokenizer.json").exists():
                found.append((name, str(snap)))

    if not found:
        return None

    def rank(item: Tuple[str, str]) -> int:
        name = item[0].lower()
        score = 0
        if preferred and item[0] == preferred:
            score += 1000
        if preferred and preferred.lower() in name:
            score += 100
        if "zh" in name or "chinese" in name or "multilingual" in name:
            score += 40
        if "bge" in name or "text2vec" in name:
            score += 20
        if "minilm" in name:
            score += 10
        return -score

    found.sort(key=rank)
    return found[0][1]


def make_local_encoder(model_path: str, allow_download: bool = False) -> Callable[[List[str]], Any]:
    if not allow_download:
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    else:
        # Explicit download path: remove any preset offline switches so the
        # model can actually be fetched into the HF cache.
        os.environ.pop("HF_HUB_OFFLINE", None)
        os.environ.pop("TRANSFORMERS_OFFLINE", None)
    try:
        from sentence_transformers import SentenceTransformer
    except Exception as exc:
        raise RuntimeError("sentence-transformers is not installed") from exc
    try:
        model = SentenceTransformer(model_path, device="cpu")
    except Exception as exc:
        raise RuntimeError(
            f"Cannot load local embedding model '{model_path}'. "
            "Pass --local-model-path pointing at a cached snapshot, or use --backend openai."
        ) from exc

    def encode(texts: List[str]) -> Any:
        return model.encode(texts, normalize_embeddings=True, show_progress_bar=False)

    return encode


def make_openai_encoder(
    api_url: str, api_key: str, model: str, batch_size: int = 32, timeout: int = 60
) -> Callable[[List[str]], Any]:
    if not api_key:
        raise RuntimeError("OpenAI embedding backend needs --embedding-api-key or OPENAI_API_KEY")
    try:
        import numpy as np
    except Exception as exc:
        raise RuntimeError("numpy is required for the embedding backend") from exc

    def encode(texts: List[str]) -> Any:
        vectors: List[Any] = [None] * len(texts)
        for start in range(0, len(texts), batch_size):
            batch = texts[start:start + batch_size]
            payload = json.dumps({"model": model, "input": batch}, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                api_url,
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {api_key}",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            items = body.get("data")
            if not isinstance(items, list) or len(items) != len(batch):
                raise RuntimeError(f"Unexpected embeddings response: {str(body)[:300]}")
            for item in items:
                idx = int(item.get("index", 0))
                vectors[start + idx] = item["embedding"]
        if any(v is None for v in vectors):
            raise RuntimeError("Embeddings response is missing some indices")
        return np.asarray(vectors, dtype=float)

    return encode


# --------------------------------------------------------------------------
# TRUE SSR: official formula via ResponseRater embedding mode
# --------------------------------------------------------------------------

def score_with_embeddings(
    responses: List[Tuple[str, Dict[str, Any]]],
    reference_sets: Dict[str, List[str]],
    encode: Callable[[List[str]], Any],
    backend_label: str,
    embedding_model: str,
    temperature: float,
    epsilon: float,
    scale: str,
    label: str,
) -> Dict[str, Any]:
    import numpy as np
    import polars as po
    from semantic_similarity_rating import ResponseRater

    anchor_texts: List[str] = []
    for sentences in reference_sets.values():
        anchor_texts.extend(sentences)
    response_texts = [text for text, _ in responses]

    all_vectors = np.asarray(encode(anchor_texts + response_texts), dtype=float)
    n_anchors = len(anchor_texts)
    anchor_vectors = all_vectors[:n_anchors]
    response_vectors = all_vectors[n_anchors:]
    if response_vectors.ndim != 2 or response_vectors.shape[0] != len(responses):
        raise RuntimeError("Embedding provider returned an unexpected shape")
    if anchor_vectors.shape[1] != response_vectors.shape[1]:
        raise RuntimeError("Anchor and response embedding dimensions differ")

    rows: List[Dict[str, Any]] = []
    cursor = 0
    for set_id, sentences in reference_sets.items():
        for idx, sentence in enumerate(sentences, start=1):
            rows.append({
                "id": set_id,
                "int_response": idx,
                "sentence": sentence,
                "embedding": anchor_vectors[cursor].tolist(),
            })
            cursor += 1

    df = po.DataFrame(rows)
    rater = ResponseRater(df)  # embedding mode: no MiniLM download
    if not rater.embedding_mode:
        raise RuntimeError("ResponseRater did not enter embedding mode")

    pmfs = np.asarray(
        rater.get_response_pmfs("mean", response_vectors, temperature=temperature, epsilon=epsilon),
        dtype=float,
    )
    survey_pmf = np.asarray(rater.get_survey_response_pmf(pmfs), dtype=float)

    scored = []
    for (text, meta), pmf in zip(responses, pmfs):
        pmf_list = [float(x) for x in pmf]
        scored.append({
            "response": text,
            "meta": meta,
            "pmf": pmf_list,
            "score": round(float(sum(pmf_list[i] * LIKERT[i] for i in range(5))), 4),
        })

    return {
        "backend": backend_label,
        "is_true_ssr": True,
        "ssr_engine": "ssr_embedding_mode",
        "embedding_model": embedding_model,
        "embedding_dim": int(response_vectors.shape[1]),
        "n_reference_sets": len(reference_sets),
        "warning": "",
        "scale": scale,
        "scale_label": label,
        "n_responses": len(scored),
        "likert": LIKERT,
        "responses": scored,
        "survey_pmf": [float(x) for x in survey_pmf],
        "mean_score": round(float(sum(survey_pmf[i] * LIKERT[i] for i in range(5))), 4),
    }


def score_with_official(
    responses: List[Tuple[str, Dict[str, Any]]],
    model_name: str,
    temperature: float,
    epsilon: float,
    reference_sets: Dict[str, List[str]],
    scale: str,
    label: str,
) -> Dict[str, Any]:
    """ResponseRater text mode (downloads all-MiniLM-L6-v2 on first use)."""
    import polars as po
    from semantic_similarity_rating import ResponseRater

    rows = [
        {"id": set_id, "int_response": idx + 1, "sentence": sentence}
        for set_id, sentences in reference_sets.items()
        for idx, sentence in enumerate(sentences)
    ]
    rater = ResponseRater(po.DataFrame(rows), model_name=model_name)
    texts = [text for text, _ in responses]
    pmfs = rater.get_response_pmfs("mean", texts, temperature=temperature, epsilon=epsilon)
    survey_pmf = rater.get_survey_response_pmf(pmfs)
    pmf_rows = pmfs.tolist() if hasattr(pmfs, "tolist") else [list(r) for r in pmfs]
    survey_list = survey_pmf.tolist() if hasattr(survey_pmf, "tolist") else list(survey_pmf)

    scored = []
    for (text, meta), pmf in zip(responses, pmf_rows):
        scored.append({
            "response": text,
            "meta": meta,
            "pmf": [float(x) for x in pmf],
            "score": round(float(sum(pmf[i] * LIKERT[i] for i in range(5))), 4),
        })
    return {
        "backend": f"official_ssr:{model_name}",
        "is_true_ssr": True,
        "ssr_engine": "ssr_text_mode",
        "embedding_model": model_name,
        "n_reference_sets": len(reference_sets),
        "warning": "",
        "scale": scale,
        "scale_label": label,
        "n_responses": len(scored),
        "likert": LIKERT,
        "responses": scored,
        "survey_pmf": [float(x) for x in survey_list],
        "mean_score": round(float(sum(survey_list[i] * LIKERT[i] for i in range(5))), 4),
    }


# --------------------------------------------------------------------------
# Fallback (NOT SSR)
# --------------------------------------------------------------------------

def fallback_pmf(text: str, scale: str) -> Tuple[List[float], float]:
    """Deterministic lexical approximation for smoke tests only. This is NOT SSR."""
    if not text.strip():
        return [0.2] * 5, 3.0
    compact = re.sub(r"\s+", "", text)
    lexicon = FALLBACK_LEXICONS.get(scale, FALLBACK_LEXICONS["purchase_intent"])
    score = 0.0
    for term in lexicon["pos"]:
        if term in compact:
            score += 1.0
    for term in lexicon["neg"]:
        if term in compact:
            score -= 1.15
    for term in STRONG_POSITIVE:
        if term in compact:
            score += 0.8
    for term in STRONG_NEGATIVE:
        if term in compact:
            score -= 1.2
    target = max(1.0, min(5.0, 3.0 + 2.0 * math.tanh(score / 3.0)))
    sigma = 0.72
    weights = [math.exp(-0.5 * ((k - target) / sigma) ** 2) for k in LIKERT]
    total = sum(weights)
    return [w / total for w in weights], target


def score_with_fallback(
    responses: List[Tuple[str, Dict[str, Any]]], temperature: float, scale: str, label: str
) -> Dict[str, Any]:
    scored = []
    for text, meta in responses:
        pmf, target = fallback_pmf(text, scale)
        if temperature != 1.0 and temperature > 0:
            scaled = [p ** (1.0 / temperature) for p in pmf]
            total = sum(scaled)
            pmf = [p / total for p in scaled]
        scored.append({"response": text, "meta": meta, "pmf": pmf, "score": round(target, 4)})
    survey_pmf = [sum(row["pmf"][i] for row in scored) / len(scored) for i in range(5)]
    mean_score = sum(survey_pmf[i] * LIKERT[i] for i in range(5))
    return {
        "backend": "fallback_lexical_v1",
        "is_true_ssr": False,
        "ssr_engine": "none",
        "embedding_model": "none",
        "n_reference_sets": 0,
        "warning": (
            "该结果由词典近似生成，不是 SSR，不含语义向量计算。仅用于验证脚本流程，"
            "不得作为任何研究结论、排序或定价依据。"
        ),
        "scale": scale,
        "scale_label": label,
        "n_responses": len(scored),
        "likert": LIKERT,
        "responses": scored,
        "survey_pmf": survey_pmf,
        "mean_score": round(mean_score, 4),
    }


# --------------------------------------------------------------------------
# Backend resolution
# --------------------------------------------------------------------------

def build_true_ssr(
    requested: str,
    responses: List[Tuple[str, Dict[str, Any]]],
    reference_sets: Dict[str, List[str]],
    args: argparse.Namespace,
    scale: str,
    label: str,
) -> Tuple[Dict[str, Any], List[str]]:
    """Return (result, trace). Never returns fallback unless every true SSR failed."""
    trace: List[str] = []

    def try_local() -> Dict[str, Any]:
        model_path = args.local_model_path or find_local_st_model(args.local_model)
        if not model_path:
            # No cached snapshot. If the caller (WorkBuddy) explicitly allowed a
            # download, fetch the named model into the HF cache and reuse it.
            # Without --allow-download we stay strictly offline and fail loudly.
            if not args.allow_download:
                raise RuntimeError(
                    "no complete sentence-transformers model in local HF cache; "
                    "re-run with --allow-download to fetch one, or use --backend openai"
                )
            model_path = args.local_model
        encode = make_local_encoder(model_path, args.allow_download)
        name = args.local_model if not args.local_model_path else Path(model_path).parent.parent.name
        return score_with_embeddings(
            responses, reference_sets, encode,
            backend_label=f"ssr_local:{name}",
            embedding_model=name,
            temperature=args.temperature, epsilon=args.epsilon,
            scale=scale, label=label,
        )

    def try_openai() -> Dict[str, Any]:
        key = args.embedding_api_key or os.environ.get("OPENAI_API_KEY", "")
        encode = make_openai_encoder(
            args.embedding_api_url, key, args.embedding_model,
            args.embedding_batch_size, args.embedding_timeout,
        )
        return score_with_embeddings(
            responses, reference_sets, encode,
            backend_label=f"ssr_openai:{args.embedding_model}",
            embedding_model=args.embedding_model,
            temperature=args.temperature, epsilon=args.epsilon,
            scale=scale, label=label,
        )

    def try_official() -> Dict[str, Any]:
        return score_with_official(
            responses, args.model_name, args.temperature, args.epsilon,
            reference_sets, scale, label,
        )

    if requested == "fallback":
        return score_with_fallback(responses, args.temperature, scale, label), trace
    if requested == "local":
        return try_local(), trace
    if requested == "openai":
        return try_openai(), trace
    if requested == "official":
        return try_official(), trace

    # auto
    attempts = [("local", try_local), ("openai", try_openai), ("official", try_official)]
    for name, fn in attempts:
        try:
            result = fn()
            trace.append(f"{name}: ok")
            return result, trace
        except Exception as exc:
            trace.append(f"{name}: failed ({type(exc).__name__}: {str(exc)[:160]})")
    return score_with_fallback(responses, args.temperature, scale, label), trace


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Score free-text consumer responses with true Semantic Similarity Rating."
    )
    parser.add_argument("--responses", help="JSON file containing a list of responses")
    parser.add_argument("--text", action="append", help="Inline response text; can be repeated")
    parser.add_argument("--out", required=True, help="Output JSON path")
    parser.add_argument(
        "--backend",
        choices=["auto", "local", "openai", "official", "fallback"],
        default="auto",
        help="auto/local/openai/official all produce true SSR; fallback does NOT",
    )
    parser.add_argument("--strict", action="store_true", help="Abort instead of using fallback")
    parser.add_argument("--scale", default="purchase_intent", choices=list(SCALES) + ["custom"])
    parser.add_argument("--custom-anchors", help="JSON file with custom anchor sets")
    parser.add_argument("--model-name", default=DEFAULT_OFFICIAL_MODEL, help="official text-mode model")
    parser.add_argument("--local-model", default=DEFAULT_LOCAL_MODEL, help="preferred local ST model name")
    parser.add_argument("--local-model-path", help="explicit local snapshot path (offline)")
    parser.add_argument("--allow-download", action="store_true", help="allow HF model download")
    parser.add_argument("--embedding-api-url", default=os.environ.get("OPENAI_EMBEDDINGS_URL", "https://api.openai.com/v1/embeddings"))
    parser.add_argument("--embedding-api-key", default=os.environ.get("SSR_EMBEDDING_API_KEY", ""))
    parser.add_argument("--embedding-model", default=os.environ.get("SSR_EMBEDDING_MODEL", DEFAULT_API_EMBEDDING_MODEL))
    parser.add_argument("--embedding-batch-size", type=int, default=32)
    parser.add_argument("--embedding-timeout", type=int, default=60)
    parser.add_argument("--temperature", type=float, default=1.0)
    parser.add_argument("--epsilon", type=float, default=0.0)
    parser.add_argument("--show-trace", action="store_true", help="print backend resolution trace")
    args = parser.parse_args()

    try:
        reference_sets, label, anchor_meta = load_reference_sets(args.scale, args.custom_anchors)
    except FileNotFoundError:
        raise SystemExit(f"anchor file not found: {args.custom_anchors}")
    except (OSError, json.JSONDecodeError, KeyError, ValueError, TypeError) as exc:
        raise SystemExit(
            f"could not load anchors for scale {args.scale!r}: {exc}. "
            "custom anchors need 4+ sets x 5 sentences with the same 1->5 direction.")
    try:
        responses = load_responses(args.responses, args.text)
    except FileNotFoundError:
        raise SystemExit(f"responses file not found: {args.responses}")
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        raise SystemExit(f"could not read responses: {exc}")
    if not responses:
        raise SystemExit("No responses found.")
    assert_non_empty(responses)

    try:
        result, trace = build_true_ssr(args.backend, responses, reference_sets, args, args.scale, label)
    except ImportError as exc:
        raise SystemExit(
            f"missing dependency for backend {args.backend!r}: {exc}. "
            "Install it with: pip install -r requirements.txt")
    except RuntimeError as exc:
        raise SystemExit(f"backend {args.backend!r} failed: {exc}")
    if not result.get("is_true_ssr", False) and args.strict:
        raise SystemExit("STRICT: no true SSR backend available. " + " | ".join(trace))
    result["backend_trace"] = trace
    result.update(anchor_meta)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = {
        "status": "ok",
        "backend": result["backend"],
        "is_true_ssr": result["is_true_ssr"],
        "embedding_model": result["embedding_model"],
        "n_reference_sets": result.get("n_reference_sets", 0),
        "scale": result["scale"],
        "anchor_set_id": result.get("anchor_set_id", ""),
        "anchor_sha256": result.get("anchor_sha256", ""),
        "n_responses": result["n_responses"],
        "mean_score": result["mean_score"],
        "warning": result["warning"],
        "output": str(out_path),
    }
    if args.show_trace:
        summary["trace"] = trace
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
