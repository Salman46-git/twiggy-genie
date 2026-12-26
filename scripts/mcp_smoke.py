"""Real Streamable HTTP MCP client smoke test against a running Twiggy server."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import requests
from agents.mcp import MCPServerStreamableHttp

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.agent import _server as genie_mcp_server

BASE_URL = os.getenv("TWIGGY_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
REQUIRED_TOOLS = {
    "search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order",
    "place_order", "track_order", "cancel_order",
}


def result_value(result):
    if result.isError:
        raise RuntimeError("MCP tool returned an error")
    structured = result.structuredContent or {}
    return structured.get("result", structured)


async def main() -> None:
    response = requests.post(f"{BASE_URL}/api/eval/token", json={
        "diet": "nonveg",
        "allergens": [],
        "city": "Bengaluru",
        "budget": 5000,
        # These are an explicit local test point, not a default customer location.
        "address": "MCP smoke test point at R001",
        "latitude": 13.04221,
        "longitude": 77.61355,
    }, timeout=20)
    response.raise_for_status()
    token = response.json()["token"]

    async with MCPServerStreamableHttp(
        name="Twiggy smoke client",
        params={"url": f"{BASE_URL}/mcp", "headers": {"Authorization": f"Bearer {token}"}},
        cache_tools_list=True,
        use_structured_content=True,
    ) as client:
        tools = {tool.name for tool in await client.list_tools()}
        missing = REQUIRED_TOOLS - tools
        if missing:
            raise RuntimeError(f"MCP tool discovery missed: {sorted(missing)}")
        async with genie_mcp_server(token) as genie_client:
            genie_tools = {tool.name for tool in await genie_client.list_tools()}
            if "place_order" in genie_tools:
                raise RuntimeError("Genie must not receive place_order before a user confirms a preview")
        restaurants = result_value(await client.call_tool("search_restaurants", {"city": "Bengaluru", "max_dish_price": 500}))
        if not restaurants:
            raise RuntimeError("Search returned no restaurants")
        menu = result_value(await client.call_tool("get_menu", {"restaurant_id": "R001"}))
        if not any(dish["id"] == "D0001" and dish["eligible"] for dish in menu):
            raise RuntimeError("Menu lookup did not return the expected eligible seeded dish")
        await client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
        cart = result_value(await client.call_tool("view_cart", {}))
        if cart["total"] <= 0:
            raise RuntimeError("Cart view returned an empty cart after add_to_cart")
        preview = result_value(await client.call_tool("preview_order", {}))
        placed = result_value(await client.call_tool("place_order", {
            "confirmation_id": preview["confirmation_id"],
            "user_confirmation": "yes",
        }))
        tracked = result_value(await client.call_tool("track_order", {"order_id": placed["order_id"]}))
        if placed["status"] != "PLACED" or tracked["order_id"] != placed["order_id"]:
            raise RuntimeError("MCP order placement/tracking result was inconsistent")
        cancelled = result_value(await client.call_tool("cancel_order", {"order_id": placed["order_id"]}))
        if cancelled["status"] != "CANCELLED":
            raise RuntimeError("Cancellation did not return CANCELLED")
        print(f"MCP smoke passed: {len(tools)} tools discovered; search, menu, cart, preview, placement, tracking, and cancellation worked.")

    try:
        async with MCPServerStreamableHttp(name="Unauthenticated smoke client", params={"url": f"{BASE_URL}/mcp"}) as client:
            await client.list_tools()
    except Exception:
        print("MCP bearer gate passed: unauthenticated discovery was rejected.")
    else:
        raise RuntimeError("MCP server allowed unauthenticated discovery")


if __name__ == "__main__":
    asyncio.run(main())

