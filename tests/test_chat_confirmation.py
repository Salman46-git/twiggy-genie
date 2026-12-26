import asyncio

from app.agent import handle_chat
from app.models import Conversation
from app.schemas import ChatInput
from app.services import add_to_cart, preview_order
from tests.conftest import create_user


def test_genie_requires_two_affirmatives_above_two_thousand(db_factory, monkeypatch):
    with db_factory() as db:
        user = create_user(db, diet="veg", budget=5000)
        add_to_cart(db, user, dish_id="D0003", quantity=12)
        preview = preview_order(db, user)
        conversation = Conversation(
            user_id=user.id,
            messages=[{"role": "assistant", "content": "Preview ₹2160. Reply yes."}],
            pending_confirmation_id=preview["confirmation_id"],
            pending_confirmation_total=preview["total"],
            awaiting_high_total_approval=False,
        )
        db.add(conversation)
        db.commit()

        called = []

        async def fake_place(token, confirmation_id, high_total):
            called.append((token, confirmation_id, high_total))
            return {"order_id": "test-order", "status": "PLACED", "eta_minutes": 10}

        monkeypatch.setattr("app.agent._mcp_place_order", fake_place)
        async def exercise():
            first = await handle_chat(db, user, ChatInput(message="yes", conversation_id=conversation.id), "test-token")
            assert first["order_placed"] is False
            assert "once more" in first["message"]
            assert called == []

            second = await handle_chat(db, user, ChatInput(message="yeah order this", conversation_id=conversation.id), "test-token")
            assert second["order_placed"] is True
            assert called == [("test-token", preview["confirmation_id"], True)]

        asyncio.run(exercise())

