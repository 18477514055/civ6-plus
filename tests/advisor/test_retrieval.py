"""civ6-plus 策略知识卡检索的离线测试（全部 mock，不发起真实网络请求）。

运行（仓库根目录）：
    python -B -m pytest -q -p no:cacheprovider tests/advisor/test_retrieval.py
"""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from civ_mcp.advisor import retrieval

SECRET = "TEST_ONLY_FAKE_AUTH_VALUE"
CLOUD_BASE = "https://api.siliconflow.cn"


# ---------------------------------------------------------------------------
# 夹具与假服务
# ---------------------------------------------------------------------------


def _cards() -> list[dict]:
    return [
        {
            "id": "campus",
            "title": "学院相邻规划",
            "topic": "区域相邻",
            "signals": ["学院", "相邻", "山脉", "地热", "礁石"],
            "advice": "把学院放在山脉或地热裂缝旁边，相邻加成更高。",
            "stop": "没有可用山脉时改走图书馆。",
            "extra": {"nested": [1, 2, 3], "note": "EXTRA_SENTINEL_CAMPUS"},
        },
        {
            "id": "industry",
            "title": "工业区布局",
            "topic": "生产力",
            "signals": ["工业区", "生产力", "矿山", "采石场"],
            "advice": "矿山和采石场旁建工业区，注意大坝与运河。",
            "stop": "宜居度不足时先补娱乐区。",
            "extra": ["EXTRA_SENTINEL_INDUSTRY"],
        },
        {
            "id": "tourism",
            "title": "文化胜利与旅游业绩",
            "topic": "文化胜利",
            "signals": ["文化", "旅游", "国家公园", "巨作"],
            "advice": "提高旅游业绩，保护国家公园和巨作槽位。",
            "stop": "军事被推平时优先防守。",
            "extra": None,
        },
        {
            "id": "housing",
            "title": "住房与宜居度",
            "topic": "城市发展",
            "signals": ["住房", "宜居度", "娱乐区", "水源"],
            "advice": "人口增长受住房限制，沿河和娱乐区解决宜居度。",
            "stop": "忠诚度告急时先处理忠诚。",
            "extra": {"k": "EXTRA_SENTINEL_HOUSING"},
        },
        {
            "id": "religion",
            "title": "宗教传播与使徒",
            "topic": "宗教",
            "signals": ["宗教", "使徒", "传教士", "神学"],
            "advice": "使徒可发动神学论战，传教士适合后期传播。",
            "stop": "没有圣地时不要抢宗教。",
            "extra": {"tag": "EXTRA_SENTINEL_RELIGION"},
        },
        {
            "id": "english",
            "title": "District adjacency guide",
            "topic": "Planning",
            "signals": ["Campus", "adjacency", "mountain"],
            "advice": "Place Campus next to mountains for adjacency bonus.",
            "stop": "Stop when no mountains remain.",
            "extra": {"note": "EXTRA_SENTINEL_ENGLISH"},
        },
    ]


def _vector_for(text: str) -> list[float]:
    """确定性 4 维假向量：按主题关键词分桶；“alpha” 作为纯语义查询词。"""
    lowered = text.lower()
    if "alpha" in lowered:
        return [0.0, 1.0, 0.0, 0.2]
    if any(k in lowered for k in ("宗教", "使徒", "神学", "religion")):
        return [0.0, 1.0, 0.0, 0.2]
    if any(k in lowered for k in ("学院", "campus", "山脉", "adjacency")):
        return [1.0, 0.0, 0.0, 0.2]
    if any(k in lowered for k in ("工业", "生产力", "production")):
        return [0.0, 0.0, 1.0, 0.2]
    return [0.0, 0.0, 0.0, 1.0]


def _default_rerank(docs: list[str], query: str) -> list[dict]:
    scored = []
    for i, doc in enumerate(docs):
        score = 0.9 if "住房" in doc else 0.1 + 0.01 * i
        scored.append({"index": i, "relevance_score": score})
    scored.sort(key=lambda r: (-r["relevance_score"], r["index"]))
    return scored


class Gateway:
    """记录每个请求并用 MockTransport 回复的假 SiliconFlow 网关。"""

    def __init__(
        self,
        *,
        embed=None,
        rerank=None,
        fail_embed=None,
        fail_rerank=None,
        redirect: bool = False,
    ) -> None:
        self.requests: list[dict] = []
        self._lock = threading.Lock()
        self.embed = embed or _vector_for
        self.rerank = rerank or _default_rerank
        self.fail_embed = fail_embed
        self.fail_rerank = fail_rerank
        self.redirect = redirect

    def handler(self, request: httpx.Request) -> httpx.Response:
        raw = request.content
        body = json.loads(raw.decode("utf-8")) if raw else None
        record = {
            "method": request.method,
            "url": str(request.url),
            "headers": dict(request.headers),
            "body": body,
        }
        with self._lock:
            self.requests.append(record)
        path = request.url.path
        if self.redirect and path.endswith("/embeddings"):
            return httpx.Response(
                302, headers={"Location": "https://evil.example/v1/embeddings"}
            )
        if path.endswith("/embeddings"):
            if self.fail_embed is not None:
                return self.fail_embed(request, body)
            inputs = body["input"]
            data = [
                {"index": i, "embedding": self.embed(text)}
                for i, text in enumerate(inputs)
            ]
            return httpx.Response(200, json={"data": data})
        if path.endswith("/rerank"):
            if self.fail_rerank is not None:
                return self.fail_rerank(request, body)
            results = self.rerank(body["documents"], body["query"])
            return httpx.Response(200, json={"results": results})
        return httpx.Response(404, json={"error": "unexpected"})


def _install(monkeypatch, gateway: Gateway) -> None:
    transport = httpx.MockTransport(gateway.handler)

    def factory(timeout):
        return httpx.Client(transport=transport, follow_redirects=False, timeout=timeout)

    monkeypatch.setattr(retrieval, "_new_client", factory)


def _set_cloud(monkeypatch, *, base: str = CLOUD_BASE, key: str = SECRET) -> str:
    monkeypatch.setenv(retrieval.ENV_BASE_URL, base)
    monkeypatch.setenv(retrieval.ENV_API_KEY, key)
    return key


@pytest.fixture(autouse=True)
def _hermetic_env(monkeypatch):
    for name in (
        retrieval.ENV_BASE_URL,
        retrieval.ENV_API_KEY,
        retrieval.ENV_EMBED_MODEL,
        retrieval.ENV_RERANK_MODEL,
        *retrieval.ENV_RERANK_DISABLE,
    ):
        monkeypatch.delenv(name, raising=False)
    retrieval.clear_embedding_cache()
    yield
    retrieval.clear_embedding_cache()


# ---------------------------------------------------------------------------
# 本地排序
# ---------------------------------------------------------------------------


def test_local_chinese_ngram_ranks_matching_card_first():
    cards = _cards()
    before = json.dumps(cards, ensure_ascii=False, sort_keys=True)
    out = retrieval.search(cards, "学院应该放在哪里才能吃到山脉相邻加成？")

    assert out["mode"] == "local"
    assert out["warnings"] == []
    assert out["results"][0]["id"] == "campus"
    scores = [r["score"] for r in out["results"]]
    assert all(isinstance(s, float) and s > 0 for s in scores)
    assert scores == sorted(scores, reverse=True)
    assert len(out["results"]) <= 5
    # 原卡片不被改写；额外字段原样保留（浅拷贝，同一嵌套对象）
    assert json.dumps(cards, ensure_ascii=False, sort_keys=True) == before
    assert all("score" not in c for c in cards)
    assert out["results"][0]["extra"] is cards[0]["extra"]
    assert out["results"][0]["extra"] == {
        "nested": [1, 2, 3],
        "note": "EXTRA_SENTINEL_CAMPUS",
    }
    assert out["results"][0]["title"] == cards[0]["title"]


def test_local_english_word_ranking():
    out = retrieval.search(_cards(), "Campus adjacency from mountains")
    assert out["mode"] == "local"
    assert out["warnings"] == []
    assert out["results"][0]["id"] == "english"
    assert out["results"][0]["score"] > 0


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("使徒 神学论战 传播宗教", "religion"),
        ("工业区 矿山 采石场 生产力", "industry"),
        ("国家公园 巨作 旅游业绩", "tourism"),
        ("住房 宜居度 水源", "housing"),
    ],
)
def test_local_topic_and_signals_queries(query, expected):
    out = retrieval.search(_cards(), query)
    assert out["results"], query
    assert out["results"][0]["id"] == expected


def test_local_single_cjk_char_query_uses_unigram():
    out = retrieval.search(_cards(), "河")
    ids = [r["id"] for r in out["results"]]
    # “河”只出现在 industry（运河）与 housing（沿河）的建议里；同分按原下标稳定
    assert ids == ["industry", "housing"]
    assert out["results"][0]["score"] == pytest.approx(out["results"][1]["score"])


def test_local_ties_keep_input_order_and_limit_applies():
    cards = [
        {
            "id": "b",
            "title": "粮食增长",
            "topic": "食物",
            "signals": ["粮食"],
            "advice": "建农场。",
            "stop": "无。",
        },
        {
            "id": "a",
            "title": "粮食增长",
            "topic": "食物",
            "signals": ["粮食"],
            "advice": "建农场。",
            "stop": "无。",
        },
        {
            "id": "other",
            "title": "海军",
            "topic": "军事",
            "signals": ["船"],
            "advice": "造战列舰。",
            "stop": "无。",
        },
    ]
    one = retrieval.search(cards, "粮食", limit=1)
    assert [r["id"] for r in one["results"]] == ["b"]
    two = retrieval.search(cards, "粮食", limit=2)
    assert [r["id"] for r in two["results"]] == ["b", "a"]
    assert two["results"][0]["score"] == two["results"][1]["score"]


def test_local_no_match_returns_empty_results():
    out = retrieval.search(_cards(), "quantum blockchain zebra")
    assert out == {"mode": "local", "results": [], "warnings": []}


def test_empty_inputs_and_zero_limit():
    cards = _cards()
    assert retrieval.search([], "学院") == {
        "mode": "local",
        "results": [],
        "warnings": [],
    }
    blank = retrieval.search(cards, "   \n\t ")
    assert blank["mode"] == "local"
    assert blank["results"] == []
    assert blank["warnings"]  # 空 query 提示
    assert retrieval.search(cards, "学院", limit=0) == {
        "mode": "local",
        "results": [],
        "warnings": [],
    }


def test_missing_fields_tolerated_and_existing_score_overridden():
    card = {"id": "m", "title": "港口与灯塔", "custom": [1, 2], "score": "old"}
    out = retrieval.search([card], "灯塔")
    result = out["results"][0]
    assert result["id"] == "m"
    assert isinstance(result["score"], float) and result["score"] > 0
    assert result["custom"] == [1, 2]
    assert card["score"] == "old"  # 输入不被改写


@pytest.mark.parametrize(
    "kwargs",
    [
        {"cards": "not-a-list", "query": "学院"},
        {"cards": [1, 2], "query": "学院"},
        {"cards": [], "query": 123},
        {"cards": [], "query": "学院", "limit": "5"},
        {"cards": [], "query": "学院", "limit": True},
    ],
)
def test_type_errors(kwargs):
    with pytest.raises(TypeError):
        retrieval.search(**kwargs)


def test_value_limits():
    with pytest.raises(ValueError):
        retrieval.search([], "学院", limit=-1)
    with pytest.raises(ValueError):
        retrieval.search([], "学院", limit=retrieval.MAX_LIMIT + 1)
    with pytest.raises(ValueError):
        retrieval.search([], "学" * (retrieval.MAX_QUERY_CHARS + 1))
    with pytest.raises(ValueError):
        retrieval.search([{"id": "x"}] * (retrieval.MAX_CARDS + 1), "学院")
    with pytest.raises(ValueError):
        retrieval.search([{"id": "big", "title": "学" * (retrieval.MAX_CARD_CHARS + 1)}], "学院")


def test_boundary_sizes_accepted():
    cards = [{"id": "x", "title": "学", "topic": "", "signals": [], "advice": "", "stop": ""}]
    out = retrieval.search(cards, "学", limit=1)
    assert out["results"][0]["score"] > 0
    # 恰好等于上限也接受
    cards = _cards()
    query = "学" * retrieval.MAX_QUERY_CHARS
    assert retrieval.search(cards, query)["mode"] == "local"


# ---------------------------------------------------------------------------
# 开关与环境：不该出网时绝不出网
# ---------------------------------------------------------------------------


def test_semantic_false_never_touches_network(monkeypatch):
    _set_cloud(monkeypatch)

    def explode(timeout):
        raise AssertionError("semantic=False 不应创建客户端")

    monkeypatch.setattr(retrieval, "_new_client", explode)
    out = retrieval.search(_cards(), "学院在哪里")
    assert out["mode"] == "local"
    assert out["warnings"] == []


@pytest.mark.parametrize("flag", [1, 0, "true", "yes", [1], {"a": 1}, None])
def test_only_boolean_true_enables_semantic(monkeypatch, flag):
    _set_cloud(monkeypatch)

    def explode(timeout):
        raise AssertionError("semantic 不是布尔 True 时不应创建客户端")

    monkeypatch.setattr(retrieval, "_new_client", explode)
    out = retrieval.search(_cards(), "学院在哪里", semantic=flag)
    assert out["mode"] == "local"
    assert out["warnings"] == []


@pytest.mark.parametrize(
    ("base", "key"),
    [
        (None, SECRET),
        (CLOUD_BASE, None),
        ("", SECRET),
        (CLOUD_BASE, "   "),
        ("   ", SECRET),
    ],
)
def test_semantic_true_without_full_config_falls_back_local(monkeypatch, base, key):
    if base is not None:
        monkeypatch.setenv(retrieval.ENV_BASE_URL, base)
    if key is not None:
        monkeypatch.setenv(retrieval.ENV_API_KEY, key)

    def explode(timeout):
        raise AssertionError("配置不全不应创建客户端")

    monkeypatch.setattr(retrieval, "_new_client", explode)
    out = retrieval.search(_cards(), "学院在哪里", semantic=True)
    assert out["mode"] == "local"
    assert out["results"][0]["id"] == "campus"
    assert any("回退本地" in w for w in out["warnings"])
    baseline = retrieval.search(_cards(), "学院在哪里")
    assert out["results"] == baseline["results"]
    assert SECRET not in " ".join(out["warnings"])


@pytest.mark.parametrize(
    "base",
    [
        "http://api.siliconflow.cn",
        "ftp://api.siliconflow.cn",
        "https://user:pass@api.siliconflow.cn",
        "https://api.siliconflow.cn/v1?x=1",
        "https://api.siliconflow.cn/v1#frag",
        "https://api.siliconflow.cn/v1/../evil",
        "not a url",
    ],
)
def test_invalid_base_url_falls_back_without_request(monkeypatch, base):
    monkeypatch.setenv(retrieval.ENV_BASE_URL, base)
    monkeypatch.setenv(retrieval.ENV_API_KEY, SECRET)

    def explode(timeout):
        raise AssertionError("非法 base URL 不应创建客户端")

    monkeypatch.setattr(retrieval, "_new_client", explode)
    out = retrieval.search(_cards(), "学院", semantic=True)
    assert out["mode"] == "local"
    assert any("回退本地" in w for w in out["warnings"])


@pytest.mark.parametrize(
    "base",
    [
        "http://localhost:8000",
        "http://127.0.0.1:8000/v1",
        "http://[::1]:8000",
    ],
)
def test_http_allowed_for_loopback_only(monkeypatch, base):
    gateway = Gateway()
    _install(monkeypatch, gateway)
    monkeypatch.setenv(retrieval.ENV_BASE_URL, base)
    monkeypatch.setenv(retrieval.ENV_API_KEY, SECRET)
    monkeypatch.setenv(retrieval.ENV_RERANK_MODEL, "off")
    out = retrieval.search(_cards(), "学院", semantic=True)
    assert out["mode"] == "hybrid", out["warnings"]
    expected = (
        base + "/embeddings" if base.endswith("/v1") else base + "/v1/embeddings"
    )
    assert gateway.requests[0]["url"] == expected


# ---------------------------------------------------------------------------
# 语义路径：请求形状、混合排序与重排
# ---------------------------------------------------------------------------


def test_semantic_hybrid_calls_embeddings_and_rerank(monkeypatch):
    cards = _cards()
    gateway = Gateway()
    _install(monkeypatch, gateway)
    key = _set_cloud(monkeypatch)

    out = retrieval.search(cards, "  学院应该放在哪里  ", semantic=True)
    assert out["mode"] == "hybrid"
    assert out["warnings"] == []
    # 重排（假服务把含“住房”的卡打 0.9）推翻本地/向量顺序
    assert out["results"][0]["id"] == "housing"
    assert out["results"][0]["score"] == pytest.approx(0.9)
    assert len(out["results"]) == 5
    scores = [r["score"] for r in out["results"]]
    assert scores == sorted(scores, reverse=True)
    # 结果保留额外字段且是拷贝
    by_id = {r["id"]: r for r in out["results"]}
    assert by_id["housing"]["extra"] is cards[3]["extra"]
    assert all(r["id"] != "campus" or r["extra"] is cards[0]["extra"] for r in out["results"])

    embed_reqs = [r for r in gateway.requests if r["url"].endswith("/embeddings")]
    rerank_reqs = [r for r in gateway.requests if r["url"].endswith("/rerank")]
    assert len(embed_reqs) == 2
    assert len(rerank_reqs) == 1

    first = embed_reqs[0]
    assert first["method"] == "POST"
    assert first["url"] == f"{CLOUD_BASE}/v1/embeddings"
    assert first["headers"]["authorization"] == f"Bearer {key}"
    assert first["body"]["model"] == "BAAI/bge-m3"
    assert first["body"]["input"] == ["学院应该放在哪里"]  # 两侧空白已去掉
    assert first["body"]["encoding_format"] == "float"
    assert len(embed_reqs[1]["body"]["input"]) == len(cards)
    assert embed_reqs[1]["body"]["model"] == "BAAI/bge-m3"

    rr = rerank_reqs[0]
    assert rr["url"] == f"{CLOUD_BASE}/v1/rerank"
    assert rr["headers"]["authorization"] == f"Bearer {key}"
    assert rr["body"]["model"] == "BAAI/bge-reranker-v2-m3"
    assert rr["body"]["query"] == "学院应该放在哪里"
    assert rr["body"]["top_n"] == len(rr["body"]["documents"])
    assert rr["body"]["return_documents"] is False
    docs = rr["body"]["documents"]
    assert len(docs) == len(cards)  # limit=5 → max(20,10)=20 → 6 张卡全部进池
    assert all(len(d) <= retrieval.REMOTE_DOC_CHARS for d in docs)
    assert any("学院相邻规划" in d for d in docs)

    # 只发送 query 与约定文本字段：id、额外字段、key 都不进请求体
    for record in gateway.requests:
        assert "id" not in record["body"]
    blob = json.dumps([r["body"] for r in gateway.requests], ensure_ascii=False)
    for sentinel in (
        "EXTRA_SENTINEL_CAMPUS",
        "EXTRA_SENTINEL_INDUSTRY",
        "EXTRA_SENTINEL_HOUSING",
        "EXTRA_SENTINEL_RELIGION",
        "EXTRA_SENTINEL_ENGLISH",
    ):
        assert sentinel not in blob
    assert key not in blob
    assert "nested" not in blob


def test_semantic_recall_works_with_zero_lexical_overlap(monkeypatch):
    gateway = Gateway()
    _install(monkeypatch, gateway)
    _set_cloud(monkeypatch)
    monkeypatch.setenv(retrieval.ENV_RERANK_MODEL, "off")

    out = retrieval.search(_cards(), "alpha", semantic=True)
    assert out["mode"] == "hybrid"
    assert out["warnings"] == []
    # 本地零命中 → 分数完全来自 0.6 * 余弦；religion 向量相同 → 0.6
    assert out["results"][0]["id"] == "religion"
    assert out["results"][0]["score"] == pytest.approx(0.6)
    assert len(gateway.requests) == 2
    assert all(r["url"].endswith("/embeddings") for r in gateway.requests)
    # 没有重排请求（关闭重排）
    assert not any(r["url"].endswith("/rerank") for r in gateway.requests)
    # 本地路径对同一 query 是空的，说明结果确实来自向量召回
    assert retrieval.search(_cards(), "alpha") == {
        "mode": "local",
        "results": [],
        "warnings": [],
    }


def test_document_vectors_are_cached_across_calls(monkeypatch):
    gateway = Gateway()
    _install(monkeypatch, gateway)
    _set_cloud(monkeypatch)
    monkeypatch.setenv(retrieval.ENV_RERANK_MODEL, "off")

    first = retrieval.search(_cards(), "学院在哪里", semantic=True)
    assert len(gateway.requests) == 2  # query + 文档批次（重排已关）
    second = retrieval.search(_cards(), "学院在哪里", semantic=True)
    # 第二次只需重新嵌入 query；文档向量全部命中缓存
    assert len(gateway.requests) == 3
    doc_batches = [
        r
        for r in gateway.requests
        if r["url"].endswith("/embeddings") and len(r["body"]["input"]) > 1
    ]
    assert len(doc_batches) == 1
    assert any("山脉" in t for t in doc_batches[0]["body"]["input"])
    assert first["results"] == second["results"]
    assert len(retrieval._VECTOR_CACHE) == 6


def test_cache_is_partitioned_by_model(monkeypatch):
    gateway = Gateway()
    _install(monkeypatch, gateway)
    _set_cloud(monkeypatch)
    monkeypatch.setenv(retrieval.ENV_RERANK_MODEL, "off")

    retrieval.search(_cards(), "学院", semantic=True)
    monkeypatch.setenv(retrieval.ENV_EMBED_MODEL, "custom/embed-v2")
    retrieval.search(_cards(), "学院", semantic=True)

    doc_batches = [
        r
        for r in gateway.requests
        if r["url"].endswith("/embeddings") and len(r["body"]["input"]) > 1
    ]
    assert len(doc_batches) == 2
    assert doc_batches[0]["body"]["model"] == "BAAI/bge-m3"
    assert doc_batches[1]["body"]["model"] == "custom/embed-v2"
    assert len(retrieval._VECTOR_CACHE) == 12


def test_cache_and_search_are_thread_safe(monkeypatch):
    gateway = Gateway()
    _install(monkeypatch, gateway)
    _set_cloud(monkeypatch)
    monkeypatch.setenv(retrieval.ENV_RERANK_MODEL, "off")

    workers = 8
    barrier = threading.Barrier(workers)

    def work(_index):
        barrier.wait(timeout=10)
        return retrieval.search(_cards(), "学院 山脉 使徒", semantic=True)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        outputs = list(pool.map(work, range(workers)))

    reference = [r["id"] for r in outputs[0]["results"]]
    assert reference
    for out in outputs:
        assert out["mode"] == "hybrid"
        assert [r["id"] for r in out["results"]] == reference
        assert all(isinstance(r["score"], float) for r in out["results"])
    # 并发下每个文档键最终都在缓存里，且没有重复/损坏
    assert len(retrieval._VECTOR_CACHE) == 6
    for out in outputs:
        for r in out["results"]:
            assert 0.0 <= r["score"] <= 1.0


# ---------------------------------------------------------------------------
# 重排失败/不完整与关闭开关
# ---------------------------------------------------------------------------


def test_rerank_http_error_falls_back_to_local(monkeypatch):
    def fail_rerank(request, body):
        return httpx.Response(500, json={"message": f"boom {SECRET}"})

    gateway = Gateway(fail_rerank=fail_rerank)
    _install(monkeypatch, gateway)
    _set_cloud(monkeypatch)
    out = retrieval.search(_cards(), "学院应该放在哪里", semantic=True)
    baseline = retrieval.search(_cards(), "学院应该放在哪里")

    assert out["mode"] == "local"
    assert out["results"] == baseline["results"]
    assert any(
        "重排不可用" in w and "HTTP 500" in w and "回退本地" in w
        for w in out["warnings"]
    )
    joined = " ".join(out["warnings"])
    assert SECRET not in joined and "boom" not in joined
    # 重排确实被尝试过，但不在失败后重试
    assert len([r for r in gateway.requests if r["url"].endswith("/rerank")]) == 1


def test_incomplete_rerank_results_fall_back_to_local(monkeypatch):
    query = "学院 山脉 使徒 宗教 住房"
    partial = Gateway(rerank=lambda docs, q: [{"index": 2, "relevance_score": 0.99}])
    _install(monkeypatch, partial)
    _set_cloud(monkeypatch)
    out = retrieval.search(_cards(), query, limit=6, semantic=True)
    local_baseline = retrieval.search(_cards(), query, limit=6)

    assert out["mode"] == "local"
    assert out["results"] == local_baseline["results"]
    assert any("重排不可用" in w and "回退本地" in w for w in out["warnings"])
    rerank_calls = [r for r in partial.requests if r["url"].endswith("/rerank")]
    assert len(rerank_calls) == 1


def test_rerank_disabled_via_off_words_and_disable_flags(monkeypatch):
    gateway = Gateway()
    _install(monkeypatch, gateway)
    _set_cloud(monkeypatch)

    for value in ("off", "none", "0", "false", "disabled", ""):
        before = len(gateway.requests)
        monkeypatch.setenv(retrieval.ENV_RERANK_MODEL, value)
        out = retrieval.search(_cards(), "学院", semantic=True)
        new = gateway.requests[before:]
        assert out["mode"] == "hybrid", value
        assert new, value
        assert all(r["url"].endswith("/embeddings") for r in new), value
        assert out["warnings"] == []

    monkeypatch.setenv(retrieval.ENV_RERANK_MODEL, "custom/rerank-v1")
    for flag in retrieval.ENV_RERANK_DISABLE:
        monkeypatch.setenv(flag, "1")
        before = len(gateway.requests)
        out = retrieval.search(_cards(), "学院", semantic=True)
        new = gateway.requests[before:]
        assert out["mode"] == "hybrid"
        assert all(r["url"].endswith("/embeddings") for r in new)
        monkeypatch.delenv(flag)


def test_model_env_overrides(monkeypatch):
    gateway = Gateway()
    _install(monkeypatch, gateway)
    _set_cloud(monkeypatch)
    monkeypatch.setenv(retrieval.ENV_EMBED_MODEL, "custom/embed-v2")
    monkeypatch.setenv(retrieval.ENV_RERANK_MODEL, "custom/rerank-v1")

    out = retrieval.search(_cards(), "学院", semantic=True)
    assert out["mode"] == "hybrid"
    embeds = [r for r in gateway.requests if r["url"].endswith("/embeddings")]
    reranks = [r for r in gateway.requests if r["url"].endswith("/rerank")]
    assert embeds and all(r["body"]["model"] == "custom/embed-v2" for r in embeds)
    assert reranks and all(r["body"]["model"] == "custom/rerank-v1" for r in reranks)


@pytest.mark.parametrize(
    "base",
    [
        "https://api.siliconflow.cn",
        "https://api.siliconflow.cn/",
        "https://api.siliconflow.cn/v1",
        "https://api.siliconflow.cn/v1/",
    ],
)
def test_base_url_variants_do_not_double_v1(monkeypatch, base):
    gateway = Gateway()
    _install(monkeypatch, gateway)
    _set_cloud(monkeypatch, base=base)
    out = retrieval.search(_cards(), "学院", limit=2, semantic=True)
    assert out["mode"] == "hybrid", out["warnings"]
    urls = [r["url"] for r in gateway.requests]
    assert urls[0] == f"{CLOUD_BASE}/v1/embeddings"
    assert f"{CLOUD_BASE}/v1/rerank" in urls
    assert all("/v1/v1/" not in u for u in urls)
    assert len(out["results"]) == 2


# ---------------------------------------------------------------------------
# 嵌入失败、超时、重定向、响应过大与响应校验
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", [400, 401, 429, 500, 503])
def test_embedding_http_error_falls_back_to_local(monkeypatch, status):
    def fail_embed(request, body):
        return httpx.Response(status, json={"message": f"bad key {SECRET}"})

    gateway = Gateway(fail_embed=fail_embed)
    _install(monkeypatch, gateway)
    _set_cloud(monkeypatch)

    out = retrieval.search(_cards(), "学院应该放在哪里", semantic=True)
    assert out["mode"] == "local"
    assert any(
        "向量召回不可用" in w and f"HTTP {status}" in w for w in out["warnings"]
    )
    joined = " ".join(out["warnings"])
    assert SECRET not in joined and "bad key" not in joined
    baseline = retrieval.search(_cards(), "学院应该放在哪里")
    assert out["results"] == baseline["results"]
    assert len(gateway.requests) == 1  # 嵌入失败后不再尝试重排
    assert not any(r["url"].endswith("/rerank") for r in gateway.requests)


def test_redirect_is_not_followed(monkeypatch):
    gateway = Gateway(redirect=True)
    _install(monkeypatch, gateway)
    _set_cloud(monkeypatch)

    out = retrieval.search(_cards(), "学院", semantic=True)
    assert out["mode"] == "local"
    assert any("302" in w and "重定向" in w for w in out["warnings"])
    assert len(gateway.requests) == 1  # 未跟随到 Location


def test_timeout_is_sanitized_and_falls_back(monkeypatch):
    def timeout_embed(request, body):
        raise httpx.ReadTimeout(f"timed out contacting {SECRET}", request=request)

    gateway = Gateway(fail_embed=timeout_embed)
    _install(monkeypatch, gateway)
    _set_cloud(monkeypatch)

    out = retrieval.search(_cards(), "学院", semantic=True)
    assert out["mode"] == "local"
    assert any("向量召回不可用" in w and "超时" in w for w in out["warnings"])
    joined = " ".join(out["warnings"])
    assert SECRET not in joined and "timed out" not in joined


def test_remote_budget_exhaustion_falls_back_without_request(monkeypatch):
    gateway = Gateway()
    _install(monkeypatch, gateway)
    _set_cloud(monkeypatch)
    monkeypatch.setattr(retrieval, "REMOTE_BUDGET_SECONDS", -1.0)

    out = retrieval.search(_cards(), "学院", semantic=True)
    assert out["mode"] == "local"
    assert any("超时" in w for w in out["warnings"])
    assert gateway.requests == []


def test_oversized_embedding_response_is_rejected(monkeypatch):
    huge = b" " * (retrieval.MAX_EMBED_RESPONSE_BYTES + 1)

    gateway = Gateway(fail_embed=lambda request, body: httpx.Response(200, content=huge))
    _install(monkeypatch, gateway)
    _set_cloud(monkeypatch)

    out = retrieval.search(_cards(), "学院", semantic=True)
    assert out["mode"] == "local"
    assert any("响应过大" in w for w in out["warnings"])


def _ok_item(index: int) -> dict:
    return {"index": index, "embedding": [1.0, 0.0, 0.0, 0.0]}


def _embed_case_payloads() -> dict:
    def duplicate_index(n: int):
        if n == 1:
            return {"data": [_ok_item(0)]}
        items = [_ok_item(0), _ok_item(0)]
        items += [_ok_item(i) for i in range(2, n)]
        return {"data": items}

    raw_headers = {"content-type": "application/json"}
    return {
        "top_level_list": lambda n: [],
        "missing_data": lambda n: {"embedding": [1.0, 0.0]},
        "data_not_list": lambda n: {"data": "x"},
        "item_not_dict": lambda n: {"data": ["x"] * n},
        "short_count": lambda n: {"data": [_ok_item(i) for i in range(max(0, n - 1))]},
        "extra_count": lambda n: {"data": [_ok_item(i) for i in range(n + 1)]},
        "duplicate_index": duplicate_index,
        "out_of_range": lambda n: {"data": [_ok_item(n) for _ in range(n)]},
        "negative_index": lambda n: {"data": [_ok_item(-1) for _ in range(n)]},
        "bool_index": lambda n: {
            "data": [{"index": i == 0, "embedding": [1.0, 0.0]} for i in range(n)]
        },
        "missing_index": lambda n: {
            "data": [{"embedding": [1.0, 0.0]} for _ in range(n)]
        },
        "string_index": lambda n: {
            "data": [{"index": "0", "embedding": [1.0, 0.0]} for _ in range(n)]
        },
        "empty_vector": lambda n: {
            "data": [{"index": i, "embedding": []} for i in range(n)]
        },
        "vector_not_list": lambda n: {
            "data": [{"index": i, "embedding": "1,0"} for i in range(n)]
        },
        "zero_vector": lambda n: {
            "data": [{"index": i, "embedding": [0.0, 0.0]} for i in range(n)]
        },
        "string_value": lambda n: {
            "data": [{"index": i, "embedding": [1.0, "x"]} for i in range(n)]
        },
        "bool_value": lambda n: {
            "data": [{"index": i, "embedding": [1.0, True]} for i in range(n)]
        },
        "oversized_value": lambda n: {
            "data": [{"index": i, "embedding": [1e7, 1.0]} for i in range(n)]
        },
        "too_many_dimensions": lambda n: {
            "data": [
                {
                    "index": i,
                    "embedding": [0.1] * (retrieval.MAX_EMBED_DIMENSIONS + 1),
                }
                for i in range(n)
            ]
        },
        "dimension_mismatch": lambda n: {
            "data": [
                {"index": i, "embedding": ([1.0, 0.0] if i == 0 else [1.0, 0.0, 0.0])}
                for i in range(n)
            ]
        },
        "nan_value_raw": lambda n: httpx.Response(
            200,
            content=b'{"data":[{"index":0,"embedding":[NaN,0.0]}]}',
            headers=raw_headers,
        ),
        "inf_value_raw": lambda n: httpx.Response(
            200,
            content=b'{"data":[{"index":0,"embedding":[Infinity,0.0]}]}',
            headers=raw_headers,
        ),
        "not_json": lambda n: httpx.Response(200, content=b"<html>oops</html>"),
    }


_EMBED_CASES = _embed_case_payloads()


@pytest.mark.parametrize("case", sorted(_EMBED_CASES))
def test_invalid_embedding_payloads_fall_back_to_local(monkeypatch, case):
    builder = _EMBED_CASES[case]

    def bad_embed(request, body):
        result = builder(len(body["input"]))
        if isinstance(result, httpx.Response):
            return result
        return httpx.Response(200, json=result)

    gateway = Gateway(fail_embed=bad_embed)
    _install(monkeypatch, gateway)
    _set_cloud(monkeypatch)

    out = retrieval.search(_cards(), "学院应该放在哪里", semantic=True)
    assert out["mode"] == "local", case
    assert any("向量召回不可用" in w for w in out["warnings"]), (case, out["warnings"])
    assert SECRET not in " ".join(out["warnings"])
    assert not any(r["url"].endswith("/rerank") for r in gateway.requests), case
    baseline = retrieval.search(_cards(), "学院应该放在哪里")
    assert out["results"] == baseline["results"], case


_BAD_RERANK_PAYLOADS = [
    {"results": []},
    {"results": "not-a-list"},
    {"no_results": []},
    {"results": [{"index": 999, "relevance_score": 0.5}]},
    {"results": [{"index": -1, "relevance_score": 0.5}]},
    {"results": [{"index": True, "relevance_score": 0.5}]},
    {"results": [{"index": "0", "relevance_score": 0.5}]},
    {"results": [{"index": 0, "relevance_score": None}]},
    {"results": [{"index": 0, "relevance_score": "0.9"}]},
    {"results": [{"index": 0, "relevance_score": True}]},
    {"results": [{"relevance_score": 0.9}]},
    {"results": [{"index": 0}]},
    {"results": [{"index": 0, "relevance_score": 0.5}] * 7},  # 多于 6 个候选
    {"results": [{"index": 0, "relevance_score": 1e9}]},
]


@pytest.mark.parametrize("payload", _BAD_RERANK_PAYLOADS)
def test_invalid_rerank_payloads_fall_back_to_local(monkeypatch, payload):
    bad = Gateway(fail_rerank=lambda request, body: httpx.Response(200, json=payload))
    _install(monkeypatch, bad)
    _set_cloud(monkeypatch)
    out = retrieval.search(_cards(), "学院应该放在哪里", semantic=True)
    baseline = retrieval.search(_cards(), "学院应该放在哪里")

    assert out["mode"] == "local", payload
    assert out["results"] == baseline["results"], payload
    assert out["warnings"], payload
    assert any("重排" in w and "回退本地" in w for w in out["warnings"]), payload


def test_nan_rerank_score_is_rejected(monkeypatch):
    def nan_rerank(request, body):
        return httpx.Response(
            200,
            content=b'{"results":[{"index":0,"relevance_score":NaN}]}',
            headers={"content-type": "application/json"},
        )

    gateway = Gateway(fail_rerank=nan_rerank)
    _install(monkeypatch, gateway)
    _set_cloud(monkeypatch)
    out = retrieval.search(_cards(), "学院应该放在哪里", semantic=True)
    baseline = retrieval.search(_cards(), "学院应该放在哪里")

    assert out["mode"] == "local"
    assert out["results"] == baseline["results"]
    assert any("重排" in w and "回退本地" in w for w in out["warnings"])
