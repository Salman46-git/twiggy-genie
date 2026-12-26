from types import SimpleNamespace
import asyncio

import pytest

from app import agent
from app.models import Confirmation
from app.schemas import ChatInput
from app.services import add_to_cart, place_order, preview_order
from tests.conftest import create_user


class DummyServer:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None


@pytest.mark.parametrize("quantity,approvals", [(1, 1), (12, 2)])
def test_chat_preview_then_affirmative_places_with_raw_confirmation_id(db_factory, monkeypatch, quantity, approvals):
    async def run_flow():
      with db_factory() as db:
        user = create_user(db, diet="veg", budget=5000)
        add_to_cart(db, user, dish_id="D0003", quantity=quantity)
        raw_ids = []
        monkeypatch.setattr(agent, "_server", lambda *args, **kwargs: DummyServer())
        monkeypatch.setattr(agent, "_configure_model_provider", lambda *args: "test-model")

        async def fake_run(*args, **kwargs):
            preview = preview_order(db, user)
            raw_ids.append(preview["confirmation_id"])
            item = SimpleNamespace(type="tool_call_output_item", output={"confirmation_id": preview["confirmation_id"]})
            return SimpleNamespace(final_output="Preview ready", new_items=[item], raw_responses=[])

        monkeypatch.setattr(agent.Runner, "run", fake_run)
        monkeypatch.setattr(agent, "get_settings", lambda: SimpleNamespace(openai_api_key="configured", openai_base_url=None,
                                                                            openai_model="test", max_order_total_inr=2000))

        async def do_place(token, confirmation_id, high_total):
            assert confirmation_id == raw_ids[0]
            return place_order(db, user, confirmation_id=confirmation_id, user_confirmation="yes",
                               high_total_approval="yes" if high_total else None)

        monkeypatch.setattr(agent, "_mcp_place_order", do_place)
        preview_reply = await agent.handle_chat(db, user, ChatInput(message="order this"), "token")
        assert "Cart preview" in preview_reply["message"]
        saved = db.query(Confirmation).one()
        assert saved.id != raw_ids[0]  # The database retains only the SHA-256 digest.
        conversation_id = preview_reply["conversation_id"]
        for index in range(approvals):
            placed_reply = await agent.handle_chat(db, user, ChatInput(message="yes", conversation_id=conversation_id), "token")
            if index < approvals - 1:
                assert placed_reply["order_placed"] is False
                assert "Reply YES once more" in placed_reply["message"]
            else:
                assert placed_reply["order_placed"] is True
                assert placed_reply["order_id"]
        db.expunge_all()
        assert db.query(Confirmation).one().consumed_at is not None
    asyncio.run(run_flow())


def test_max_turns_fallback_uses_raw_preview_confirmation_id(db_factory, monkeypatch):
    async def run_flow():
        with db_factory() as db:
            user = create_user(db, diet="veg", budget=5000)
            add_to_cart(db, user, dish_id="D0003")

            class MaxTurnsExceeded(Exception):
                pass

            class FallbackServer(DummyServer):
                async def call_tool(self, name, arguments):
                    assert name == "preview_order"
                    data = preview_order(db, user)
                    return SimpleNamespace(isError=False, structuredContent={"result": data}, content=[])

            monkeypatch.setattr(agent, "_server", lambda *args, **kwargs: FallbackServer())
            monkeypatch.setattr(agent, "_configure_model_provider", lambda *args: "test-model")
            monkeypatch.setattr(agent, "get_settings", lambda: SimpleNamespace(openai_api_key="configured", openai_base_url=None,
                                                                                openai_model="test", max_order_total_inr=2000))

            async def fake_run(*args, **kwargs):
                add_to_cart(db, user, dish_id="D0003")
                raise MaxTurnsExceeded()

            monkeypatch.setattr(agent.Runner, "run", fake_run)

            async def do_place(token, confirmation_id, high_total):
                return place_order(db, user, confirmation_id=confirmation_id, user_confirmation="yes")

            monkeypatch.setattr(agent, "_mcp_place_order", do_place)
            preview_reply = await agent.handle_chat(db, user, ChatInput(message="order it"), "token")
            assert "Cart preview" in preview_reply["message"]
            confirmation = db.query(Confirmation).one()
            conversation_id = preview_reply["conversation_id"]
            placed = await agent.handle_chat(db, user, ChatInput(message="yes", conversation_id=conversation_id), "token")
            assert placed["order_placed"] is True
            assert confirmation.consumed_at is not None

    asyncio.run(run_flow())
