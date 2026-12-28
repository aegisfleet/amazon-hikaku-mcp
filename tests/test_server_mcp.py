"""End-to-end offline HTTP/JSON-RPC integration tests for the MCP v2 server.

Exercises the real Starlette ASGI app returned by `build_app()` (including
lifespan, Streamable HTTP transport, GuardMiddleware, custom routes, tools,
and prompts) with an in-memory DataStore fixture so CI catches MCP SDK
breaking changes, serialization regressions, and Host-header rejections.
"""

from __future__ import annotations

import json
import re
from unittest.mock import AsyncMock

import pytest
from starlette.testclient import TestClient

from amazon_hikaku_mcp import server as srv
from amazon_hikaku_mcp.data import DataStore, build_deals, build_products

EXPECTED_TOOLS = {
    "search_products",
    "get_product",
    "get_price",
    "compare_products",
    "find_similar_products",
    "get_recommendations",
    "get_deals",
    "get_bargain",
    "list_categories",
    "list_brands",
    "list_spec_keys",
}

EXPECTED_PROMPTS = {
    "shopping_consultation",
    "bargain_hunting",
    "gift_consultation",
}

MCP_HEADERS = {
    "Host": "mcp.amazon-hikaku.com",
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
}

FIXTURE_INDEX = [
    {
        "asin": "B0TEST0001",
        "title": "Sony WF-1000XM5 ワイヤレスノイズキャンセリングイヤホン",
        "categories": ["ワイヤレスイヤホン"],
        "summary": "ノイズキャンセリング搭載の完全ワイヤレスイヤホン",
        "score": 93,
        "price_value": 29800,
        "in_stock": True,
        "permalink": "/posts/b0test0001/",
        "availability": "在庫あり。",
        "last_investigated": "2026-12-20T00:00:00+09:00",
        "specs": "バッテリー:8時間",
        "specs_json": {"バッテリー": "8時間", "重量": "5.9g"},
    },
    {
        "asin": "B0TEST0002",
        "title": "Anker Soundcore Liberty 4 NC ワイヤレスイヤホン",
        "categories": ["ワイヤレスイヤホン"],
        "summary": "高コスパなワイヤレスイヤホン",
        "score": 88,
        "price_value": 12990,
        "in_stock": True,
        "permalink": "/posts/b0test0002/",
        "availability": "在庫あり。",
        "last_investigated": "2026-12-18T00:00:00+09:00",
        "specs": "バッテリー:10時間",
        "specs_json": {"バッテリー": "10時間", "重量": "5.2g"},
    },
    {
        "asin": "B0TEST0003",
        "title": "Anker PowerLine III USB-C ケーブル",
        "categories": ["ケーブル"],
        "summary": "高耐久USB-Cケーブル",
        "score": 91,
        "price_value": 1490,
        "in_stock": True,
        "permalink": "/posts/b0test0003/",
        "availability": "在庫あり。",
        "last_investigated": "2026-12-15T00:00:00+09:00",
        "specs": "サイズ:1.8m",
        "specs_json": {"サイズ": "1.8m"},
    },
]

FIXTURE_MCP_PRODUCTS = [
    {
        "asin": "B0TEST0001",
        "brand": "Sony",
        "price": 29800,
        "investigated_price": 32000,
        "score_rationale": "加点: 強力なノイキャン性能。減点: 価格が高め。",
        "gift_recipients": ["自分へのご褒美", "友人"],
        "gift_occasions": ["誕生日"],
    },
    {
        "asin": "B0TEST0002",
        "brand": "Anker",
        "price": 12990,
        "investigated_price": 12990,
        "score_rationale": "加点: コスパが高い。減点: ケースがやや大きい。",
    },
    {
        "asin": "B0TEST0003",
        "brand": "Anker",
        "price": 1490,
        "investigated_price": 1490,
        "score_rationale": "加点: 耐久性が高い。",
    },
]

FIXTURE_DEALS = build_deals(
    [
        {
            "asin": "B0TEST0002",
            "title": "Anker Soundcore Liberty 4 NC ワイヤレスイヤホン",
            "score": 88,
            "price": 10990,
            "originalPrice": 12990,
            "discountPercent": 15,
            "category": "ワイヤレスイヤホン",
            "brand": "Anker",
            "url": "/posts/b0test0002/",
            "saleType": "タイムセール",
        }
    ]
)


@pytest.fixture
def mcp_client(monkeypatch):
    fake_store = DataStore()
    products = build_products(FIXTURE_INDEX, [], FIXTURE_MCP_PRODUCTS)
    fake_store.products = products
    fake_store.by_asin = {p["asin"]: p for p in products}
    fake_store.deals = FIXTURE_DEALS
    fake_store.categorygroups = {
        "audio": {"name": "オーディオ", "categories": ["ワイヤレスイヤホン"]},
        "pc-accessories": {"name": "PC・周辺機器", "categories": ["ケーブル"]},
    }
    fake_store.brandgroups = [
        {"name": "Sony", "slug": "sony", "pattern": re.compile(r"sony|ソニー", re.I)},
        {"name": "Anker", "slug": "anker", "pattern": re.compile(r"anker|アンカー", re.I)},
    ]
    for p in fake_store.products:
        p["brand_group"] = fake_store.brand_group_of(p["brand"])
    for d in fake_store.deals:
        d["brand_group"] = fake_store.brand_group_of(d["brand"])
    fake_store.source = "mcp-products"
    fake_store._loaded_at = 10**12  # Never expires during test

    monkeypatch.setattr(fake_store, "ensure_fresh", AsyncMock(return_value=None))
    monkeypatch.setattr(fake_store, "ensure_catalog_fresh", AsyncMock(return_value=None))
    monkeypatch.setattr(fake_store, "start_warmup", lambda: None)
    monkeypatch.setattr(fake_store, "catalog_record", AsyncMock(return_value=None))
    monkeypatch.setattr(srv, "store", fake_store)

    app = srv.build_app()
    with TestClient(app, base_url="https://mcp.amazon-hikaku.com") as client:
        yield client


def _rpc(client: TestClient, method: str, params: dict | None = None, rid: int = 1) -> dict:
    body = {"jsonrpc": "2.0", "id": rid, "method": method}
    if params is not None:
        body["params"] = params
    resp = client.post("/mcp", json=body, headers=MCP_HEADERS)
    assert resp.status_code == 200, f"{method} returned HTTP {resp.status_code}: {resp.text}"
    return resp.json()


def _call_tool(client: TestClient, name: str, arguments: dict, rid: int = 10) -> dict:
    data = _rpc(client, "tools/call", {"name": name, "arguments": arguments}, rid=rid)
    result = data["result"]
    assert not result.get("isError"), f"{name} returned isError=True: {result}"
    text = "".join(
        block["text"] for block in result.get("content", []) if block.get("type") == "text"
    )
    return json.loads(text)


def test_custom_routes_and_security_headers(mcp_client: TestClient):
    root = mcp_client.get("/", headers={"Host": "mcp.amazon-hikaku.com"})
    assert root.status_code == 200
    assert "/mcp" in root.text
    assert root.headers.get("x-content-type-options") == "nosniff"

    health = mcp_client.get("/health", headers={"Host": "mcp.amazon-hikaku.com"})
    assert health.status_code == 200
    payload = health.json()
    assert payload["status"] == "ok"


def test_initialize_tools_and_prompts(mcp_client: TestClient):
    init = _rpc(
        mcp_client,
        "initialize",
        {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "ci-test", "version": "1.0"},
        },
        rid=1,
    )
    res = init["result"]
    assert res["serverInfo"]["name"] == "amazon-hikaku"
    assert "amazon-hikaku.com" in res.get("instructions", "")

    tools_res = _rpc(mcp_client, "tools/list", {}, rid=2)["result"]["tools"]
    tool_names = {t["name"] for t in tools_res}
    assert tool_names == EXPECTED_TOOLS
    for tool in tools_res:
        assert tool.get("annotations", {}).get("readOnlyHint") is True

    prompts_res = _rpc(mcp_client, "prompts/list", {}, rid=3)["result"]["prompts"]
    assert {p["name"] for p in prompts_res} == EXPECTED_PROMPTS

    prompt_get = _rpc(
        mcp_client,
        "prompts/get",
        {"name": "shopping_consultation", "arguments": {"topic": "ワイヤレスイヤホン"}},
        rid=4,
    )["result"]
    msg_text = prompt_get["messages"][0]["content"]["text"]
    assert "ワイヤレスイヤホン" in msg_text


def test_all_tools_roundtrip_via_streamable_http(mcp_client: TestClient):
    # search_products
    searched = _call_tool(mcp_client, "search_products", {"query": "ワイヤレスイヤホン", "limit": 5})
    assert searched["total_count"] >= 2
    assert "facets" in searched
    first = searched["products"][0]
    assert first["citation"] and first["score_label"] and first["price_label"]

    # get_product
    prod = _call_tool(mcp_client, "get_product", {"asin": "B0TEST0001"})
    assert prod["found"] is True
    assert prod["asin"] == "B0TEST0001"
    assert prod["citation"] and prod["score_label"] and prod["price_label"]

    # get_price
    price = _call_tool(mcp_client, "get_price", {"asin_or_url": "B0TEST0001"})
    assert price["found"] is True
    assert price["asin"] == "B0TEST0001"
    assert price["price"] == 29800

    # compare_products
    compared = _call_tool(mcp_client, "compare_products", {"asins": ["B0TEST0001", "B0TEST0002"]})
    assert len(compared["products"]) == 2
    assert "comparison_summary" in compared

    # find_similar_products
    similar = _call_tool(mcp_client, "find_similar_products", {"asin": "B0TEST0001"})
    assert similar["found"] is True
    assert len(similar["products"]) >= 1

    # get_recommendations
    recs = _call_tool(mcp_client, "get_recommendations", {"limit": 5})
    assert len(recs["products"]) >= 1

    # get_deals
    deals = _call_tool(mcp_client, "get_deals", {"limit": 5})
    assert "products" in deals and "available_badges" in deals

    # get_bargain
    bargain = _call_tool(mcp_client, "get_bargain", {"target_amount": 2000, "limit": 5})
    assert any(p["asin"] == "B0TEST0003" for p in bargain["products"])

    # list_categories / list_brands / list_spec_keys
    cats = _call_tool(mcp_client, "list_categories", {})
    assert cats["parents"]

    brands = _call_tool(mcp_client, "list_brands", {"query": "Anker"})
    assert brands["brands"]

    specs = _call_tool(mcp_client, "list_spec_keys", {})
    assert specs["spec_keys"]
