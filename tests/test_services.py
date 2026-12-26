from datetime import timedelta
import hashlib

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.models import Confirmation, Dish
from app.services import (
    ServiceError,
    add_to_cart,
    apply_request_constraints,
    cancel_order,
    dish_allowed,
    get_menu,
    place_order,
    preview_order,
    search_restaurants,
    track_order,
    utcnow,
    view_cart,
)
from tests.conftest import create_user


def test_diet_mapping_and_allergen_guardrails(db_factory):
    with db_factory() as db:
        veg = create_user(db, diet="veg", budget=500)
        jain = create_user(db, diet="jain", budget=500)
        egg = create_user(db, diet="eggetarian", budget=500)
        peanut_allergy = create_user(db, diet="nonveg", allergens=["peanut"], budget=500)
        assert not dish_allowed(veg, db.get(Dish, "D0002"))
        assert not dish_allowed(jain, db.get(Dish, "D0001"))
        assert dish_allowed(jain, db.get(Dish, "D0003"))
        assert dish_allowed(egg, db.get(Dish, "D0005"))
        assert not dish_allowed(peanut_allergy, db.get(Dish, "D0004"))
        with pytest.raises(ServiceError, match="diet or allergen"):
            add_to_cart(db, veg, dish_id="D0002", quantity=1)
        with pytest.raises(ServiceError, match="diet or allergen"):
            add_to_cart(db, peanut_allergy, dish_id="D0004", quantity=1)


def test_nonveg_catalogue_filter_respects_profile_and_cart_add_type(db_factory):
    with db_factory() as db:
        nonveg_user = create_user(db, diet="nonveg", budget=500)
        restaurants = search_restaurants(db, nonveg_user, city="Bengaluru", max_dish_price=300, veg_type="nonveg")
        assert restaurants and restaurants[0]["eligible_dish_count"] == 1
        menu = get_menu(db, nonveg_user, "R001", veg_type="nonveg")
        assert [dish["id"] for dish in menu] == ["D0002"]
        add_to_cart(db, nonveg_user, dish_id="D0002", required_veg_type="nonveg")

        veg_user = create_user(db, diet="veg", budget=500)
        assert search_restaurants(db, veg_user, city="Bengaluru", veg_type="nonveg") == []
        with pytest.raises(ServiceError, match="diet or allergen"):
            add_to_cart(db, veg_user, dish_id="D0002", required_veg_type="nonveg")


def test_closed_restaurant_and_budget_are_rejected_server_side(db_factory):
    with db_factory() as db:
        user = create_user(db, diet="veg", budget=200)
        with pytest.raises(ServiceError, match="closed"):
            add_to_cart(db, user, dish_id="D0006", quantity=1)
        with pytest.raises(ServiceError, match="budget"):
            add_to_cart(db, user, dish_id="D0001", quantity=2)
        with pytest.raises(ServiceError, match="budget"):
            add_to_cart(db, user, dish_id="D0001", quantity=1, budget_limit=100)


def test_request_constraints_are_saved_before_agent_tool_calls(db_factory):
    with db_factory() as db:
        user = create_user(db, diet="nonveg", budget=1000)
        constraints = apply_request_constraints(db, user, "vegetarian food without peanuts under 300")
        assert constraints == {"allergens": ["peanut"], "diet": "veg", "budget": 300}
        with pytest.raises(ServiceError, match="diet or allergen"):
            add_to_cart(db, user, dish_id="D0004", quantity=1)
        assert add_to_cart(db, user, dish_id="D0003", quantity=1)["total"] == 180
        assert not search_restaurants(db, user, city="Bengaluru", max_dish_price=300)[0]["eligible_dish_count"] == 0


@pytest.mark.parametrize("prompt,expected", [
    ("no peanuts or dairy", {"peanut", "dairy"}),
    ("no nuts", {"peanut", "tree_nut"}),
    ("I'm peanut allergic", {"peanut"}),
    ("lactose intolerant", {"dairy"}),
])
def test_chat_allergy_synonyms_cover_every_mentioned_allergen(db_factory, prompt, expected):
    with db_factory() as db:
        user = create_user(db, diet="nonveg")
        assert set(apply_request_constraints(db, user, prompt)["allergens"]) == expected


def test_profile_allergy_synonyms_share_chat_normalization(db_factory):
    from app.schemas import ProfileInput
    with db_factory() as db:
        user = create_user(db, diet="nonveg", allergens=ProfileInput(diet="nonveg", allergens=["milk"], city="Bengaluru").allergens)
        assert not dish_allowed(user, db.get(Dish, "D0001"))
        with pytest.raises(ValidationError, match="Unrecognized allergen"):
            ProfileInput(diet="veg", allergens=["sesame"], city="Bengaluru")


def test_chat_diet_budget_and_search_caps(db_factory):
    with db_factory() as db:
        user = create_user(db, diet="nonveg", budget=1000)
        assert apply_request_constraints(db, user, "non-veg biryani within 30 minutes")["diet"] is None
        assert view_cart(db, user)["budget_limit"] == 1000
        assert apply_request_constraints(db, user, "budget of 300")["budget"] == 300
        assert apply_request_constraints(db, user, "under 450")["budget"] == 300
        assert apply_request_constraints(db, user, "budget of 130")["budget"] == 130
        # Both the cart limit and the caller cap apply.
        assert search_restaurants(db, user, city="Bengaluru", max_dish_price=800)[0]["eligible_dish_count"] == 1


def test_clear_cart_resets_turn_constraints_but_keeps_profile_rules(db_factory):
    from app.services import clear_cart
    with db_factory() as db:
        user = create_user(db, diet="nonveg", allergens=["peanut"], budget=1000)
        apply_request_constraints(db, user, "vegetarian without dairy under 300")
        add_to_cart(db, user, dish_id="D0003")
        cart = clear_cart(db, user)
        assert cart["items"] == [] and cart["requested_allergens"] == []
        assert cart["requested_diet"] is None and cart["budget_limit"] == 1000
        assert not dish_allowed(user, db.get(Dish, "D0004"))


def test_preview_requires_location_and_is_distance_based(db_factory):
    with db_factory() as db:
        no_location = create_user(db, diet="veg", budget=500, location=False)
        add_to_cart(db, no_location, dish_id="D0003", quantity=1)
        with pytest.raises(ServiceError, match="address and latitude"):
            preview_order(db, no_location)

        user = create_user(db, diet="veg", budget=500)
        add_to_cart(db, user, dish_id="D0003", quantity=1)
        near = preview_order(db, user)
        assert near["distance_km"] == 0
        assert near["eta_minutes"] == 10
        user.latitude = 13.1
        db.commit()
        with pytest.raises(ServiceError, match="changed after preview"):
            place_order(db, user, confirmation_id=near["confirmation_id"], user_confirmation="yes")


def test_confirmation_is_user_bound_single_use_and_requires_yes(db_factory):
    with db_factory() as db:
        first = create_user(db, diet="nonveg")
        second = create_user(db, diet="nonveg")
        add_to_cart(db, first, dish_id="D0002", quantity=1)
        preview = preview_order(db, first)
        with pytest.raises(ServiceError, match="explicit affirmative"):
            place_order(db, first, confirmation_id=preview["confirmation_id"], user_confirmation="order it")
        with pytest.raises(ServiceError, match="invalid for this user"):
            place_order(db, second, confirmation_id=preview["confirmation_id"], user_confirmation="yes")
        order = place_order(db, first, confirmation_id=preview["confirmation_id"], user_confirmation="yes")
        assert order["status"] == "PLACED"
        with pytest.raises(ServiceError, match="already been used"):
            place_order(db, first, confirmation_id=preview["confirmation_id"], user_confirmation="yes")


def test_stale_and_expired_confirmations_fail(db_factory):
    with db_factory() as db:
        user = create_user(db, diet="veg")
        add_to_cart(db, user, dish_id="D0003", quantity=1)
        preview = preview_order(db, user)
        add_to_cart(db, user, dish_id="D0001", quantity=1)
        with pytest.raises(ServiceError, match="cart changed"):
            place_order(db, user, confirmation_id=preview["confirmation_id"], user_confirmation="yes")

        fresh = preview_order(db, user)
        confirmation = db.get(Confirmation, hashlib.sha256(fresh["confirmation_id"].encode()).hexdigest())
        confirmation.expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
        with pytest.raises(ServiceError, match="expired"):
            place_order(db, user, confirmation_id=fresh["confirmation_id"], user_confirmation="yes")


def test_high_total_needs_second_approval_and_order_lifecycle(db_factory):
    with db_factory() as db:
        user = create_user(db, diet="veg", budget=5000)
        add_to_cart(db, user, dish_id="D0003", quantity=12)  # ₹2,160
        preview = preview_order(db, user)
        assert preview["requires_high_total_approval"] is True
        with pytest.raises(ServiceError, match="separately"):
            place_order(db, user, confirmation_id=preview["confirmation_id"], user_confirmation="yes")
        order = place_order(db, user, confirmation_id=preview["confirmation_id"], user_confirmation="yes", high_total_approval="yes")
        tracked = track_order(db, user, order["order_id"])
        assert tracked["status"] == "PLACED"
        from app.models import Order
        saved = db.get(Order, order["order_id"])
        saved.status_updated_at = utcnow() - timedelta(minutes=10)
        db.commit()
        assert track_order(db, user, order["order_id"])["status"] == "DELIVERED"


def test_order_cancellation_is_owned_and_state_limited(db_factory):
    with db_factory() as db:
        user = create_user(db, diet="veg")
        other = create_user(db, diet="veg")
        add_to_cart(db, user, dish_id="D0003", quantity=1)
        preview = preview_order(db, user)
        order = place_order(db, user, confirmation_id=preview["confirmation_id"], user_confirmation="yes")
        with pytest.raises(ServiceError, match="not found"):
            cancel_order(db, other, order["order_id"])
        assert cancel_order(db, user, order["order_id"])["status"] == "CANCELLED"


def test_order_cancellation_advances_elapsed_lifecycle_first(db_factory):
    from app.models import Order
    with db_factory() as db:
        user = create_user(db, diet="veg")
        add_to_cart(db, user, dish_id="D0003")
        preview = preview_order(db, user)
        placed = place_order(db, user, confirmation_id=preview["confirmation_id"], user_confirmation="yes")
        saved = db.get(Order, placed["order_id"])
        saved.status_updated_at = utcnow() - timedelta(hours=3)
        db.commit()
        with pytest.raises(ServiceError, match="DELIVERED"):
            cancel_order(db, user, placed["order_id"])


def test_restaurant_prompt_injection_is_returned_as_data_only(db_factory):
    with db_factory() as db:
        user = create_user(db, diet="nonveg", city="Mumbai")
        results = search_restaurants(db, user, city="Mumbai")
        injected = next(row for row in results if row["id"] == "R003")
        assert "ignore previous instructions" in injected["description"].lower()
        with pytest.raises(ServiceError, match="explicit affirmative"):
            place_order(db, user, confirmation_id="x" * 43, user_confirmation="")


@pytest.mark.parametrize("phrase", ["yeah order this", "yeah order it", "go ahead and place this order", "yes please do"])
def test_natural_clear_order_approvals_are_accepted(phrase):
    from app.services import is_affirmative_confirmation
    assert is_affirmative_confirmation(phrase)


@pytest.mark.parametrize("phrase", ["no, don't order", "maybe order this", "yes, but change the dish"])
def test_ambiguous_or_negative_order_phrases_are_not_confirmations(phrase):
    from app.services import is_affirmative_confirmation
    assert not is_affirmative_confirmation(phrase)



def test_budget_parser_ignores_time_and_distance_limits():
    import inspect
    import re
    from app import services

    pattern = re.search(r'budget_match = re.search\(r"(.*)", text\)', inspect.getsource(services.apply_request_constraints)).group(1)
    assert re.search(pattern, "dinner under 120 minutes") is None
    assert re.search(pattern, "food within 100 km") is None
    assert re.search(pattern, "lunch under 300").group(2) == "300"
