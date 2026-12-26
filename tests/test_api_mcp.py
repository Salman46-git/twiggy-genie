from fastapi.testclient import TestClient
from app.database import get_db
from app.main import app
from app.mcp_server import mcp
from app import mcp_server


def test_eval_token_authenticates_and_profile_isolated(db_factory, monkeypatch):
    monkeypatch.setattr(mcp_server, "SessionLocal", db_factory)

    def override_db():
        with db_factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            assert client.get("/api/profile").status_code == 401
            first = client.post("/api/eval/token", json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 450})
            second = client.post("/api/eval/token", json={"diet": "jain", "allergens": [], "city": "Mumbai", "budget": 700})
            assert first.status_code == second.status_code == 200
            token_a = first.json()["token"]
            token_b = second.json()["token"]
            profile_a = client.get("/api/profile", headers={"Authorization": f"Bearer {token_a}"}).json()
            profile_b = client.get("/api/profile", headers={"Authorization": f"Bearer {token_b}"}).json()
            assert profile_a["diet"] == "veg" and profile_a["allergens"] == ["peanut"]
            assert profile_b["diet"] == "jain" and profile_b["city"] == "Mumbai"
            assert profile_a["id"] != profile_b["id"]
            cleared = client.delete("/api/cart", headers={"Authorization": f"Bearer {token_a}"})
            assert cleared.status_code == 200 and cleared.json()["items"] == []

            signup = client.post("/api/auth/signup", json={
                "email": "customer@example.test", "password": "safe-password-123", "diet": "eggetarian",
                "allergens": ["dairy"], "city": "Pune", "budget": 800,
            })
            assert signup.status_code == 200
            login = client.post("/api/auth/login", json={"email": "customer@example.test", "password": "safe-password-123"})
            assert login.status_code == 200
            assert login.json()["user"]["diet"] == "eggetarian"
    finally:
        app.dependency_overrides.clear()


def test_mcp_tool_contract_has_required_typed_tools():
    tools = {tool.name: tool for tool in mcp._tool_manager.list_tools()}
    required = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order", "track_order", "cancel_order", "clear_cart"}
    assert required <= tools.keys()
    place_schema = tools["place_order"].parameters
    assert "confirmation_id" in place_schema["properties"]
    assert "user_confirmation" in place_schema["properties"]
    assert "user_confirmation" in place_schema["required"]
    search_schema = tools["search_restaurants"].parameters["properties"]
    assert search_schema["veg_type"]["anyOf"][0]["enum"] == ["veg", "egg", "nonveg"]
    assert search_schema["max_dish_price"]["anyOf"][0]["minimum"] == 1
    add_schema = tools["add_to_cart"].parameters["properties"]
    assert add_schema["dish_id"]["pattern"] == r"^D\d{4}$"
    assert add_schema["quantity"]["minimum"] == 1
    assert add_schema["quantity"]["maximum"] == 50
    assert add_schema["veg_type"]["anyOf"][0]["enum"] == ["veg", "egg", "nonveg"]


def test_allergen_profile_validation_and_production_eval_lock(db_factory, monkeypatch):
    from contextlib import asynccontextmanager
    from app import api
    from types import SimpleNamespace
    monkeypatch.setattr(mcp_server, "SessionLocal", db_factory)
    def override_db():
        with db_factory() as db:
            yield db
    app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr(api, "get_settings", lambda: SimpleNamespace(app_env="production", cookie_secure=False, token_ttl_hours=720))
    @asynccontextmanager
    async def noop_lifespan():
        yield
    monkeypatch.setattr(mcp.session_manager, "run", noop_lifespan)
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            body = {"diet": "nonveg", "allergens": ["nuts"], "city": "Bengaluru", "budget": 500}
            assert client.post("/api/eval/token", json=body).status_code == 404
            assert client.post("/api/auth/signup", json={"email": "allergy@example.test", "password": "safe-password-123", **body}).status_code == 200
            with db_factory() as db:
                from sqlalchemy import select
                from app.models import User
                user = db.scalar(select(User).where(User.email == "allergy@example.test"))
                assert user.allergens == ["peanut", "tree_nut"]
            body["allergens"] = ["sesame"]
            body["email"] = "unknown@example.test"
            assert client.post("/api/auth/signup", json={"password": "safe-password-123", **body}).status_code == 422
    finally:
        app.dependency_overrides.clear()


def test_sensitive_routes_are_rate_limited(monkeypatch):
    import asyncio
    from collections import defaultdict, deque
    from types import SimpleNamespace
    from app import main
    monkeypatch.setattr(main, "_rate_hits", defaultdict(deque))

    async def run():
        request = SimpleNamespace(method="POST", url=SimpleNamespace(path="/api/auth/login"),
                                  client=SimpleNamespace(host="rate-limit-test"))
        async def pass_through(_):
            return "ok"
        responses = [await main.limit_sensitive_routes(request, pass_through) for _ in range(11)]
        assert responses[-1].status_code == 429
        assert all(response == "ok" for response in responses[:-1])
    asyncio.run(run())

