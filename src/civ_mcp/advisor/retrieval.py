"""策略知识卡检索（civ6-plus advisor）。

对外接口：:func:`search` 与 :func:`clear_embedding_cache`。

本地路径
    中文按字符 n-gram（单字权重 0.3 + 双字权重 1.0），英文/数字按小分词，
    字段权重 title/topic/signals/advice/stop，IDF 压低常见词，分数落在 [0, 1]。
    只返回本地分 > 0 的卡片，按分数降序、原始下标升序稳定排序。

语义路径（仅 ``semantic=True`` 时尝试）
    必须同时配置 ``CIV6PLUS_AI_BASE_URL`` 与 ``CIV6PLUS_AI_KEY``，且 base URL
    必须是 https（仅 ``localhost`` / ``127.0.0.1`` / ``::1`` 允许 http）。
    只发送 query 与本库传入卡片的文本字段（title/topic/signals/advice/stop），
    不发送 id、额外字段、游戏数据或日志。适配 SiliconFlow 的 OpenAI 兼容
    ``/v1/embeddings`` 与 ``/v1/rerank``：

    * 默认模型 ``BAAI/bge-m3``（嵌入）、``BAAI/bge-reranker-v2-m3``（重排）；
    * ``CIV6PLUS_EMBED_MODEL`` / ``CIV6PLUS_RERANK_MODEL`` 可覆盖；
    * ``CIV6PLUS_RERANK_MODEL`` 设为 off/none/0/false/no/disabled/空 字符串，
      或设置 ``CIV6PLUS_RERANK_DISABLE=1``（或 CIV6PLUS_DISABLE_RERANK=1），
      可关闭重排，只用“向量余弦 + 本地分”混合排序。

    任何远端问题（缺配置、非法 URL、超时、HTTP 非 200、3xx 重定向、响应过大、
    校验失败）都不会抛出：脱敏写入 ``warnings`` 并回退纯本地排序
    （``mode="local"``）。仅当嵌入成功且重排成功（或重排被主动关闭，
    此时按“向量余弦 + 本地分”加权融合排序）时返回 ``mode="hybrid"``。

缓存
    文档向量按 ``(base_url, embed_model, 文档文本 sha256)`` 缓存于进程内存，
    ``OrderedDict`` + ``threading.Lock`` 保护，LRU 上限 4096 条；不缓存 query，
    不写盘，不跨进程共享。
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
import time
import unicodedata
from collections import OrderedDict
from hashlib import sha256
from typing import Any
from urllib.parse import urlsplit

import httpx

__all__ = [
    "search",
    "clear_embedding_cache",
    "DEFAULT_EMBED_MODEL",
    "DEFAULT_RERANK_MODEL",
]

# ---------------------------------------------------------------------------
# 常量与配置
# ---------------------------------------------------------------------------

DEFAULT_EMBED_MODEL = "BAAI/bge-m3"
DEFAULT_RERANK_MODEL = "BAAI/bge-reranker-v2-m3"

ENV_BASE_URL = "CIV6PLUS_AI_BASE_URL"
ENV_API_KEY = "CIV6PLUS_AI_KEY"
ENV_EMBED_MODEL = "CIV6PLUS_EMBED_MODEL"
ENV_RERANK_MODEL = "CIV6PLUS_RERANK_MODEL"
ENV_RERANK_DISABLE = ("CIV6PLUS_RERANK_DISABLE", "CIV6PLUS_DISABLE_RERANK")

# 输入上限（严格校验，超出即 ValueError/TypeError）
MAX_CARDS = 10000
MAX_LIMIT = 50
MAX_QUERY_CHARS = 1000
MAX_CARD_CHARS = 4000

# 远端请求限制
REMOTE_DOC_CHARS = 1600
EMBED_BATCH_SIZE = 32
RERANK_POOL_MAX = 50
MAX_EMBED_DIMENSIONS = 8192
MAX_EMBED_ABS = 1_000_000.0
MAX_RERANK_ABS = 1_000_000.0
MAX_EMBED_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_RERANK_RESPONSE_BYTES = 1024 * 1024
REMOTE_BUDGET_SECONDS = 25.0

_CONNECT_TIMEOUT_S = 5.0
_READ_TIMEOUT_S = 20.0
_WRITE_TIMEOUT_S = 10.0
_POOL_TIMEOUT_S = 5.0

# 排序权重
_LEXICAL_WEIGHT = 0.4
_VECTOR_WEIGHT = 0.6
_TF_SATURATION_K = 2.0
_UNIGRAM_WEIGHT = 0.3
_FIELD_WEIGHTS: tuple[tuple[str, float], ...] = (
    ("title", 3.0),
    ("topic", 2.5),
    ("signals", 3.0),
    ("advice", 1.0),
    ("stop", 0.8),
)

_CJK_RUN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_WORD_RE = re.compile(r"[a-z0-9]+")
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_RERANK_OFF_WORDS = frozenset(
    {"", "off", "none", "0", "false", "no", "disabled", "disable", "-"}
)
_TRUE_WORDS = frozenset({"1", "true", "yes", "on"})
_VECTOR_CACHE_CAPACITY = 8192
_TERMS_CACHE_CAPACITY = 12000
_REFERENCE_TIER_FACTOR = 0.80
_HAS_SUMPROD = hasattr(math, "sumprod")


class _RemoteError(Exception):
    """远端阶段的内部错误；message 只含安全的简短原因，绝不带 URL/key/响应体。"""


class _RerankError(_RemoteError):
    """向量召回成功但重排阶段失败；同样回退纯本地排序。"""


def _round_score(value: float) -> float:
    rounded = round(float(value), 6)
    return 0.0 if rounded == 0.0 else rounded


def _with_score(card: dict, score: float) -> dict:
    """返回浅拷贝并附加数值型 score，绝不改写调用方的卡片。"""
    out = dict(card)
    out["score"] = _round_score(score)
    return out


# ---------------------------------------------------------------------------
# 文本处理与本地打分
# ---------------------------------------------------------------------------


def _as_text(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return str(value)
    return ""


def _signals_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        parts: list[str] = []
        for item in value:
            text = _as_text(item)
            if text:
                parts.append(text)
        return "\n".join(parts)
    return ""


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).lower()


def _text_terms(text: str) -> dict[str, float]:
    """中文单字（0.3）+ 双字（1.0），英文/数字按词（1.0）；返回 term -> 权重计数。"""
    norm = _normalize(text)
    terms: dict[str, float] = {}
    for run in _CJK_RUN_RE.findall(norm):
        if len(run) == 1:
            key = "z:" + run
            terms[key] = terms.get(key, 0.0) + 1.0
            continue
        for ch in run:
            key = "z:" + ch
            terms[key] = terms.get(key, 0.0) + _UNIGRAM_WEIGHT
        for pos in range(len(run) - 1):
            key = "z:" + run[pos : pos + 2]
            terms[key] = terms.get(key, 0.0) + 1.0
    for word in _WORD_RE.findall(norm):
        key = "e:" + word
        terms[key] = terms.get(key, 0.0) + 1.0
    return terms


# Extra vocabulary is local only. Keep original cards and remote documents intact.
_ALIASES = {
    'military-war-and-peace':'打邻居 宣战 停战 打邻国 进攻邻国 打仗 rush declare war peace neighbor',
    'military-army-mix':'练兵 暴兵 造兵 补兵 扩军 征兵 城邦征召 军事防御 levy army train units',
    'military-siege':'攻不下 打不动城墙 破墙 围城 投石车 攻城塔 破城槌 城市回血 净伤 siege walls ram',
    'military-promotions-retreat':'残血 加血 治疗 晋升 heal retreat promotion',
    'cities-loyalty-occupation':'叛乱 掉忠诚 反叛 占领 丢城 城市忠诚 city loyalty rebellion',
    'cities-production-queue':'城市造什么 排产 生产队列 production queue',
    'cities-growth-capacity':'人口 住房 缺粮 饥荒 粮食 housing growth food',
    'districts-placement-adjacency':'区域相邻加成 规划选址 港口 学院 district placement adjacency harbor campus',
    'districts-cluster':'工业区相邻 水渠 水坝 运河 industrial zone dam aqueduct',
    'wonders-worth-it':'抢奇观 值不值得 抢不抢 wonder race',
    'religion-found':'先知 大预言家 抢教 创教 宗教信条 great prophet religion beliefs',
    'religion-pantheon':'万神殿 pantheon', 'religion-spread-defense':'反传教 missionary apostle',
    'expansion-site-choice':'哪里坐城 开拓者 选址 拍城 settler settle water',
    'expansion-vs-build':'种田 种一辈子田 和平发育 扩张 铺城 锤移民 wide tall expansion',
    'economy-trade-routes':'商路 跑商 贸易路线 trade route',
    'victory-path-review':'走什么胜利 胜利方向 转线 victory path',
    'diplomacy-world-congress':'世界议会 投票 world congress vote',
    'opening-research-civics':'科技树 市政树 开局科研 tech research civics',
    'opening-first-production':'开局造什么 首都首发 opening build order',
    'mode-heroes':'英雄与传奇 heroes legends', 'mode-zombies':'僵尸 zombies',
    'mode-secret-societies':'秘密结社 secret societies', 'mode-monopolies':'垄断 公司 monopoly corporation',
}


_TERMS_LOCK = threading.Lock()
_TERMS_CACHE: OrderedDict[tuple[str, str, str, str, str, str], dict[str, float]] = OrderedDict()


def _card_terms(card: dict) -> dict[str, float]:
    """按字段权重累加一张卡的加权词频（带线程安全进程内 LRU 缓存）。"""
    cid = str(card.get("id") or "")
    title = _as_text(card.get("title"))
    topic = _as_text(card.get("topic"))
    signals = _signals_text(card.get("signals"))
    advice = _as_text(card.get("advice"))
    stop = _as_text(card.get("stop"))
    key = (cid, title, topic, signals, advice, stop)
    with _TERMS_LOCK:
        cached = _TERMS_CACHE.get(key)
        if cached is not None:
            _TERMS_CACHE.move_to_end(key)
            return cached

    tf: dict[str, float] = {}
    for field_text, weight in (
        (title, 3.0),
        (topic, 2.5),
        (signals, 3.0),
        (advice, 1.0),
        (stop, 0.8),
    ):
        if not field_text:
            continue
        for term, weight_in_text in _text_terms(field_text).items():
            tf[term] = tf.get(term, 0.0) + weight_in_text * weight
    aliases = _ALIASES.get(cid, "")
    if aliases:
        for term, weight in _text_terms(aliases).items():
            tf[term] = tf.get(term, 0.0) + 12.0 * weight

    with _TERMS_LOCK:
        _TERMS_CACHE[key] = tf
        _TERMS_CACHE.move_to_end(key)
        while len(_TERMS_CACHE) > _TERMS_CACHE_CAPACITY:
            _TERMS_CACHE.popitem(last=False)
    return tf


def _card_chars(card: dict) -> int:
    total = 0
    for field, _weight in _FIELD_WEIGHTS:
        raw = card.get(field)
        total += len(_signals_text(raw) if field == "signals" else _as_text(raw))
    return total


def _compose_remote_doc(card: dict) -> str:
    """组装要发往远端的卡片文本：只含五个约定字段，截断到 REMOTE_DOC_CHARS。"""
    parts: list[str] = []
    for field, _weight in _FIELD_WEIGHTS:
        raw = card.get(field)
        text = _signals_text(raw) if field == "signals" else _as_text(raw)
        text = text.strip()
        if text:
            parts.append(text)
    doc = "\n".join(parts)
    if len(doc) > REMOTE_DOC_CHARS:
        doc = doc[:REMOTE_DOC_CHARS]
    return doc


def _local_scores(card_terms: list[dict[str, float]], query: str) -> list[float]:
    """查询词按 IDF 加权，文档按 tf/(tf+K) 饱和，归一化到 [0, 1]。"""
    q_terms = _text_terms(query)
    n_docs = len(card_terms)
    if not q_terms or n_docs == 0:
        return [0.0] * n_docs

    df: dict[str, int] = {}
    for tf in card_terms:
        for term in tf:
            df[term] = df.get(term, 0) + 1

    weights: dict[str, float] = {}
    for term, q_weight in q_terms.items():
        doc_freq = df.get(term, 0)
        if doc_freq <= 0:
            continue  # 语料里没有的词不参与分母，避免未登录词把全部卡片压到 0
        idf = math.log(1.0 + (n_docs - doc_freq + 0.5) / (doc_freq + 0.5))
        weights[term] = q_weight * idf

    denom = math.fsum(weights.values())
    if denom <= 0.0:
        return [0.0] * n_docs

    scores: list[float] = []
    for tf in card_terms:
        acc = 0.0
        for term, weight in weights.items():
            freq = tf.get(term, 0.0)
            if freq > 0.0:
                acc += weight * (freq / (freq + _TF_SATURATION_K))
        scores.append(min(1.0, max(0.0, acc / denom)))
    return scores


# ---------------------------------------------------------------------------
# 线程安全的文档向量缓存（进程内 LRU，不落盘）
# ---------------------------------------------------------------------------


class _VectorCache:
    def __init__(self, capacity: int) -> None:
        self._capacity = max(1, int(capacity))
        self._lock = threading.Lock()
        self._items: OrderedDict[str, tuple[float, ...]] = OrderedDict()

    def get(self, key: str) -> tuple[float, ...] | None:
        with self._lock:
            value = self._items.get(key)
            if value is not None:
                self._items.move_to_end(key)
            return value

    def put(self, key: str, value: tuple[float, ...]) -> None:
        with self._lock:
            self._items[key] = value
            self._items.move_to_end(key)
            while len(self._items) > self._capacity:
                self._items.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)


_VECTOR_CACHE = _VectorCache(_VECTOR_CACHE_CAPACITY)


def clear_embedding_cache() -> None:
    """清空进程内的文档向量缓存（测试或切换模型/服务时用）。"""
    _VECTOR_CACHE.clear()


def _cache_key(base_url: str, model: str, doc_text: str) -> str:
    digest = sha256(doc_text.encode("utf-8", "surrogatepass")).hexdigest()
    return f"v1|{base_url}|{model}|{digest}"


# ---------------------------------------------------------------------------
# 远端配置解析
# ---------------------------------------------------------------------------


def _normalize_base_url(raw: str) -> str | None:
    """校验并规范化 base URL：https；仅本机回环地址可 http；拒绝内嵌凭据/查询串。"""
    raw = raw.strip()
    if not raw or len(raw) > 500:
        return None
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        return None
    try:
        parts = urlsplit(raw)
        _ = parts.port  # 非法端口会抛 ValueError
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in ("http", "https") or not host:
        return None
    if parts.username is not None or parts.password is not None:
        return None
    if parts.query or parts.fragment:
        return None
    if scheme == "http" and host not in _LOCAL_HOSTS:
        return None
    path = parts.path.rstrip("/")
    if ".." in path.split("/"):
        return None
    return f"{scheme}://{parts.netloc.lower()}{path}"


def _endpoint(base: str, leaf: str) -> str:
    """base 以 /v1 结尾时不再重复拼 /v1。"""
    if base.endswith("/v1"):
        return f"{base}/{leaf}"
    return f"{base}/v1/{leaf}"


def _embedding_model() -> str | None:
    raw = os.environ.get(ENV_EMBED_MODEL)
    if raw is None or not raw.strip():
        return DEFAULT_EMBED_MODEL
    model = raw.strip()
    if len(model) > 200 or any(ord(ch) < 32 or ord(ch) == 127 for ch in model):
        return None
    return model


def _rerank_model() -> str | None:
    """返回 None 表示关闭重排。"""
    for name in ENV_RERANK_DISABLE:
        if os.environ.get(name, "").strip().lower() in _TRUE_WORDS:
            return None
    raw = os.environ.get(ENV_RERANK_MODEL)
    if raw is None:
        return DEFAULT_RERANK_MODEL
    model = raw.strip()
    if model.lower() in _RERANK_OFF_WORDS:
        return None
    if len(model) > 200 or any(ord(ch) < 32 or ord(ch) == 127 for ch in model):
        return None
    return model


def _sanitize(message: str, secret: str) -> str:
    """warnings 里只保留一行、限长，并抹掉可能被回显的 key。"""
    text = " ".join(str(message).split())
    if secret and len(secret) >= 4:
        text = text.replace(secret, "***")
    return text[:240]


# ---------------------------------------------------------------------------
# 远端传输（httpx，禁止重定向，严格超时与响应上限）
# ---------------------------------------------------------------------------


def _timeout_for(remaining: float) -> httpx.Timeout:
    budget = max(0.05, remaining)
    return httpx.Timeout(
        connect=min(_CONNECT_TIMEOUT_S, budget),
        read=min(_READ_TIMEOUT_S, budget),
        write=min(_WRITE_TIMEOUT_S, budget),
        pool=min(_POOL_TIMEOUT_S, budget),
    )


def _new_client(timeout: httpx.Timeout) -> httpx.Client:
    """测试注入口：替换为带 MockTransport 的 httpx.Client。"""
    return httpx.Client(follow_redirects=False, trust_env=False, timeout=timeout)


def _post_json(
    client: httpx.Client,
    url: str,
    api_key: str,
    payload: dict,
    max_bytes: int,
    deadline: float,
) -> Any:
    """POST 并读取有上限的响应体；失败只抛带安全原因的 _RemoteError。"""
    remaining = deadline - time.monotonic()
    if remaining <= 0.0:
        raise _RemoteError("远端请求超时")
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    try:
        with client.stream(
            "POST",
            url,
            headers=headers,
            json=payload,
            timeout=_timeout_for(remaining),
            follow_redirects=False,
        ) as response:
            status = response.status_code
            if 300 <= status < 400:
                raise _RemoteError(f"HTTP {status}（拒绝跟随重定向）")
            if status != 200:
                raise _RemoteError(f"HTTP {status}")
            chunks: list[bytes] = []
            total = 0
            for chunk in response.iter_bytes():
                if time.monotonic() > deadline:
                    raise _RemoteError("响应超时")
                total += len(chunk)
                if total > max_bytes:
                    raise _RemoteError("响应过大")
                chunks.append(chunk)
            body = b"".join(chunks)
    except _RemoteError:
        raise
    except httpx.TimeoutException:
        raise _RemoteError("请求超时") from None
    except httpx.HTTPError:
        raise _RemoteError("网络错误") from None
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise _RemoteError("响应不是合法 JSON") from None


def _request_embeddings(
    client: httpx.Client,
    url: str,
    api_key: str,
    model: str,
    inputs: list[str],
    deadline: float,
) -> list[tuple[float, ...]]:
    """调用 /v1/embeddings 并严格校验条数、索引、维度、数值。"""
    if not inputs or len(inputs) > EMBED_BATCH_SIZE:
        raise _RemoteError("嵌入批量大小非法")
    payload = {"model": model, "input": inputs, "encoding_format": "float"}
    data = _post_json(client, url, api_key, payload, MAX_EMBED_RESPONSE_BYTES, deadline)
    if not isinstance(data, dict):
        raise _RemoteError("向量接口响应结构无效")
    items = data.get("data")
    if not isinstance(items, list) or len(items) != len(inputs):
        raise _RemoteError("向量接口返回条数不符")

    out: list[tuple[float, ...] | None] = [None] * len(inputs)
    dim: int | None = None
    for item in items:
        if not isinstance(item, dict):
            raise _RemoteError("向量接口响应结构无效")
        index = item.get("index")
        if isinstance(index, bool) or not isinstance(index, int):
            raise _RemoteError("向量索引非法")
        if not 0 <= index < len(inputs):
            raise _RemoteError("向量索引越界")
        if out[index] is not None:
            raise _RemoteError("向量索引重复")
        raw_vec = item.get("embedding")
        if not isinstance(raw_vec, list) or not 1 <= len(raw_vec) <= MAX_EMBED_DIMENSIONS:
            raise _RemoteError("向量维度非法")
        if dim is None:
            dim = len(raw_vec)
        elif len(raw_vec) != dim:
            raise _RemoteError("向量维度不一致")
        values: list[float] = []
        norm_sq = 0.0
        for value in raw_vec:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise _RemoteError("向量含非数值")
            number = float(value)
            if not math.isfinite(number) or abs(number) > MAX_EMBED_ABS:
                raise _RemoteError("向量含非法数值")
            values.append(number)
            norm_sq += number * number
        if not math.isfinite(norm_sq) or norm_sq <= 0.0:
            raise _RemoteError("向量为零或溢出")
        out[index] = tuple(values)

    if any(vec is None for vec in out):
        raise _RemoteError("向量接口返回条数不符")
    return [vec for vec in out if vec is not None]


def _request_rerank(
    client: httpx.Client,
    url: str,
    api_key: str,
    model: str,
    query: str,
    documents: list[str],
    deadline: float,
) -> list[tuple[int, float]]:
    """调用 /v1/rerank，返回 (候选下标, 相关度)，严格校验索引与分数。"""
    if not documents or len(documents) > RERANK_POOL_MAX:
        raise _RemoteError("重排候选数量非法")
    payload = {
        "model": model,
        "query": query,
        "documents": documents,
        "top_n": len(documents),
        "return_documents": False,
    }
    data = _post_json(client, url, api_key, payload, MAX_RERANK_RESPONSE_BYTES, deadline)
    if not isinstance(data, dict):
        raise _RemoteError("重排接口响应结构无效")
    items = data.get("results")
    if not isinstance(items, list) or not 1 <= len(items) <= len(documents):
        raise _RemoteError("重排接口返回条数非法")

    seen: set[int] = set()
    out: list[tuple[int, float]] = []
    for item in items:
        if not isinstance(item, dict):
            raise _RemoteError("重排接口响应结构无效")
        index = item.get("index")
        if isinstance(index, bool) or not isinstance(index, int):
            raise _RemoteError("重排索引非法")
        if not 0 <= index < len(documents):
            raise _RemoteError("重排索引越界")
        if index in seen:
            raise _RemoteError("重排索引重复")
        seen.add(index)
        raw_score = item.get("relevance_score")
        if isinstance(raw_score, bool) or not isinstance(raw_score, (int, float)):
            raise _RemoteError("重排分数非法")
        score = float(raw_score)
        if not math.isfinite(score) or abs(score) > MAX_RERANK_ABS:
            raise _RemoteError("重排分数非法")
        out.append((index, score))
    return out


# ---------------------------------------------------------------------------
# 混合检索
# ---------------------------------------------------------------------------


def _cosine(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    if _HAS_SUMPROD:
        dot = math.sumprod(a, b)
        norm_a = math.sumprod(a, a)
        norm_b = math.sumprod(b, b)
    else:
        dot = 0.0
        norm_a = 0.0
        norm_b = 0.0
        for x, y in zip(a, b):
            dot += x * y
            norm_a += x * x
            norm_b += y * y
    denom = math.sqrt(norm_a) * math.sqrt(norm_b)
    if not math.isfinite(denom) or denom <= 0.0:
        return 0.0
    value = dot / denom
    if not math.isfinite(value):
        return 0.0
    return max(-1.0, min(1.0, value))


def _ensure_vectors(
    keys: list[str],
    doc_texts: list[str],
    client: httpx.Client,
    url: str,
    api_key: str,
    model: str,
    deadline: float,
) -> None:
    """把尚未缓存的文档文本分批嵌入并写入缓存（同批同文本只请求一次）。"""
    pending: dict[str, str] = {}
    for key, text in zip(keys, doc_texts):
        if not text or key in pending:
            continue
        if _VECTOR_CACHE.get(key) is None:
            pending[key] = text
    items = list(pending.items())
    for start in range(0, len(items), EMBED_BATCH_SIZE):
        batch = items[start : start + EMBED_BATCH_SIZE]
        vectors = _request_embeddings(
            client, url, api_key, model, [text for _key, text in batch], deadline
        )
        for (key, _text), vector in zip(batch, vectors):
            _VECTOR_CACHE.put(key, vector)


def _fused_order(
    pool: list[int], fused: dict[int, float], local_scores: list[float]
) -> list[tuple[int, float]]:
    ordered = sorted(pool, key=lambda i: (-fused[i], -local_scores[i], i))
    return [(i, fused[i]) for i in ordered]


def _apply_rerank(
    scored: list[tuple[int, float]], pool: list[int]
) -> list[tuple[int, float]]:
    """把重排的“池内下标”映射回卡片下标，按相关度降序（同分保持池内顺序）。"""
    ranked = sorted(scored, key=lambda item: (-item[1], item[0]))
    return [(pool[pos], score) for pos, score in ranked]


def _run_hybrid(
    *,
    base: str,
    api_key: str,
    embed_model: str,
    rerank_model: str | None,
    cards: list[dict],
    query: str,
    limit: int,
    local_scores: list[float],
    doc_texts: list[str],
) -> dict:
    """向量召回 + 可选重排；嵌入/重排失败抛 _RemoteError 由调用方回退本地。"""
    deadline = time.monotonic() + REMOTE_BUDGET_SECONDS
    embed_url = _endpoint(base, "embeddings")
    rerank_url = _endpoint(base, "rerank") if rerank_model else None
    active = [i for i, text in enumerate(doc_texts) if text]
    keys = [
        _cache_key(base, embed_model, text) if text else "" for text in doc_texts
    ]

    with _new_client(_timeout_for(max(0.05, deadline - time.monotonic()))) as client:
        query_vec = _request_embeddings(
            client, embed_url, api_key, embed_model, [query], deadline
        )[0]
        _ensure_vectors(keys, doc_texts, client, embed_url, api_key, embed_model, deadline)

        fused: dict[int, float] = {}
        for i in active:
            vector = _VECTOR_CACHE.get(keys[i])
            if vector is None:
                raise _RemoteError("文档向量缓存缺失")
            if len(vector) != len(query_vec):
                raise _RemoteError("向量维度不一致")
            cos = max(0.0, _cosine(query_vec, vector))
            fused[i] = _LEXICAL_WEIGHT * local_scores[i] + _VECTOR_WEIGHT * cos

        pool_size = min(len(active), RERANK_POOL_MAX, max(limit * 4, 10))
        pool = sorted(active, key=lambda i: (-fused[i], -local_scores[i], i))[:pool_size]

        ordered: list[tuple[int, float]]
        if rerank_model and rerank_url and pool:
            rerank_docs = [doc_texts[i] for i in pool]
            try:
                scored = _request_rerank(
                    client, rerank_url, api_key, rerank_model, query, rerank_docs, deadline
                )
            except _RemoteError as exc:
                raise _RerankError(str(exc)) from None
            if len(scored) != len(pool):
                raise _RerankError("重排结果不完整")
            ordered = _apply_rerank(scored, pool)
        else:
            ordered = _fused_order(pool, fused, local_scores)

    results = [_with_score(cards[i], score) for i, score in ordered[:limit]]
    return {"mode": "hybrid", "results": results, "warnings": []}


# ---------------------------------------------------------------------------
# 公开接口
# ---------------------------------------------------------------------------


def search(
    cards: list[dict], query: str, limit: int = 5, semantic: bool = False
) -> dict:
    """在策略知识卡中检索与 ``query`` 最相关的卡片。

    参数
    ----
    cards:
        卡片列表，每张为 dict；约定字段 ``id``、``title``、``topic``、
        ``signals``(list[str])、``advice``、``stop``；中文/英文均可；其他字段原样保留。
    query:
        查询文本（str），长度上限 1000；两端空白会被忽略。
    limit:
        最多返回条数，0..50。
    semantic:
        仅当显式为布尔 ``True`` 才尝试向量召回/重排；默认 False 纯本地，
        其他任何值（如 1、"true"）也按本地处理，不发送任何远端请求。

    返回
    ----
    ``{"mode": "local" | "hybrid", "results": list[dict], "warnings": list[str]}``
    ``results`` 中每项是原卡片的浅拷贝加数值字段 ``score``（保留原有额外字段，
    不改写调用方传入的卡片）。``mode="local"`` 表示纯本地分排序（含任何远端
    异常/校验失败后的回退）；``mode="hybrid"`` 仅当向量召回与重排都成功，
    或重排被主动关闭（本地分与向量余弦加权融合）时返回。

    异常
    ----
    参数类型/上限非法抛 TypeError/ValueError；远端问题从不抛出，写入 warnings。
    """
    if not isinstance(cards, list):
        raise TypeError("cards 必须是 list[dict]")
    if not isinstance(query, str):
        raise TypeError("query 必须是 str")
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise TypeError("limit 必须是 int")
    if limit < 0 or limit > MAX_LIMIT:
        raise ValueError(f"limit 必须在 0..{MAX_LIMIT} 之间")
    if len(cards) > MAX_CARDS:
        raise ValueError(f"cards 数量超过上限 {MAX_CARDS}")
    if len(query) > MAX_QUERY_CHARS:
        raise ValueError(f"query 超过长度上限 {MAX_QUERY_CHARS}")
    for index, card in enumerate(cards):
        if not isinstance(card, dict):
            raise TypeError(f"cards[{index}] 必须是 dict")
        if _card_chars(card) > MAX_CARD_CHARS:
            raise ValueError(f"cards[{index}] 文本超过长度上限 {MAX_CARD_CHARS}")

    trimmed = query.strip()
    if not cards or limit == 0 or not trimmed:
        warnings = ["query 为空，未执行检索"] if not trimmed else []
        return {"mode": "local", "results": [], "warnings": warnings}

    card_terms = [_card_terms(card) for card in cards]
    keywords = re.sub(r'什么时候|要不要|该不该|如何|怎么|是不是|是否应该', ' ', trimmed).strip()
    effective_query = keywords or trimmed
    q_term_count = len(_text_terms(effective_query))
    raw_local_scores = _local_scores(card_terms, effective_query)
    # Tier balance: multi-term high-precision lookup hits keep full reference score,
    # while broad / single-term queries favor strategy cards over catalog reference rows.
    local_scores = [
        (
            sc * _REFERENCE_TIER_FACTOR
            if cards[i].get("tier") == "reference" and (q_term_count < 2 or sc < 0.75)
            else sc
        )
        for i, sc in enumerate(raw_local_scores)
    ]
    local_order = sorted(range(len(cards)), key=lambda i: (-local_scores[i], i))
    local_results = [
        _with_score(cards[i], local_scores[i])
        for i in local_order[:limit]
        if local_scores[i] > 0.0
    ]
    if semantic is not True:
        # 只有显式的布尔 True 才允许走远端；其他任何值（1、"true" 等）一律只走本地
        return {"mode": "local", "results": local_results, "warnings": []}

    warnings: list[str] = []
    base_raw = os.environ.get(ENV_BASE_URL, "").strip()
    api_key = os.environ.get(ENV_API_KEY, "").strip()
    if not base_raw or not api_key:
        warnings.append(
            "语义检索需要同时配置 CIV6PLUS_AI_BASE_URL 与 CIV6PLUS_AI_KEY，已回退本地排序"
        )
        return {"mode": "local", "results": local_results, "warnings": warnings}

    base = _normalize_base_url(base_raw)
    if base is None:
        warnings.append(
            "CIV6PLUS_AI_BASE_URL 无效（仅允许 https，本机 localhost/127.0.0.1/::1 可用 http），已回退本地排序"
        )
        return {"mode": "local", "results": local_results, "warnings": warnings}

    embed_model = _embedding_model()
    if embed_model is None:
        warnings.append("CIV6PLUS_EMBED_MODEL 无效，已回退本地排序")
        return {"mode": "local", "results": local_results, "warnings": warnings}

    rerank_model = _rerank_model()
    doc_texts = [_compose_remote_doc(card) for card in cards]
    if not any(doc_texts):
        return {"mode": "local", "results": local_results, "warnings": warnings}

    try:
        return _run_hybrid(
            base=base,
            api_key=api_key,
            embed_model=embed_model,
            rerank_model=rerank_model,
            cards=cards,
            query=trimmed,
            limit=limit,
            local_scores=local_scores,
            doc_texts=doc_texts,
        )
    except _RerankError as exc:
        warnings.append(_sanitize(f"重排不可用，已回退本地排序：{exc}", api_key))
        return {"mode": "local", "results": local_results, "warnings": warnings}
    except _RemoteError as exc:
        warnings.append(
            _sanitize(f"向量召回不可用，已回退本地排序：{exc}", api_key)
        )
        return {"mode": "local", "results": local_results, "warnings": warnings}
    except Exception:
        warnings.append("语义检索异常，已回退本地排序")
        return {"mode": "local", "results": local_results, "warnings": warnings}
