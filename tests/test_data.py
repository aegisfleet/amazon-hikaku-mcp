"""Offline unit tests for the data layer (no network)."""

import asyncio

from amazon_hikaku_mcp.data import (
    DataStore,
    build_catalog_products,
    build_deals,
    build_products,
    catalog_shard_key,
    catalog_summary,
    extract_asin,
    nfkc,
    normalize_catalog_record,
)

INDEX = [
    {
        "asin": "B000TEST01",
        "title": "テスト ワイヤレスイヤホン",
        "categories": ["ワイヤレスイヤホン"],
        "summary": "テスト用イヤホン",
        "price_value": 5980,
        "score": 92,
        "image": "https://example.com/i.jpg",
        "in_stock": True,
        "availability": "在庫あり。",
        "last_investigated": "2026-11-22T00:00:00+09:00",
        "specs": "driver:11mm",
        "specs_json": {"ドライバー": "11mm"},
        "permalink": "/b000test01/",
    },
    {
        "asin": "B000TEST02",
        "title": "格安ケーブル",
        "categories": ["USBケーブル"],
        "summary": "買い合わせ用",
        "price_value": 480,
        "score": 70,
        "image": "",
        "in_stock": True,
        "availability": "在庫あり。",
        "last_investigated": "2026-11-22T00:00:00+09:00",
        "specs_json": "{}",
        "permalink": "/b000test02/",
    },
]
SUMMARY = [
    {"asin": "B000TEST01", "brand": "Anker", "category": "ワイヤレスイヤホン", "price": 5980, "score": 92},
    {"asin": "B000TEST02", "brand": "エレコム", "category": "USBケーブル", "price": 480, "score": 70},
]
DEALS = [
    {
        "asin": "B000TEST01",
        "title": "テスト ワイヤレスイヤホン",
        "brand": "Anker",
        "category": "ワイヤレスイヤホン",
        "priceRaw": 3980,
        "score": 92,
        "inStock": True,
        "savingsPercentage": 33,
        "dealBadge": "タイムセール",
        "lastInvestigated": "2026-11-22T00:00:00+09:00",
    }
]


def make_store() -> DataStore:
    store = DataStore()
    store.products = build_products(INDEX, SUMMARY, None)
    store.by_asin = {p["asin"]: p for p in store.products}
    store.deals = build_deals(DEALS)
    store.categorygroups = {
        "オーディオ": {"slug": "audio", "categories": ["ワイヤレスイヤホン"]},
        "PC周辺": {"slug": "pc", "categories": ["USBケーブル"]},
    }
    store.brandgroups = [
        {"name": "Anker", "slug": "anker", "pattern": __import__("re").compile("^Anker$")},
    ]
    for p in store.products:
        p["brand_group"] = store.brand_group_of(p["brand"])
    return store


def test_nfkc():
    assert nfkc("Ｗｉｒｅｌｅｓｓ") == "wireless"
    assert nfkc("イヤホン") == "イヤホン"


def test_product_summary_has_ready_made_citation():
    from amazon_hikaku_mcp.data import product_summary

    store = make_store()
    summary = product_summary(store.by_asin["B000TEST01"])
    assert summary["citation"] == "[詳細レポート](https://www.amazon-hikaku.com/b000test01/)"
    assert summary["detail_url"].endswith("/b000test01/")
    assert summary["score_label"] == "独自スコア 92点"
    assert summary["price_label"] == "参考価格 5,980円（データ更新時点）"
    env = store.envelope(products=[summary])
    assert "citation" in env["citation_note"]
    assert "score_label" in env["display_note"]


def test_brand_joined_from_summary():
    store = make_store()
    assert store.by_asin["B000TEST01"]["brand"] == "Anker"


def test_search_fullwidth_query_and_filters():
    store = make_store()
    hits = store.search(query="ワイヤレス", min_score=80)
    assert [h["asin"] for h in hits] == ["B000TEST01"]
    assert store.search(min_score=95) == []


def test_category_expansion_by_parent_and_slug():
    store = make_store()
    assert [h["asin"] for h in store.search(category="オーディオ", min_score=0)] == ["B000TEST01"]
    assert [h["asin"] for h in store.search(category="pc", min_score=0)] == ["B000TEST02"]


def test_brand_group_filter():
    store = make_store()
    assert [h["asin"] for h in store.search(brand="anker", min_score=0)] == ["B000TEST01"]


def test_search_page_total_and_facets():
    store = make_store()
    page = store.search_page(min_score=0)
    assert page["total"] == 2
    assert len(page["items"]) == 2
    facets = page["facets"]
    assert facets["price_min"] == 480
    assert facets["price_max"] == 5980
    assert facets["score_ge_80"] == 1
    assert {b["brand"] for b in facets["brands"]} == {"Anker", "エレコム"}
    limited = store.search_page(min_score=0, limit=1)
    assert limited["total"] == 2
    assert len(limited["items"]) == 1


def test_bargain_price_cap():
    store = make_store()
    hits = store.search(max_price=2000, min_score=0)
    assert [h["asin"] for h in hits] == ["B000TEST02"]


def test_badge_matching_and_census():
    from amazon_hikaku_mcp.data import badge_census, badge_matches

    assert badge_matches("プライム会員限定セール", "プライム")
    assert badge_matches("ブラックフライデーセール", "ブラックフライデー")
    assert not badge_matches("タイムセール", "ブラックフライデー")
    assert badge_matches("タイムセール", None)
    census = badge_census(build_deals(DEALS))
    assert census == [{"badge": "タイムセール", "count": 1}]


def test_deals_normalized_snake_case():
    deals = build_deals(DEALS)
    assert deals[0]["savings_percentage"] == 33
    assert deals[0]["price"] == 3980
    assert deals[0]["detail_url"].endswith("/b000test01/")


def test_ensure_fresh_no_network_when_loaded():
    store = make_store()
    store._loaded_at = __import__("time").time()
    asyncio.run(store.ensure_fresh())  # must not raise / fetch


# --- improvement regression tests (2026-11-22 third-party review) -----------

import re as _re

from amazon_hikaku_mcp.data import (
    deal_summary,
    parse_rationale,
    token_matches,
)

INDEX2 = [
    {
        "asin": "B000SONY01", "title": "SONY ワイヤレスイヤホン WF-1000X",
        "categories": ["ワイヤレスイヤホン"],
        "summary": "ノイズキャンセリング対応のフラッグシップ",
        "price_value": 30000, "score": 95, "image": "", "in_stock": True,
        "availability": "在庫あり。", "last_investigated": "2026-11-20T00:00:00+09:00",
        "specs_json": {},
    },
    {
        "asin": "B000POW001", "title": "大容量モバイルバッテリー 20000mAh",
        "categories": ["モバイルバッテリー"], "summary": "スマホ充電用",
        "price_value": 5000, "score": 88, "image": "", "in_stock": True,
        "availability": "在庫あり。", "last_investigated": "2026-11-20T00:00:00+09:00",
        "specs_json": {},
    },
    {
        "asin": "B000POUCH1", "title": "ガジェットポーチ",
        "categories": ["ガジェットポーチ"],
        "summary": "モバイルバッテリーを収納できるポーチ",
        "price_value": 500, "score": 75, "image": "", "in_stock": True,
        "availability": "在庫あり。", "last_investigated": "2026-11-20T00:00:00+09:00",
        "specs_json": {},
    },
    {
        "asin": "B000CHG001", "title": "Type-C 充電器 65W",
        "categories": ["充電器"], "summary": "USB PD対応",
        "price_value": 4000, "score": 90, "image": "", "in_stock": True,
        "availability": "在庫あり。", "last_investigated": "2026-11-20T00:00:00+09:00",
        "specs_json": {},
    },
]
SUMMARY2 = [
    {"asin": "B000SONY01", "brand": "SONY", "category": "ワイヤレスイヤホン", "price": 30000, "score": 95},
    {"asin": "B000POW001", "brand": "Anker", "category": "モバイルバッテリー", "price": 5000, "score": 88},
    {"asin": "B000POUCH1", "brand": "無印良品", "category": "ガジェットポーチ", "price": 500, "score": 75},
    {"asin": "B000CHG001", "brand": "CIO", "category": "充電器", "price": 4000, "score": 90},
]


def make_store2() -> DataStore:
    store = DataStore()
    store.products = build_products(INDEX2, SUMMARY2, None)
    store.by_asin = {p["asin"]: p for p in store.products}
    store.deals = []
    store.categorygroups = {}
    store.brandgroups = [
        {"name": "Sony", "slug": "sony", "pattern": _re.compile(r"SONY|ソニー")},
        {"name": "Anker", "slug": "anker", "pattern": _re.compile(r"^Anker$")},
    ]
    for p in store.products:
        p["brand_group"] = store.brand_group_of(p["brand"])
    return store


def test_deal_summary_has_labels_and_citation():
    store = make_store()
    summary = deal_summary(store.deals[0])
    assert summary["citation"].endswith("/b000test01/)")
    assert summary["score_label"] == "独自スコア 92点"
    assert summary["price_label"] == "参考価格 3,980円（データ更新時点）"
    assert summary["savings_percentage"] == 33
    assert summary["deal_badge"] == "タイムセール"


def test_brand_alias_katakana_finds_english_brand():
    store = make_store2()
    hits = store.search(brand="ソニー", min_score=0)
    assert [h["asin"] for h in hits] == ["B000SONY01"]
    hits = store.search(brand="Sony", min_score=0)
    assert [h["asin"] for h in hits] == ["B000SONY01"]


def test_synonym_expansion_noise_cancelling():
    store = make_store2()
    hits = store.search(query="ノイキャン", min_score=0)
    assert [h["asin"] for h in hits] == ["B000SONY01"]


def test_synonym_expansion_usb_c_type_c():
    store = make_store2()
    hits = store.search(query="USB-C 充電器", min_score=0)
    assert [h["asin"] for h in hits] == ["B000CHG001"]


def test_anc_does_not_match_inside_english_words():
    assert not token_matches("ノイキャン", "high performance model")
    assert token_matches("ノイキャン", "anc チップ搭載")


def test_relevance_sort_and_price_bucket():
    store = make_store2()
    hits = store.search(query="モバイルバッテリー", min_score=0, sort="relevance")
    assert hits[0]["asin"] == "B000POW001"
    # price_asc must not let the cheap description-only pouch jump ahead
    hits = store.search(query="モバイルバッテリー", min_score=0, sort="price_asc")
    assert hits[0]["asin"] == "B000POW001"


def test_min_price_and_pagination():
    store = make_store2()
    hits = store.search(min_score=0, min_price=1000)
    assert {h["asin"] for h in hits} == {"B000SONY01", "B000POW001", "B000CHG001"}
    page1 = store.search_page(min_score=0, limit=2, offset=0)
    page2 = store.search_page(min_score=0, limit=2, offset=2)
    assert page1["total"] == 4 and page1["has_more"]
    assert not page2["has_more"]
    assert {p["asin"] for p in page1["items"]}.isdisjoint(
        {p["asin"] for p in page2["items"]}
    )


def test_parse_rationale_pros_cons():
    pros, cons = parse_rationale(
        "[基本点: 70]\n[加点: +5] 安全性: 承認取得済み\n[減点: -3] 価格: やや高い\n[合計: 97]"
    )
    assert pros == ["安全性: 承認取得済み"]
    assert cons == ["価格: やや高い"]


def test_similar_products_same_category():
    store = make_store2()
    result = store.similar_products("B000POW001")
    assert result is not None
    assert result["items"] == []  # only one product in that category
    result = store.similar_products("B000SONY01", max_price=100)
    assert result["items"] == []
    assert store.similar_products("B000UNKNOWN") is None


def test_relaxation_suggestions():
    store = make_store2()
    suggestions = store.relaxation_suggestions(min_score=99)
    assert suggestions and suggestions[0]["relax"] == "min_score"
    assert suggestions[0]["estimated_count"] == 4


def test_envelope_notes_can_be_omitted():
    store = make_store()
    assert "citation_note" in store.envelope(products=[])
    bare = store.envelope(notes=False, parents=[])
    assert "citation_note" not in bare and "display_note" not in bare


DEALS2 = DEALS + [
    {
        "asin": "B000WATCH1", "title": "格安スマートウォッチ", "brand": "TRAUSI",
        "category": "スマートウォッチ", "priceRaw": 1999, "score": 72,
        "inStock": True, "savingsPercentage": 93, "dealBadge": "プライム会員限定セール",
        "lastInvestigated": "2026-11-22T00:00:00+09:00",
    }
]


def test_deals_query_recommended_sort_and_scoped_badges():
    store = make_store()
    store.deals = build_deals(DEALS2)
    result = store.deals_query(min_score=0, sort="recommended")
    # score-led balance: 92pt/33% (953) beats 72pt/93% (813)
    assert result["items"][0]["asin"] == "B000TEST01"
    result = store.deals_query(min_score=0, sort="savings")
    assert result["items"][0]["asin"] == "B000WATCH1"
    scoped = store.deals_query(category="スマートウォッチ", min_score=0)
    assert scoped["available_badges"] == [{"badge": "プライム会員限定セール", "count": 1}]
    assert scoped["total"] == 1
    paged = store.deals_query(min_score=0, limit=1, offset=1)
    assert paged["total"] == 2 and not paged["has_more"]
    assert paged["items"][0]["asin"] != store.deals_query(min_score=0, limit=1)["items"][0]["asin"]


# --- follow-up fixes F-1..F-5 (2026-11-22 re-verification) ------------------

INDEX3 = [
    {
        "asin": "B000TGT001", "title": "ワイヤレスイヤホン 対象商品",
        "categories": ["ワイヤレスイヤホン"], "summary": "対象",
        "price_value": 5600, "score": 95, "image": "", "in_stock": True,
        "availability": "在庫あり。", "last_investigated": "2026-11-20T00:00:00+09:00",
        "specs_json": {},
    },
    {
        "asin": "B000NEAR01", "title": "ワイヤレスイヤホン 近接A",
        "categories": ["ワイヤレスイヤホン"], "summary": "近接",
        "price_value": 3778, "score": 90, "image": "", "in_stock": True,
        "availability": "在庫あり。", "last_investigated": "2026-11-20T00:00:00+09:00",
        "specs_json": {},
    },
    {
        "asin": "B000NEAR02", "title": "ワイヤレスイヤホン 近接B",
        "categories": ["ワイヤレスイヤホン"], "summary": "近接",
        "price_value": 5990, "score": 88, "image": "", "in_stock": True,
        "availability": "在庫あり。", "last_investigated": "2026-11-20T00:00:00+09:00",
        "specs_json": {},
    },
    {
        "asin": "B000FAR001", "title": "ワイヤレスイヤホン 高級",
        "categories": ["ワイヤレスイヤホン"], "summary": "高級",
        "price_value": 27800, "score": 99, "image": "", "in_stock": True,
        "availability": "在庫あり。", "last_investigated": "2026-11-20T00:00:00+09:00",
        "specs_json": {},
    },
    {
        "asin": "B000MOBA01", "title": "モバイルバッテリー 本体",
        "categories": ["モバイルバッテリー"], "summary": "本体",
        "price_value": 4000, "score": 80, "image": "", "in_stock": True,
        "availability": "在庫あり。", "last_investigated": "2026-11-20T00:00:00+09:00",
        "specs_json": {},
    },
    {
        "asin": "B000SEAT01", "title": "ベビーカーシート",
        "categories": ["ベビーカー"], "summary": "モバイルバッテリーが付属するシート",
        "price_value": 12608, "score": 99, "image": "", "in_stock": True,
        "availability": "在庫あり。", "last_investigated": "2026-11-20T00:00:00+09:00",
        "specs_json": {},
    },
]
SUMMARY3 = [
    {"asin": a, "brand": "TestBrand", "category": c, "price": p, "score": s}
    for a, c, p, s in [
        ("B000TGT001", "ワイヤレスイヤホン", 5600, 95),
        ("B000NEAR01", "ワイヤレスイヤホン", 3778, 90),
        ("B000NEAR02", "ワイヤレスイヤホン", 5990, 88),
        ("B000FAR001", "ワイヤレスイヤホン", 27800, 99),
        ("B000MOBA01", "モバイルバッテリー", 4000, 80),
        ("B000SEAT01", "ベビーカー", 12608, 99),
    ]
]


def make_store3() -> DataStore:
    store = DataStore()
    store.products = build_products(INDEX3, SUMMARY3, None)
    store.by_asin = {p["asin"]: p for p in store.products}
    store.deals = []
    store.categorygroups = {}
    store.brandgroups = []
    for p in store.products:
        p["brand_group"] = ""
    return store


def test_f1_badges_respect_score_floor():
    store = make_store()
    store.deals = build_deals(DEALS2)
    result = store.deals_query(min_score=85, sale_type="プライム")
    assert result["total"] == 0
    # the 72-point Prime deal is below the floor, so its badge must not appear
    assert result["available_badges"] == [{"badge": "タイムセール", "count": 1}]
    everything = store.deals_query(min_score=0)
    assert sum(b["count"] for b in everything["available_badges"]) == everything["total"] == 2


def test_f2_score_sort_buckets_title_matches_first():
    store = make_store3()
    hits = store.search(query="モババ", min_score=0)  # default sort="score"
    assert hits[0]["asin"] == "B000MOBA01"  # 80pt title match
    assert hits[1]["asin"] == "B000SEAT01"  # 99pt description-only match


def test_f3_similar_products_price_neighborhood_and_total():
    store = make_store3()
    result = store.similar_products("B000TGT001", limit=5)
    assert result["total"] == 3
    assert [p["asin"] for p in result["items"]] == ["B000NEAR01", "B000NEAR02", "B000FAR001"]
    capped = store.similar_products("B000TGT001", max_price=6000)
    assert capped["total"] == 2
    assert [p["asin"] for p in capped["items"]] == ["B000NEAR01", "B000NEAR02"]


def test_f4_parse_rationale_trims_outer_parens():
    pros, cons = parse_rationale(
        "[加点: +10] (3000円台でLDAC、ANC対応)\n"
        "[加点: +5] （静音性が高い）\n"
        "[減点: -3] AIアダプティブANC (最大-52dB) の制約\n"
        "[減点: -2] (a) と (b) の両方"
    )
    assert pros == ["3000円台でLDAC、ANC対応", "静音性が高い"]
    assert cons == ["AIアダプティブANC (最大-52dB) の制約", "(a) と (b) の両方"]


def test_f5_deal_badge_of():
    store = make_store()
    assert store.deal_badge_of("B000TEST01") == "タイムセール"
    assert store.deal_badge_of("B000TEST02") is None


# --- ChatGPT spec round (2026-11-22): exclude_brand / min_score -------------

def test_exclude_brand_with_alias():
    store = make_store2()
    all_hits = store.search(min_score=0)
    assert "B000SONY01" in {h["asin"] for h in all_hits}
    for term in ("ソニー", "Sony", "SONY"):
        hits = store.search(min_score=0, exclude_brand=term)
        assert "B000SONY01" not in {h["asin"] for h in hits}
        assert hits  # other brands remain


def test_similar_products_min_score():
    store = make_store3()
    result = store.similar_products("B000TGT001", min_score=92)
    assert result["total"] == 1
    assert [p["asin"] for p in result["items"]] == ["B000FAR001"]  # only the 99pt one


# --- GuardMiddleware security tests -----------------------------------------

def test_guard_middleware_security_headers_and_body_cap():
    from starlette.responses import PlainTextResponse
    from amazon_hikaku_mcp.server import GuardMiddleware, MAX_BODY_BYTES, MAX_TRACKED_IPS

    async def dummy_app(scope, receive, send):
        body = b""
        while True:
            msg = await receive()
            body += msg.get("body", b"") or b""
            if not msg.get("more_body", False):
                break
        resp = PlainTextResponse(f"ok:{len(body)}")
        await resp(scope, receive, send)

    guarded = GuardMiddleware(dummy_app)

    async def call_asgi(headers=None, body=b""):
        sent = []
        called = False

        async def receive():
            nonlocal called
            if not called:
                called = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(msg):
            sent.append(msg)

        scope = {
            "type": "http",
            "method": "POST" if body else "GET",
            "path": "/mcp",
            "headers": headers or [],
            "client": ("192.0.2.55", 12345),
        }
        await guarded(scope, receive, send)
        start = next(m for m in sent if m["type"] == "http.response.start")
        hdrs = {k.decode("latin1").lower(): v.decode("latin1") for k, v in start.get("headers", [])}
        return start["status"], hdrs

    # Normal request succeeds and includes security headers + X-Forwarded-For IP resolution
    status, hdrs = asyncio.run(
        call_asgi(headers=[(b"x-forwarded-for", b"203.0.113.1, 198.51.100.2")])
    )
    assert status == 200
    assert hdrs.get("x-content-type-options") == "nosniff"
    assert hdrs.get("x-frame-options") == "DENY"
    assert hdrs.get("referrer-policy") == "no-referrer"
    assert hdrs.get("cache-control") == "no-store"
    assert "198.51.100.2" in guarded._hits

    # Oversized Content-Length rejected with 413
    status_cl, hdrs_cl = asyncio.run(
        call_asgi(headers=[(b"content-length", str(MAX_BODY_BYTES + 1).encode())])
    )
    assert status_cl == 413
    assert hdrs_cl.get("x-content-type-options") == "nosniff"

    # Invalid Content-Length rejected with 400
    status_bad, _ = asyncio.run(
        call_asgi(headers=[(b"content-length", b"not-a-number")])
    )
    assert status_bad == 400

    # Streaming body exceeding MAX_BODY_BYTES without Content-Length header
    status_stream, hdrs_stream = asyncio.run(
        call_asgi(headers=[], body=b"a" * (MAX_BODY_BYTES + 10))
    )
    assert status_stream == 413
    assert hdrs_stream.get("x-content-type-options") == "nosniff"

    # Bounded IP table pruning
    for i in range(MAX_TRACKED_IPS + 20):
        guarded._hits[f"10.0.{i // 256}.{i % 256}"].append(0.0)
    guarded._prune_stale_ips(cutoff=100.0)
    assert len(guarded._hits) <= MAX_TRACKED_IPS




# --- pet vs human category split (2026-11-23) --------------------------------

def _store3_with_groups():
    store = make_store3()
    store.categorygroups = {
        "家電": {"slug": "electronics", "categories": ["ワイヤレスイヤホン"]},
        "日用品": {"slug": "daily", "categories": ["モバイルバッテリー", "ベビーカー"]},
    }
    return store


def test_exclude_category_by_parent_child_and_slug():
    store = _store3_with_groups()
    hits = store.search(min_score=0, exclude_category="家電")  # parent name
    assert {h["asin"] for h in hits} == {"B000MOBA01", "B000SEAT01"}
    hits = store.search(min_score=0, exclude_category="electronics")  # parent slug
    assert {h["asin"] for h in hits} == {"B000MOBA01", "B000SEAT01"}
    hits = store.search(min_score=0, exclude_category="ベビーカー")  # child name
    assert "B000SEAT01" not in {h["asin"] for h in hits}
    assert len(hits) == 5


def test_facets_include_category_parents():
    store = _store3_with_groups()
    page = store.search_page(min_score=0)
    parents = {f["parent"]: f["count"] for f in page["facets"]["category_parents"]}
    assert parents == {"家電": 4, "日用品": 2}


# --- gift attributes (2026-11-24) ---------------------------------------------

MCP_GIFT = [
    {
        "asin": "B000TEST01",
        "brand": "Anker",
        "score_rationale": "[基本点: 70]",
        "gift_recipients": ["partner", "female"],
        "gift_occasions": ["christmas"],
    },
    {
        "asin": "B000TEST02",
        "brand": "エレコム",
        "score_rationale": None,
    },
]


def make_gift_store() -> DataStore:
    store = DataStore()
    store.products = build_products(INDEX, SUMMARY, MCP_GIFT)
    store.by_asin = {p["asin"]: p for p in store.products}
    store.deals = build_deals(DEALS)
    return store


def test_gift_key_normalization():
    from amazon_hikaku_mcp.data import (
        GIFT_OCCASION_LABELS,
        GIFT_RECIPIENT_ALIASES,
        GIFT_RECIPIENT_LABELS,
        gift_key,
    )

    assert gift_key("クリスマス", GIFT_OCCASION_LABELS) == "christmas"
    assert gift_key("クリスマスプレゼント", GIFT_OCCASION_LABELS) == "christmas"
    assert gift_key("christmas", GIFT_OCCASION_LABELS) == "christmas"
    assert gift_key("母の日", GIFT_OCCASION_LABELS) == "mothers_day"
    assert gift_key("彼女", GIFT_RECIPIENT_LABELS, GIFT_RECIPIENT_ALIASES) == "partner"
    assert gift_key("両親", GIFT_RECIPIENT_LABELS, GIFT_RECIPIENT_ALIASES) == "parents"
    assert gift_key("合格祝い", GIFT_OCCASION_LABELS) is None
    assert gift_key("", GIFT_OCCASION_LABELS) is None
    assert gift_key(None, GIFT_OCCASION_LABELS) is None


def test_gift_attributes_reach_summary():
    from amazon_hikaku_mcp.data import product_summary

    store = make_gift_store()
    summary = product_summary(store.by_asin["B000TEST01"])
    assert summary["gift_occasions"] == ["クリスマス"]
    assert summary["gift_recipients"] == ["恋人", "女性"]
    assert "ギフト候補" in summary["gift_label"]
    plain = product_summary(store.by_asin["B000TEST02"])
    assert "gift_label" not in plain


def test_search_by_recipient_and_occasion():
    store = make_gift_store()
    hits = store.search(min_score=0, recipient="恋人")
    assert {h["asin"] for h in hits} == {"B000TEST01"}
    hits = store.search(min_score=0, occasion="クリスマス")
    assert {h["asin"] for h in hits} == {"B000TEST01"}
    hits = store.search(min_score=0, recipient="両親")
    assert hits == []
    hits = store.search(min_score=0, occasion="合格祝い")  # unknown value
    assert hits == []
    page = store.search_page(min_score=0, occasion="クリスマス")
    assert page["total"] == 1
    assert page["facets"]["gift_tagged"] == 1


def test_relaxation_suggestions_offer_dropping_gift_filters():
    store = make_gift_store()
    suggestions = store.relaxation_suggestions(min_score=0, recipient="両親")
    keys = {s["relax"] for s in suggestions}
    assert "recipient" in keys


def test_spec_value_matches():
    from amazon_hikaku_mcp.data import spec_value_matches

    assert spec_value_matches("128GB", ">=128GB")
    assert spec_value_matches("1TB", ">=512GB")  # unit conversion within family
    assert not spec_value_matches("128GB", ">=256GB")
    assert spec_value_matches("4570mAh", ">=4000mAh")
    assert not spec_value_matches("5.8インチ", ">=6インチ")
    assert spec_value_matches("6.1インチ", ">=6")  # unit-less compares raw numbers
    assert spec_value_matches("177g", "<200g")
    assert spec_value_matches("約50g", "<=50g")
    assert spec_value_matches("6.0kg", ">=5kg")
    assert spec_value_matches("500mL", ">=0.5L")
    assert spec_value_matches("Android 15", "Android")  # plain substring
    assert not spec_value_matches("iOS 18", "Android")


def test_search_spec_filters():
    store = make_store()
    hits = store.search(spec_filters={"ドライバー": "11mm"}, min_score=0)
    assert [p["asin"] for p in hits] == ["B000TEST01"]
    assert len(store.search(spec_filters={"ドライバー": ">=10mm"}, min_score=0)) == 1
    assert store.search(spec_filters={"ドライバー": ">=12mm"}, min_score=0) == []
    # products without the key never match
    assert store.search(spec_filters={"ストレージ": ">=128GB"}, min_score=0) == []


def test_spec_key_stats():
    store = make_store()
    stats = store.spec_key_stats()
    keys = {k["key"]: k for k in stats["spec_keys"]}
    assert keys["ドライバー"]["products"] == 1
    assert keys["ドライバー"]["sample_values"] == ["11mm"]
    scoped = store.spec_key_stats("ワイヤレスイヤホン")
    assert scoped["products_in_scope"] == 1


def test_spec_key_stats_sonota_samples_segments():
    # その他 values are long "label: value / ..." bundles; whole values
    # exceed the sample cap, so segments are sampled instead
    # (2026-12-14: 衣類乾燥機 その他 sample_values was []).
    long_sonota = "乾燥容量: 9.0kg / 設置タイプ: ガス式 / 排湿方式: 排湿筒方式 / 操作パネル: ダイヤル式"
    index = [
        {
            "asin": "B000SPEC01",
            "title": "テスト 衣類乾燥機",
            "categories": ["衣類乾燥機"],
            "summary": "",
            "price_value": 100000,
            "score": 85,
            "image": "",
            "in_stock": True,
            "availability": "在庫あり。",
            "last_investigated": "2026-12-14T00:00:00+09:00",
            "specs_json": {"その他": long_sonota, "素材": "あ" * 60},
            "permalink": "/b000spec01/",
        }
    ]
    summary = [
        {"asin": "B000SPEC01", "brand": "テスト", "category": "衣類乾燥機", "price": 100000, "score": 85}
    ]
    store = DataStore()
    store.products = build_products(index, summary, None)
    store.by_asin = {p["asin"]: p for p in store.products}
    store.categorygroups = {}
    keys = {k["key"]: k for k in store.spec_key_stats("衣類乾燥機")["spec_keys"]}
    assert "乾燥容量: 9.0kg" in keys["その他"]["sample_values"]
    # A key whose values are all over the cap still gets one example.
    assert keys["素材"]["sample_values"]


def test_relaxation_suggests_dropping_spec_filter():
    store = make_store()
    suggestions = store.relaxation_suggestions(
        spec_filters={"ドライバー": ">=12mm"}, min_score=0
    )
    assert any(
        s["relax"] == "spec:ドライバー" and s["estimated_count"] == 2
        for s in suggestions
    )


def test_search_spec_filter_falls_back_to_sonota_labels():
    index = [
        {
            "asin": "B000TEST09",
            "title": "ガス衣類乾燥機 9kg",
            "categories": ["衣類乾燥機"],
            "summary": "その他フォールバック検証用",
            "price_value": 150000,
            "score": 85,
            "image": "",
            "in_stock": True,
            "availability": "在庫あり。",
            "last_investigated": "2026-11-22T00:00:00+09:00",
            "specs_json": {"その他": "乾燥容量: 9.0kg / 対応ガス種: 都市ガス（13A）"},
            "permalink": "/b000test09/",
        }
    ]
    summary = [
        {"asin": "B000TEST09", "brand": "リンナイ", "category": "衣類乾燥機", "price": 150000, "score": 85}
    ]
    store = DataStore()
    store.products = build_products(index, summary, None)
    store.by_asin = {p["asin"]: p for p in store.products}
    assert len(store.search(spec_filters={"容量": ">=9kg"}, min_score=0)) == 1
    assert store.search(spec_filters={"容量": ">=10kg"}, min_score=0) == []


def _store_with_titles(pairs: list[tuple[str, str]]) -> DataStore:
    index = []
    summary = []
    for i, (title, category) in enumerate(pairs):
        asin = f"B000MORPH{i}"
        index.append(
            {
                "asin": asin,
                "title": title,
                "categories": [category],
                "summary": "",
                "price_value": 10000,
                "score": 85,
                "image": "",
                "in_stock": True,
                "availability": "在庫あり。",
                "last_investigated": "2026-11-22T00:00:00+09:00",
                "specs_json": "{}",
                "permalink": f"/{asin.lower()}/",
            }
        )
        summary.append(
            {"asin": asin, "brand": "テスト", "category": category, "price": 10000, "score": 85}
        )
    store = DataStore()
    store.products = build_products(index, summary, None)
    store.by_asin = {p["asin"]: p for p in store.products}
    return store


def test_morpheme_matching_compound_variants():
    store = _store_with_titles(
        [
            ("ハイアール 衣類ケア乾燥機 FUWATO 9.0kg JZ-K90A(W)", "衣類乾燥機"),  # B000MORPH0
            ("リンナイ ガス衣類乾燥機 乾太くん 9kg", "衣類乾燥機"),  # B000MORPH1
            ("シャープ 洗濯乾燥機 11kg", "洗濯機"),  # B000MORPH2 (washer-dryer: must NOT match)
            ("レイコップ ふとん乾燥機 RFK-300", "布団乾燥機"),  # B000MORPH3
            ("シャープ 衣類乾燥除湿機 CV-S71-W", "衣類乾燥除湿機"),  # B000MORPH4 (dehumidifier: must NOT match)
        ]
    )
    hits = {p["asin"] for p in store.search(query="衣類乾燥機", min_score=0)}
    assert hits == {"B000MORPH0", "B000MORPH1"}  # 衣類ケア乾燥機 matches; 洗濯乾燥機・除湿機 do not
    hits = {p["asin"] for p in store.search(query="布団乾燥機", min_score=0)}
    assert hits == {"B000MORPH3"}  # notation normalized: 布団 -> ふとん
    hits = {p["asin"] for p in store.search(query="JZ-K90A", min_score=0)}
    assert hits == {"B000MORPH0"}  # model numbers still match via substring


# --- Similar products: title-type filter + category fallback ----------------

_SIM_INDEX = [
    {"asin": "B000DRY001", "title": "パナソニック 6.0kg 電気衣類乾燥機 NH-D603-W",
     "categories": ["冷蔵庫・洗濯機・大型"], "summary": "対象の乾燥機",
     "price_value": 58176, "score": 85, "image": "", "in_stock": True,
     "availability": "在庫あり。", "last_investigated": "2026-11-20T00:00:00+09:00", "specs_json": {}},
    {"asin": "B000DRY002", "title": "日立 衣類乾燥機 6.0kg DE-N60HV",
     "categories": ["冷蔵庫・洗濯機・大型"], "summary": "別の乾燥機",
     "price_value": 64800, "score": 86, "image": "", "in_stock": True,
     "availability": "在庫あり。", "last_investigated": "2026-11-20T00:00:00+09:00", "specs_json": {}},
    {"asin": "B000WD0001", "title": "東芝 ドラム式洗濯乾燥機 ZABOON",
     "categories": ["冷蔵庫・洗濯機・大型"], "summary": "洗濯乾燥機",
     "price_value": 120000, "score": 80, "image": "", "in_stock": True,
     "availability": "在庫あり。", "last_investigated": "2026-11-20T00:00:00+09:00", "specs_json": {}},
    {"asin": "B000FRG001", "title": "COMFEE' 冷蔵庫 271L 自動霜取り",
     "categories": ["冷蔵庫・洗濯機・大型"], "summary": "冷蔵庫",
     "price_value": 55000, "score": 95, "image": "", "in_stock": True,
     "availability": "在庫あり。", "last_investigated": "2026-11-20T00:00:00+09:00", "specs_json": {}},
    {"asin": "B000WSH001", "title": "ハイアール 全自動洗濯機 6kg",
     "categories": ["冷蔵庫・洗濯機・大型"], "summary": "洗濯機単体",
     "price_value": 40000, "score": 90, "image": "", "in_stock": True,
     "availability": "在庫あり。", "last_investigated": "2026-11-20T00:00:00+09:00", "specs_json": {}},
    {"asin": "B000EMS001", "title": "AQielev EMS 腹筋ベルト ジェルシート不要",
     "categories": ["その他アウトドア・スポーツ"], "summary": "腹筋ベルト",
     "price_value": 4680, "score": 82, "image": "", "in_stock": True,
     "availability": "在庫あり。", "last_investigated": "2026-11-20T00:00:00+09:00", "specs_json": {}},
    {"asin": "B000SUP001", "title": "ザムスト 膝サポーター",
     "categories": ["その他アウトドア・スポーツ"], "summary": "サポーター",
     "price_value": 3000, "score": 88, "image": "", "in_stock": True,
     "availability": "在庫あり。", "last_investigated": "2026-11-20T00:00:00+09:00", "specs_json": {}},
    {"asin": "B000SUN001", "title": "スポーツサングラス 偏光レンズ",
     "categories": ["その他アウトドア・スポーツ"], "summary": "サングラス",
     "price_value": 2500, "score": 84, "image": "", "in_stock": True,
     "availability": "在庫あり。", "last_investigated": "2026-11-20T00:00:00+09:00", "specs_json": {}},
    {"asin": "B000MOD001", "title": "Haier JR-HS12A(K)",
     "categories": ["その他アウトドア・スポーツ"], "summary": "型番のみ",
     "price_value": 20000, "score": 80, "image": "", "in_stock": True,
     "availability": "在庫あり。", "last_investigated": "2026-11-20T00:00:00+09:00", "specs_json": {}},
]
_SIM_SUMMARY = [
    {"asin": e["asin"], "title": e["title"], "brand": "", "category": e["categories"][0],
     "price": e["price_value"], "score": e["score"], "description": e["summary"]}
    for e in _SIM_INDEX
]


def make_store_similar() -> DataStore:
    store = DataStore()
    store.products = build_products(_SIM_INDEX, _SIM_SUMMARY, None)
    store.by_asin = {p["asin"]: p for p in store.products}
    store.deals = []
    store.categorygroups = {}
    store.brandgroups = []
    for p in store.products:
        p["brand_group"] = ""
    return store


def test_similar_products_type_filter_drops_fridge_and_washer():
    store = make_store_similar()
    result = store.similar_products("B000DRY001", limit=5)
    assert result["match_basis"] == "title_type"
    assert result["category_pool_count"] == 4
    assert result["total"] == 2
    # multi-morpheme overlap (衣類+乾燥機) ranks before single (乾燥機 only);
    # the 95pt refrigerator and the plain washer never appear.
    assert [p["asin"] for p in result["items"]] == ["B000DRY002", "B000WD0001"]


def test_similar_products_fallback_when_no_type_match():
    store = make_store_similar()
    result = store.similar_products("B000EMS001", limit=5)
    assert result["match_basis"] == "category_fallback"
    assert result["total"] == result["category_pool_count"] == 3
    assert result["items"]  # the plain category pool is returned, disclosed


def test_similar_products_fallback_when_title_has_no_type_morphs():
    store = make_store_similar()
    result = store.similar_products("B000MOD001", limit=5)
    assert result["match_basis"] == "category_fallback"
    assert result["items"]


def test_similar_products_modifier_only_overlap_drops():
    # 2026-12-14 live case: ボールグリップドライバー matched a hex wrench
    # on the modifier ボール alone. Single-morpheme overlap counts only
    # for the target's most pool-common type morpheme （ドライバー here).
    store = _store_with_titles(
        [
            ("ベッセル ボールグリップドライバー 220", "手動工具"),  # B000MORPH0 target
            ("ベッセル ボールグリップドライバー +1×100", "手動工具"),  # overlap 3
            ("ラチェットドライバーセット 41点", "手動工具"),  # ドライバー only
            ("電動ドライバー 充電式", "手動工具"),  # ドライバー only
            ("精密ドライバー 6本組", "手動工具"),  # ドライバー only
            ("六角棒レンチ 26本セット ボールエンド", "手動工具"),  # ボール only: noise
        ]
    )
    result = store.similar_products("B000MORPH0", limit=5)
    assert result["match_basis"] == "title_type"
    asins = [p["asin"] for p in result["items"]]
    assert "B000MORPH5" not in asins
    assert result["total"] == 4
    assert asins[0] == "B000MORPH1"  # multi-morpheme overlap first


# -- extended catalog (get_price support) ------------------------------------

def test_extract_asin_variants():
    assert extract_asin("B07DC42N7P") == "B07DC42N7P"
    assert extract_asin("b07dc42n7p") == "B07DC42N7P"
    assert extract_asin("https://www.amazon.co.jp/dp/B07DC42N7P") == "B07DC42N7P"
    assert extract_asin(
        "https://www.amazon.co.jp/gp/product/B07DC42N7P?tag=aegis-22"
    ) == "B07DC42N7P"
    assert extract_asin("https://www.amazon.co.jp/dp/B07DC42N7P/ref=sr_1_1") == "B07DC42N7P"
    assert extract_asin("not a url") is None
    assert extract_asin("") is None
    assert extract_asin(None) is None


def test_catalog_shard_key():
    assert catalog_shard_key("B07DC42N7P") == "7P"
    assert catalog_shard_key("B06Y2QN5X6") == "X6"


def test_normalize_catalog_record_excludes_affiliate_url():
    raw = {
        "asin": "B07DC42N7P",
        "title": "テスト商品",
        "brand": "テストブランド",
        "price": 5170,
        "previous_price": 6000,
        "price_changed_at": "2026-11-20T00:00:00.000Z",
        "availability": "在庫あり。",
        "image": "https://example.com/i.jpg",
        "amazon_category": "ビューティー",
        "release_date": None,
        "detail_page_url": "https://www.amazon.co.jp/dp/B07DC42N7P?tag=aegis-22",
        "price_as_of": "2026-11-26T01:24:32.726Z",
        "investigated": False,
    }
    out = normalize_catalog_record(raw)
    assert out["found"] is True and out["investigated"] is False
    assert out["price"] == 5170
    assert out["previous_price"] == 6000
    assert out["price_changed_at"] == "2026-11-20T00:00:00.000Z"
    assert out["score"] is None
    assert out["catalog_url"] == "https://www.amazon-hikaku.com/catalog/?asin=B07DC42N7P"
    assert "2026年11月26日" in out["price_label"]
    # The affiliate-tagged Amazon URL must never leak into a response.
    assert "detail_page_url" not in out
    assert "amazon.co.jp" not in str(out)


def test_normalize_catalog_record_without_price():
    raw = {"asin": "B000TEST99", "title": "価格なし商品", "price": None,
           "price_as_of": "2026-11-26T00:00:00.000Z", "investigated": False}
    out = normalize_catalog_record(raw)
    assert out["price"] is None
    assert "price_label" not in out
    assert "previous_price" not in out


CATALOG_INDEX = [
    {
        "asin": "B000CAT001",
        "title": "パナソニック 衣類ケア乾燥機 NH-KEA1 6.0kg",
        "brand": "パナソニック(Panasonic)",
        "price": 88000,
        "availability": "在庫あり。",
        "image": "https://example.com/dryer.jpg",
        "amazon_category": "衣類乾燥機",
        "price_as_of": "2026-11-26T00:00:00.000Z",
        "investigated": False,
    },
    {
        "asin": "B000CAT002",
        "title": "格安 衣類乾燥機 3kg 小型",
        "brand": "ノーブランド",
        "price": 19800,
        "availability": "一時的に在庫切れ",
        "image": "",
        "amazon_category": "衣類乾燥機",
        "price_as_of": "2026-11-20T00:00:00.000Z",
        "investigated": False,
    },
    {
        "asin": "B000CAT003",
        "title": "価格なし 衣類乾燥機",
        "brand": "ノーブランド",
        "price": None,
        "availability": "在庫あり。",
        "image": "",
        "amazon_category": "衣類乾燥機",
        "price_as_of": "2026-11-26T00:00:00.000Z",
        "investigated": False,
    },
    {
        "asin": "B000TEST01",  # investigated ASIN (also in the main dataset)
        "title": "テスト ワイヤレスイヤホン",
        "brand": "Anker",
        "price": 5980,
        "availability": "在庫あり。",
        "image": "",
        "amazon_category": "イヤホン",
        "price_as_of": "2026-11-26T00:00:00.000Z",
        "investigated": False,  # stale flag: the ASIN set must still exclude it
    },
    {
        "asin": "B000CAT004",
        "title": "調査済みフラグ付き 衣類乾燥機",
        "brand": "どこか",
        "price": 50000,
        "availability": "在庫あり。",
        "image": "",
        "amazon_category": "衣類乾燥機",
        "price_as_of": "2026-11-26T00:00:00.000Z",
        "investigated": True,
    },
]


def _catalog_store():
    store = make_store()
    store.catalog_products = build_catalog_products(CATALOG_INDEX, set(store.by_asin))
    return store


def test_build_catalog_products_excludes_investigated_and_priceless():
    records = build_catalog_products(CATALOG_INDEX, {"B000TEST01"})
    asins = {r["asin"] for r in records}
    # B000TEST01 excluded via the investigated ASIN set despite the stale
    # flag; B000CAT004 via its own flag; B000CAT003 for having no price.
    assert asins == {"B000CAT001", "B000CAT002"}
    assert records[0]["in_stock"] is True
    assert records[1]["in_stock"] is False  # 一時的に在庫切れ


def test_search_catalog_matches_compound_variants_and_filters():
    store = _catalog_store()
    # Morpheme subset: 衣類乾燥機 must find the 衣類ケア乾燥機 title.
    hits = store.search_catalog(query="衣類乾燥機")
    assert hits["total"] == 1
    assert hits["items"][0]["asin"] == "B000CAT001"
    # Out-of-stock entries join only when in_stock_only is lifted.
    assert store.search_catalog(query="衣類乾燥機", in_stock_only=False)["total"] == 2
    # Brand (alias-aware) and price filters apply.
    assert store.search_catalog(query="乾燥機", brand="パナソニック")["total"] == 1
    assert store.search_catalog(query="乾燥機", max_price=50000)["total"] == 0
    assert store.search_catalog(query="乾燥機", max_price=50000, in_stock_only=False)["total"] == 1
    # exclude_brand applies to the catalog side too (alias-aware).
    assert store.search_catalog(query="乾燥機", exclude_brand="パナソニック")["total"] == 0


def test_search_catalog_unnarrowed_returns_nothing():
    store = _catalog_store()
    # No query/brand/sale condition: price bounds alone must not pass the
    # whole catalog (2026-12-14: category+spec search surfaced comics).
    assert store.search_catalog()["total"] == 0
    assert store.search_catalog(min_price=100, max_price=100000)["total"] == 0
    assert store.search_catalog(in_stock_only=False)["total"] == 0
    # Any single narrowing condition re-enables the search.
    assert store.search_catalog(brand="パナソニック")["total"] == 1
    assert store.search_catalog(badged_only=True)["total"] == 0  # narrowed, just no badges


def test_category_keyword_resolution():
    store = make_store()
    assert store.category_keyword("ワイヤレスイヤホン") == "ワイヤレスイヤホン"
    assert store.category_keyword("オーディオ") == "オーディオ"
    assert store.category_keyword("audio") == "オーディオ"
    assert store.category_keyword("存在しないカテゴリ") is None
    assert store.category_keyword(None) is None


def test_catalog_summary_shape_and_no_amazon_url():
    store = _catalog_store()
    rec = store.search_catalog(query="衣類乾燥機")["items"][0]
    out = catalog_summary(rec)
    assert out["investigated"] is False and out["score"] is None
    assert out["catalog_url"] == "https://www.amazon-hikaku.com/catalog/?asin=B000CAT001"
    assert "2026年11月26日" in out["price_label"]
    assert "amazon.co.jp" not in str(out)


def test_price_stale_flag_on_catalog_outputs():
    from datetime import datetime, timedelta, timezone

    from amazon_hikaku_mcp.data import _price_stale

    now = datetime.now(timezone.utc)
    old_iso = (now - timedelta(days=45)).isoformat()
    fresh_iso = (now - timedelta(days=3)).isoformat()
    assert _price_stale(old_iso) is True
    assert _price_stale(fresh_iso) is False
    assert _price_stale(None) is False
    assert _price_stale("not-a-date") is False

    stale_raw = {"asin": "B000STALE1", "title": "古い価格の商品", "price": 1000,
                 "price_as_of": old_iso, "investigated": False}
    assert normalize_catalog_record(stale_raw)["price_stale"] is True
    fresh_raw = dict(stale_raw, price_as_of=fresh_iso)
    assert "price_stale" not in normalize_catalog_record(fresh_raw)

    store = _catalog_store()
    rec = dict(store.search_catalog(query="衣類乾燥機")["items"][0])
    rec["price_as_of"] = old_iso
    assert catalog_summary(rec)["price_stale"] is True
    rec["price_as_of"] = fresh_iso
    assert "price_stale" not in catalog_summary(rec)


def test_catalog_badge_and_savings_flow():
    raw = {
        "asin": "B000BADGE1", "title": "バッジ付き未調査商品", "brand": "ブランド",
        "price": 800, "availability": "在庫あり。", "image": "",
        "amazon_category": "テスト", "release_date": None,
        "price_as_of": "2026-11-26T00:00:00.000Z", "investigated": False,
        "deal_badge": "厳選目玉商品", "savings_percentage": 20,
        "detail_page_url": "https://www.amazon.co.jp/dp/B000BADGE1?tag=aegis-22",
    }
    out = normalize_catalog_record(raw)
    assert out["deal_badge"] == "厳選目玉商品"
    assert out["savings_percentage"] == 20
    plain = normalize_catalog_record({k: v for k, v in raw.items()
                                      if k not in ("deal_badge", "savings_percentage")})
    assert "deal_badge" not in plain and "savings_percentage" not in plain

    store = _catalog_store()
    hits = store.search_catalog(sale_type="厳選目玉商品")
    assert hits["total"] == 0  # fixture catalog carries no badges
    rec = dict(store.search_catalog(query="衣類乾燥機")["items"][0])
    rec["deal_badge"] = "厳選目玉商品"
    rec["savings_percentage"] = 33
    store.catalog_products = [rec]
    hits = store.search_catalog(sale_type="厳選目玉商品")
    assert hits["total"] == 1
    assert store.search_catalog(sale_type="タイムセール")["total"] == 0
    summary = catalog_summary(rec)
    assert summary["deal_badge"] == "厳選目玉商品"
    assert summary["savings_percentage"] == 33


def test_deals_map_join_controls_badges():
    from amazon_hikaku_mcp.data import build_deals_map

    index_items = [
        {"asin": "B000FRESH1", "title": "鮮度ありバッジ商品", "brand": "B",
         "price": 500, "availability": "在庫あり。", "image": "",
         "amazon_category": "テスト", "price_as_of": "2026-11-20T00:00:00.000Z",
         "investigated": False, "deal_badge": "タイムセール", "savings_percentage": 10},
        {"asin": "B000STALE1", "title": "古いバッジ商品", "brand": "B",
         "price": 600, "availability": "在庫あり。", "image": "",
         "amazon_category": "テスト", "price_as_of": "2026-10-01T00:00:00.000Z",
         "investigated": False, "deal_badge": "厳選目玉商品", "savings_percentage": 40},
    ]
    deals_items = [
        {"asin": "B000FRESH1", "deal_badge": "厳選目玉商品",
         "deal_access_type": "PRIME_EXCLUSIVE", "savings_percentage": 25,
         "price_as_of": "2026-11-27T00:00:00.000Z", "investigated": False},
        {"asin": "B000INVES1", "deal_badge": "厳選目玉商品",
         "deal_access_type": "ALL", "savings_percentage": 5,
         "price_as_of": "2026-11-27T00:00:00.000Z", "investigated": True},
    ]
    deals_map = build_deals_map(deals_items, {"B000INVES1"})
    assert set(deals_map) == {"B000FRESH1"}  # investigated excluded twice over

    records = build_catalog_products(index_items, set(), deals_map)
    by_asin = {r["asin"]: r for r in records}
    fresh = by_asin["B000FRESH1"]
    assert fresh["deal_badge"] == "厳選目玉商品"  # fresh map wins over index badge
    assert fresh["deal_access_type"] == "PRIME_EXCLUSIVE"
    assert fresh["savings_percentage"] == 25
    stale = by_asin["B000STALE1"]
    assert stale["deal_badge"] == ""  # stale index badge dropped
    assert stale["savings_percentage"] == 40  # savings stays as as-of reference
    summary = catalog_summary(fresh)
    assert summary["deal_access_type"] == "PRIME_EXCLUSIVE"

    store = DataStore()
    store.catalog_products = records
    assert store.search_catalog(sale_type="厳選目玉商品")["total"] == 1
    assert store.search_catalog(badged_only=True)["total"] == 1
    assert store.search_catalog(badged_only=True, min_savings=30)["total"] == 0

    raw = {"asin": "B000FRESH1", "title": "t", "price": 500,
           "price_as_of": "2026-11-27T00:00:00.000Z", "investigated": False,
           "deal_access_type": "PRIME_EXCLUSIVE"}
    assert normalize_catalog_record(raw)["deal_access_type"] == "PRIME_EXCLUSIVE"
    raw["deal_access_type"] = "ALL"
    assert "deal_access_type" not in normalize_catalog_record(raw)


def test_ensure_fresh_serves_stale_while_refreshing():
    import time

    store = make_store()
    store._loaded_at = time.time() - 7200
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_load():
        started.set()
        await release.wait()
        store._loaded_at = time.time()

    store._load = slow_load

    async def scenario():
        # Expired data is served immediately; refresh runs in background.
        await asyncio.wait_for(store.ensure_fresh(), timeout=1)
        await asyncio.wait_for(started.wait(), timeout=1)
        assert store._refresh_task is not None
        assert not store._refresh_task.done()
        release.set()
        await store._refresh_task

    asyncio.run(scenario())


def test_catalog_loads_lazily_and_serves_stale_while_refreshing():
    import time

    store = make_store()
    store._loaded_at = time.time()
    calls = []

    async def fake_fetch(_client, key, optional=False):
        calls.append(key)
        return CATALOG_INDEX if key == "catalog_index" else []

    store._fetch = fake_fetch

    async def scenario():
        assert store.catalog_products == []
        await store.ensure_catalog_fresh()
        assert calls == ["catalog_index", "catalog_deals_index"]
        assert store.search_catalog(query="衣類乾燥機")["total"] == 1

        # Once loaded, expiry refreshes in the background instead of
        # blocking the next fallback search.
        store._catalog_loaded_at = time.time() - 7200
        store._catalog_attempted_at = time.time() - 7200
        started = asyncio.Event()
        release = asyncio.Event()

        async def slow_catalog_load():
            started.set()
            await release.wait()
            store._catalog_loaded_at = time.time()

        store._load_catalog = slow_catalog_load
        await asyncio.wait_for(store.ensure_catalog_fresh(), timeout=1)
        await asyncio.wait_for(started.wait(), timeout=1)
        assert store._catalog_refresh_task is not None
        assert not store._catalog_refresh_task.done()
        release.set()
        await store._catalog_refresh_task

    asyncio.run(scenario())


def test_search_page_diversifies_parent_variations():
    store = make_store()
    variant = dict(store.products[0])
    variant["asin"] = "B000TEST03"
    variant["parent_asin"] = "B000PARENT"
    store.products[0]["parent_asin"] = "B000PARENT"
    store.products.append(variant)

    page = store.search_page(query="ワイヤレスイヤホン", min_score=0)
    assert page["total"] == 1
    assert page["raw_total"] == 2
    assert page["items"][0]["variation_count"] == 2

    raw = store.search_page(query="ワイヤレスイヤホン", min_score=0, diversify=False)
    assert raw["total"] == 2


def test_product_summary_compact_omits_heavy_fields():
    from amazon_hikaku_mcp.data import product_summary

    store = make_store()
    full = product_summary(store.products[0])
    compact = product_summary(store.products[0], detail="compact")
    assert "description" in full and "image" in full
    assert "description" not in compact and "image" not in compact
    assert compact["citation"] == full["citation"]
    assert compact["score_label"] == full["score_label"]


def test_deferred_desc_morphs_enrich_later():
    from amazon_hikaku_mcp.data import enrich_desc_morphs

    products = build_products(INDEX, SUMMARY, None, defer_desc_morphs=True)
    assert "_desc_morphs_pending" in products[0]
    before = products[0]["_morphs_b"]
    assert enrich_desc_morphs(products) == len(products)
    assert "_desc_morphs_pending" not in products[0]
    assert before <= products[0]["_morphs_b"]


def test_load_skips_summary_when_mcp_products_available():
    store = DataStore()
    fetched = []

    async def fake_fetch(client, key, optional=False):
        fetched.append(key)
        return {
            "index": INDEX,
            "summary": SUMMARY,
            "deals": DEALS,
            "categorygroups": {},
            "brandgroups": {},
            "mcp_products": [
                {"asin": "B000TEST01", "brand": "Anker"},
                {"asin": "B000TEST02", "brand": "エレコム"},
            ],
        }[key]

    store._fetch = fake_fetch
    asyncio.run(store._load())
    assert "summary" not in fetched
    assert store.load_timings["summary_skipped"] is True
    assert store.status()["load_timings"]["total_seconds"] >= 0


def test_search_morphs_do_not_combine_across_fields_or_negation():
    index = [
        {
            "asin": "B000BED001",
            "title": "夏用敷きパッド",
            "categories": ["マットレス・布団・毛布"],
            "summary": "冷感敷きパッド",
            "price_value": 1750,
            "score": 80,
            "in_stock": True,
            "specs": "other_specs:お手入れ:乾燥機・塩素系漂白剤の使用不可",
            "specs_json": "{}",
        },
        {
            "asin": "B000DRY001",
            "title": "電気衣類乾燥機",
            "categories": ["衣類乾燥機"],
            "summary": "衣類乾燥機",
            "price_value": 50000,
            "score": 84,
            "in_stock": True,
            "specs": "other_specs:コース:標準 / ふとん・毛布",
            "specs_json": "{}",
        },
        {
            "asin": "B000FUT001",
            "title": "カラリエmini TURBO",
            "categories": ["アイロン・衣類スチーマー"],
            "summary": "アイリスオーヤマのふとん乾燥機。布団2組を同時に乾燥できる。",
            "price_value": 14200,
            "score": 75,
            "in_stock": True,
            "specs": "",
            "specs_json": "{}",
        },
    ]
    summary = [
        {"asin": x["asin"], "brand": "テスト", "category": x["categories"][0],
         "price": x["price_value"], "score": x["score"]}
        for x in index
    ]
    store = DataStore()
    store.products = build_products(index, summary, None, defer_desc_morphs=True)
    store.by_asin = {p["asin"]: p for p in store.products}
    hits = store.search(query="布団乾燥機", min_score=0, limit=20)
    assert [p["asin"] for p in hits] == ["B000FUT001"]
    hits = store.search(query="乾燥機", min_score=0, limit=20)
    assert "B000BED001" not in [p["asin"] for p in hits]


def test_seller_fields_amazon_direct_and_unknown():
    from amazon_hikaku_mcp.data import product_summary

    index = [
        {
            "asin": "B000SELL01", "title": "直販品", "categories": ["家電"],
            "summary": "s", "price_value": 1000, "score": 80, "in_stock": True,
            "last_investigated": "2026-12-01T00:00:00+09:00", "specs_json": "{}",
            "seller_name": "Amazon.co.jp", "is_amazon_direct": True,
            "seller_as_of": "2026-12-19T09:00:00+09:00",
        },
        {
            "asin": "B000SELL02", "title": "公式ストア品", "categories": ["家電"],
            "summary": "s", "price_value": 2000, "score": 80, "in_stock": True,
            "last_investigated": "2026-12-01T00:00:00+09:00", "specs_json": "{}",
            "seller_name": "メーカー日本法人 公式ストア",
            "seller_as_of": "2026-12-19T09:00:00+09:00",
        },
        {
            "asin": "B000SELL03", "title": "販売元なし", "categories": ["家電"],
            "summary": "s", "price_value": 3000, "score": 80, "in_stock": True,
            "last_investigated": "2026-12-01T00:00:00+09:00", "specs_json": "{}",
        },
    ]
    products = build_products(index, [], None)
    by_asin = {p["asin"]: product_summary(p) for p in products}
    direct = by_asin["B000SELL01"]
    assert direct["seller_name"] == "Amazon.co.jp"
    assert direct["is_amazon_direct"] is True
    assert direct["seller_unknown"] is False
    assert "Amazon直販" in direct["seller_label"]
    assert "2026年12月19日時点" in direct["seller_label"]
    official = by_asin["B000SELL02"]
    assert official["is_amazon_direct"] is False
    assert official["seller_unknown"] is False
    unknown = by_asin["B000SELL03"]
    assert unknown["seller_name"] is None
    assert unknown["is_amazon_direct"] is None
    assert unknown["seller_unknown"] is True
    assert unknown["seller_label"] == "販売元：不明"
    # compact keeps seller fields (decision-critical, small)
    compact = product_summary(products[0], detail="compact")
    assert compact["seller_name"] == "Amazon.co.jp"


def test_seller_fields_catalog_and_get_price_shape():
    raw = {
        "asin": "B000SELL09", "title": "未調査品", "brand": "B", "price": 5000,
        "price_as_of": "2026-12-18T00:00:00+09:00",
        "seller_name": "Amazon.co.jp", "is_amazon_direct": True,
        "seller_as_of": "2026-12-18T00:00:00+09:00",
        "detail_page_url": "https://www.amazon.co.jp/dp/B000SELL09?tag=x-22",
    }
    out = normalize_catalog_record(raw)
    assert out["seller_name"] == "Amazon.co.jp"
    assert out["is_amazon_direct"] is True
    assert "detail_page_url" not in out
    records = build_catalog_products(
        [{**raw, "investigated": False, "availability": "在庫あり。"}], set()
    )
    summary = catalog_summary(records[0])
    assert summary["seller_unknown"] is False
    assert summary["seller_as_of"] == "2026-12-17T15:00:00.000Z"
    # absent seller stays explicitly unknown
    raw2 = {k: v for k, v in raw.items() if not k.startswith("seller")
            and k != "is_amazon_direct"}
    assert normalize_catalog_record(raw2)["seller_unknown"] is True


def test_seller_no_listing_distinguished_from_unknown():
    base = {"asin": "B000SELL10", "title": "t", "brand": "B", "price": 1000,
            "price_as_of": "2026-12-20T00:00:00+09:00",
            "seller_as_of": "2026-12-20T09:00:00+09:00"}
    # explicit has_listing false
    out = normalize_catalog_record({**base, "has_listing": False,
                                    "availability": "現在在庫切れです。"})
    assert out["seller_no_listing"] is True
    assert out["seller_unknown"] is True
    assert out["seller_label"] == "販売元：出品なし（2026年12月20日時点）"
    # legacy: no has_listing, no direct judgment, out of stock
    out = normalize_catalog_record({**base, "availability": "現在在庫切れです。"})
    assert out["seller_no_listing"] is True
    # in stock but seller missing stays unknown, not no-listing
    out = normalize_catalog_record({**base, "has_listing": True,
                                    "availability": "在庫あり。"})
    assert out["seller_no_listing"] is False
    assert out["seller_label"] == "販売元：不明"
    # non-direct known (old cache) out of stock stays unknown pending name fill
    out = normalize_catalog_record({**base, "is_amazon_direct": False,
                                    "availability": "現在在庫切れです。"})
    assert out["seller_no_listing"] is False
    assert out["seller_label"] == "販売元：不明"


def test_latest_and_investigated_price_fields():
    from amazon_hikaku_mcp.data import product_summary

    index = [
        {
            "asin": "B000TEST09",
            "title": "価格テスト商品",
            "categories": ["家電"],
            "summary": "テスト",
            "price_value": 3091,
            "price_as_of": "2026-12-20T10:18:29+09:00",
            "investigated_price": "¥3,980",
            "investigated_price_value": 3980,
            "investigated_price_as_of": "2026-12-01",
            "score": 88,
            "image": "",
            "in_stock": True,
            "availability": "在庫あり。",
            "last_investigated": "2026-12-01",
            "specs_json": "{}",
            "permalink": "/b000test09/",
        }
    ]
    products = build_products(index, [], None)
    summary = product_summary(products[0])
    assert summary["price"] == 3091
    assert summary["price_as_of"] == "2026-12-20T01:18:29.000Z"
    assert summary["price_label"] == "参考価格 3,091円（2026年12月20日時点）"
    assert summary["investigated_price"] == 3980
    assert summary["investigated_price_as_of"] == "2026-12-01"
    assert summary["investigated_price_label"] == "調査時価格 3,980円（2026年12月1日調査時点）、調査時比-22.3%"
    assert summary["price_change_from_investigated_pct"] == -22.3
    # compact でも数値と日付は保持される
    compact = product_summary(products[0], detail="compact")
    assert compact["investigated_price"] == 3980
    assert compact["price_as_of"] == "2026-12-20T01:18:29.000Z"


def test_investigated_price_from_mcp_products_and_deals_camel():
    from amazon_hikaku_mcp.data import deal_summary, product_summary

    mcp_items = [
        {
            "asin": "B000TEST01",
            "brand": "Anker",
            "score_rationale": None,
            "price_as_of": "2026-12-20T00:00:00.000Z",
            "investigated_price": 6980,
            "investigated_price_as_of": "2026-11-22",
        }
    ]
    products = build_products(INDEX, SUMMARY, mcp_items)
    summary = product_summary(products[0])
    assert summary["investigated_price"] == 6980
    assert summary["price_as_of"] == "2026-12-20T00:00:00.000Z"

    deals = build_deals(
        [
            {
                **DEALS[0],
                "priceAsOf": "2026-12-20T10:00:00+09:00",
                "investigatedPriceRaw": 5980,
                "investigatedPriceAsOf": "2026-11-22",
            }
        ]
    )
    deal = deal_summary(deals[0])
    assert deal["price_as_of"] == "2026-12-20T01:00:00.000Z"
    assert deal["investigated_price"] == 5980
    assert deal["price_change_from_investigated_pct"] == -33.4


def test_previous_price_distinguished_from_investigated():
    out = normalize_catalog_record(
        {
            "asin": "B000TEST10",
            "title": "未調査商品",
            "price": 2980,
            "previous_price": 3480,
            "price_changed_at": "2026-12-19T00:00:00+09:00",
            "price_as_of": "2026-12-20T00:00:00+09:00",
            "availability": "在庫あり。",
        }
    )
    assert out["previous_price"] == 3480
    assert "直前価格 3,480円" in out["previous_price_label"]
    assert "investigated_price" not in out
    assert "調査時点価格" in out["note"] and "別物" in out["note"]


def test_timestamp_format_normalized_across_tools():
    """get_deals (camelCase +09:00) and get_price/search (Z) must emit the
    same wire format for the same instant; investigated date is date-only."""
    from amazon_hikaku_mcp.data import deal_summary, product_summary

    index = [{
        "asin": "B000TEST11", "title": "書式テスト", "categories": ["家電"],
        "summary": "t", "price_value": 44000,
        "price_as_of": "2026-12-20T03:43:15.487Z",
        "investigated_price_value": 35980,
        "investigated_price_as_of": "2026-08-08",
        "score": 80, "image": "", "in_stock": True,
        "availability": "在庫あり。",
        "last_investigated": "2026-08-08T00:00:00+09:00",
        "seller_name": "Amazon.co.jp", "is_amazon_direct": True,
        "seller_as_of": "2026-12-20T12:43:15.487+09:00",
        "specs_json": "{}",
    }]
    summary = product_summary(build_products(index, [], None)[0])
    deals = build_deals([{
        **DEALS[0], "priceRaw": 44000,
        "priceAsOf": "2026-12-20T12:43:15.487+09:00",
        "investigatedPriceRaw": 35980,
        "investigatedPriceAsOf": "2026-08-08T00:00:00+09:00",
        "lastInvestigated": "2026-08-08T00:00:00+09:00",
        "sellerName": "Amazon.co.jp", "isAmazonDirect": True,
        "sellerAsOf": "2026-12-20T03:43:15.487Z",
    }])
    deal = deal_summary(deals[0])
    for field in ("price_as_of", "investigated_price_as_of",
                  "last_investigated", "seller_as_of"):
        assert summary[field] == deal[field], field
    assert summary["price_as_of"] == "2026-12-20T03:43:15.487Z"
    assert summary["investigated_price_as_of"] == "2026-08-08"
    assert summary["last_investigated"] == "2026-08-08"
    # labels: no zero padding on month/day, signed pct
    assert summary["investigated_price_label"] == \
        "調査時価格 35,980円（2026年8月8日調査時点）、調査時比+22.3%"
    assert "2026年12月20日時点" in summary["seller_label"]


def test_investigated_price_label_no_change_and_negative():
    from amazon_hikaku_mcp.data import product_summary

    def summary_for(price, investigated):
        index = [{
            "asin": "B000TEST12", "title": "t", "categories": ["家電"],
            "summary": "t", "price_value": price,
            "price_as_of": "2026-12-20T00:00:00Z",
            "investigated_price_value": investigated,
            "investigated_price_as_of": "2026-09-08",
            "score": 80, "image": "", "in_stock": True,
            "availability": "在庫あり。", "last_investigated": "2026-09-08",
            "specs_json": "{}",
        }]
        return product_summary(build_products(index, [], None)[0])

    same = summary_for(3490, 3490)
    assert same["price_change_from_investigated_pct"] == 0.0
    assert same["investigated_price_label"] == \
        "調査時価格 3,490円（2026年9月8日調査時点）、変動なし"
    down = summary_for(3000, 3490)
    assert down["investigated_price_label"].endswith("調査時比-14.0%")
    # previous_price label also drops zero padding
    out = normalize_catalog_record({
        "asin": "B000TEST13", "title": "t", "price": 2980,
        "previous_price": 3480,
        "price_changed_at": "2026-12-05T00:00:00+09:00",
        "price_as_of": "2026-12-20T00:00:00+09:00",
        "availability": "在庫あり。",
    })
    assert out["price_changed_at"] == "2026-12-04T15:00:00.000Z"
    assert out["previous_price_label"] == "直前価格 3,480円（2026年12月5日に現在価格へ変更）"
    assert out["price_label"] == "参考価格 2,980円（2026年12月20日時点）"
