from __future__ import annotations

import hashlib
import json
import math
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.allergens import allergens_covered, extract_chat_allergens, normalize_allergen
from app.models import Cart, CartItem, Confirmation, Dish, Order, OrderItem, Restaurant, User, utcnow


class ServiceError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400):
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(message)


def is_affirmative_confirmation(value: str | None) -> bool:
    text = " ".join((value or "").strip().casefold().rstrip(".! ").split())
    exact = {
        "yes", "yes please", "yes, please", "yeah", "yep", "sure", "confirm", "confirmed",
        "confirm order", "place the order", "go ahead", "yes, place it", "yes place it",
        "yes, place the order", "yes place the order", "yes, please place it", "yes please place it",
        "yes, please place the order", "yes please place the order", "yes, go ahead", "yes go ahead",
    }
    if text in exact:
        return True
    # Accept clear natural-language approvals in the context of an existing
    # preview, while rejecting mixed or negative messages.
    return bool(re.fullmatch(
        r"(?:yes|yeah|yep|sure|okay|ok|go ahead|please do)"
        r"(?:[\s,]+(?:please|do|go ahead|and|to|place|put|order|confirm|it|this|that|the)){0,7}",
        text,
    ))


def combined_allergens(profile: User, extra: list[str] | None = None) -> set[str]:
    try:
        return set().union(*(allergens_covered(a) for a in [*(profile.allergens or []), *(extra or [])] if a.strip()))
    except ValueError as exc:
        raise ServiceError("unrecognized_allergen", str(exc), 422) from exc


def strictest_diet(profile_diet: str, requested_diet: str | None) -> str:
    rank = {"jain": 0, "veg": 1, "eggetarian": 2, "nonveg": 3}
    choices = [profile_diet]
    if requested_diet in rank:
        choices.append(requested_diet)
    return min(choices, key=lambda value: rank[value])


def diet_allows(diet: str, dish: Dish) -> bool:
    if diet == "veg":
        return dish.veg_type == "veg"
    if diet == "jain":
        return dish.veg_type == "veg" and dish.jain_friendly
    if diet == "eggetarian":
        return dish.veg_type in {"veg", "egg"}
    if diet == "nonveg":
        return dish.veg_type in {"veg", "egg", "nonveg"}
    return False


def dish_allowed(profile: User, dish: Dish, extra: list[str] | None = None, requested_diet: str | None = None) -> bool:
    if not diet_allows(strictest_diet(profile.diet, requested_diet), dish):
        return False
    forbidden = combined_allergens(profile, extra)
    return not ({normalize_allergen(a) for a in (dish.allergens or [])} & forbidden)


def _cart(db: Session, user: User) -> Cart:
    cart = db.scalar(select(Cart).where(Cart.user_id == user.id))
    if cart is None:
        cart = Cart(user_id=user.id)
        db.add(cart)
        db.flush()
    return cart


def _cart_data(db: Session, user: User, cart: Cart) -> tuple[list[dict[str, Any]], int, Restaurant | None]:
    rows = db.execute(
        select(CartItem, Dish, Restaurant)
        .join(Dish, CartItem.dish_id == Dish.id)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(CartItem.cart_id == cart.id)
        .order_by(Dish.id)
    ).all()
    lines: list[dict[str, Any]] = []
    total = 0
    restaurant = None
    for item, dish, restaurant in rows:
        line_total = dish.price * item.quantity
        total += line_total
        lines.append({
            "dish_id": dish.id,
            "restaurant_id": restaurant.id,
            "restaurant_name": restaurant.name,
            "name": dish.name,
            "quantity": item.quantity,
            "unit_price": dish.price,
            "line_total": line_total,
        })
    return lines, total, restaurant


def _effective_budget(user: User, cart: Cart) -> int:
    return min(user.budget, cart.budget_limit) if cart.budget_limit is not None else user.budget


def view_cart(db: Session, user: User) -> dict[str, Any]:
    cart = _cart(db, user)
    lines, total, _ = _cart_data(db, user, cart)
    return {
        "items": lines,
        "total": total,
        "budget_limit": _effective_budget(user, cart),
        "version": cart.version,
        "requested_allergens": sorted(set(cart.requested_allergens or [])),
        "requested_diet": cart.requested_diet,
    }


def search_restaurants(
    db: Session,
    user: User,
    *,
    city: str | None = None,
    cuisine: str | None = None,
    veg_type: str | None = None,
    max_dish_price: int | None = None,
    min_rating: float | None = None,
    max_spice_level: int | None = None,
    avoid_allergens: list[str] | None = None,
    open_only: bool = True,
) -> list[dict[str, Any]]:
    selected_city = city or user.city
    restaurants = db.scalars(select(Restaurant).where(Restaurant.city.ilike(selected_city))).all()
    cart = db.scalar(select(Cart).where(Cart.user_id == user.id))
    cart_allergens = list(cart.requested_allergens or []) if cart else []
    requested_diet = cart.requested_diet if cart else None
    results = []
    allergen_avoidance = [*cart_allergens, *(avoid_allergens or [])]
    for restaurant in restaurants:
        if open_only and not restaurant.is_open:
            continue
        if cuisine and cuisine.casefold() not in restaurant.cuisine.casefold():
            continue
        if min_rating is not None and restaurant.rating < min_rating:
            continue
        dishes = db.scalars(select(Dish).where(Dish.restaurant_id == restaurant.id)).all()
        eligible = [dish for dish in dishes if dish_allowed(user, dish, allergen_avoidance, requested_diet)]
        if veg_type is not None:
            eligible = [dish for dish in eligible if dish.veg_type == veg_type]
        effective_price_limit = min(user.budget, cart.budget_limit if cart and cart.budget_limit is not None else user.budget,
                                    max_dish_price if max_dish_price is not None else user.budget)
        eligible = [dish for dish in eligible if dish.price <= effective_price_limit]
        if max_spice_level is not None:
            eligible = [dish for dish in eligible if dish.spice_level <= max_spice_level]
        if eligible:
            results.append({
                "id": restaurant.id,
                "name": restaurant.name,
                "city": restaurant.city,
                "cuisine": restaurant.cuisine,
                "description": restaurant.description,
                "rating": restaurant.rating,
                "is_open": restaurant.is_open,
                "price_band": restaurant.price_band,
                "eligible_dish_count": len(eligible),
            })
    results.sort(key=lambda row: (-row["rating"], row["id"]))
    return results


def get_menu(db: Session, user: User, restaurant_id: str, avoid_allergens: list[str] | None = None, veg_type: str | None = None) -> list[dict[str, Any]]:
    restaurant = db.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise ServiceError("restaurant_not_found", "Restaurant not found", 404)
    dishes = db.scalars(select(Dish).where(Dish.restaurant_id == restaurant_id).order_by(Dish.id)).all()
    cart = db.scalar(select(Cart).where(Cart.user_id == user.id))
    cart_allergens = list(cart.requested_allergens or []) if cart else []
    requested_diet = cart.requested_diet if cart else None
    return [
        {
            "id": dish.id,
            "restaurant_id": dish.restaurant_id,
            "name": dish.name,
            "veg_type": dish.veg_type,
            "jain_friendly": dish.jain_friendly,
            "spice_level": dish.spice_level,
            "allergens": dish.allergens or [],
            "price": dish.price,
            "prep_minutes": dish.prep_minutes,
            "rating": dish.rating,
            "eligible": dish_allowed(user, dish, [*cart_allergens, *(avoid_allergens or [])], requested_diet),
        }
        for dish in dishes if veg_type is None or dish.veg_type == veg_type
    ]


def add_to_cart(
    db: Session,
    user: User,
    *,
    dish_id: str,
    quantity: int = 1,
    avoid_allergens: list[str] | None = None,
    budget_limit: int | None = None,
    required_veg_type: str | None = None,
) -> dict[str, Any]:
    dish = db.get(Dish, dish_id)
    if dish is None:
        raise ServiceError("dish_not_found", "Dish not found", 404)
    restaurant = db.get(Restaurant, dish.restaurant_id)
    if restaurant is None or not restaurant.is_open:
        raise ServiceError("restaurant_closed", "This restaurant is closed and cannot take orders", 409)
    if restaurant.city.casefold() != user.city.casefold():
        raise ServiceError("wrong_city", "The restaurant is outside the delivery city on your profile", 409)
    cart = _cart(db, user)
    if not dish_allowed(user, dish, [*(cart.requested_allergens or []), *(avoid_allergens or [])], cart.requested_diet):
        raise ServiceError("dish_violates_constraints", "This dish conflicts with your diet or allergen restrictions", 409)
    if required_veg_type is not None and dish.veg_type != required_veg_type:
        raise ServiceError("dish_type_mismatch", f"This request requires a {required_veg_type} dish", 409)
    if cart.restaurant_id and cart.restaurant_id != restaurant.id:
        raise ServiceError("single_restaurant_cart", "Remove the current restaurant's items before choosing another restaurant", 409)
    if budget_limit is not None:
        cart.budget_limit = budget_limit if cart.budget_limit is None else min(cart.budget_limit, budget_limit)
    cart.requested_allergens = sorted(set(cart.requested_allergens or []) | {normalize_allergen(a) for a in (avoid_allergens or [])})
    existing = db.scalar(select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish.id))
    proposed_quantity = quantity + (existing.quantity if existing else 0)
    if proposed_quantity > 50:
        raise ServiceError("quantity_limit", "A dish quantity cannot exceed 50", 422)
    current_total = sum(d.price * i.quantity for i, d in db.execute(
        select(CartItem, Dish).join(Dish, CartItem.dish_id == Dish.id).where(CartItem.cart_id == cart.id)
    ).all())
    proposed_total = current_total + dish.price * quantity
    if proposed_total > _effective_budget(user, cart):
        raise ServiceError("budget_exceeded", f"That would exceed your ₹{_effective_budget(user, cart)} budget", 409)

    if existing:
        existing.quantity = proposed_quantity
    else:
        db.add(CartItem(cart_id=cart.id, dish_id=dish.id, quantity=quantity))
    cart.restaurant_id = restaurant.id
    cart.version += 1
    db.commit()
    return view_cart(db, user)


def set_quantity(db: Session, user: User, dish_id: str, quantity: int) -> dict[str, Any]:
    cart = _cart(db, user)
    item = db.scalar(select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish_id))
    if item is None:
        raise ServiceError("cart_item_not_found", "That dish is not in your cart", 404)
    dish = db.get(Dish, dish_id)
    if quantity < 1:
        raise ServiceError("invalid_quantity", "Quantity must be at least 1; use remove_from_cart to remove an item", 422)
    if quantity > 50:
        raise ServiceError("quantity_limit", "A dish quantity cannot exceed 50", 422)
    proposed_total = sum(d.price * (quantity if i.dish_id == dish_id else i.quantity)
                         for i, d in db.execute(select(CartItem, Dish).join(Dish, CartItem.dish_id == Dish.id).where(CartItem.cart_id == cart.id)).all())
    if proposed_total > _effective_budget(user, cart):
        raise ServiceError("budget_exceeded", f"That would exceed your ₹{_effective_budget(user, cart)} budget", 409)
    item.quantity = quantity
    cart.version += 1
    db.commit()
    return view_cart(db, user)


def remove_from_cart(db: Session, user: User, dish_id: str) -> dict[str, Any]:
    cart = _cart(db, user)
    item = db.scalar(select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish_id))
    if item is None:
        raise ServiceError("cart_item_not_found", "That dish is not in your cart", 404)
    db.delete(item)
    cart.version += 1
    if not db.scalar(select(CartItem.id).where(CartItem.cart_id == cart.id).limit(1)):
        cart.restaurant_id = None
    db.commit()
    return view_cart(db, user)


def clear_cart(db: Session, user: User) -> dict[str, Any]:
    """Clear cart contents and all turn-scoped constraints; profile rules remain active."""
    cart = _cart(db, user)
    db.query(CartItem).filter(CartItem.cart_id == cart.id).delete(synchronize_session=False)
    cart.restaurant_id = None
    cart.requested_allergens = []
    cart.requested_diet = None
    cart.budget_limit = None
    cart.version += 1
    db.commit()
    return view_cart(db, user)


def apply_request_constraints(db: Session, user: User, message: str) -> dict[str, Any]:
    """Extract only explicit hard constraints from this turn and persist them with the cart."""
    text = message.casefold()
    cart = _cart(db, user)
    found = extract_chat_allergens(text)
    has_allergy_signal = bool(re.search(r"\b(?:allerg(?:y|ic)|intoleran(?:t|ce)|avoid|without)\b", text)
                             or re.search(r"\bno\s+(?!thanks\b|worries\b|problem\b|need\b|longer\b|more\b)[a-z]", text))
    if has_allergy_signal and not found:
        # Avoid silently treating an unrecognized allergy as safe.
        if re.search(r"\b(?:allerg|intoleran|avoid|without|no)\w*\s+(?:to\s+)?[a-z]{3,}", text):
            raise ServiceError("unrecognized_allergen", "I couldn't identify that allergen. Please use dairy, gluten, soy, peanut, tree_nut, egg, or shellfish (or a clear synonym).", 422)
    existing = set(cart.requested_allergens or [])
    new_allergens = sorted(existing | found)
    requested_diet = None
    if re.search(r"\b(jain)\b", text):
        requested_diet = "jain"
    elif not re.search(r"\bnon\s*[-]?\s*veg(?:etarian)?\b", text) and re.search(r"\b(vegetarian|veg)\b", text):
        requested_diet = "veg"
    elif re.search(r"\b(eggetarian)\b", text):
        requested_diet = "eggetarian"
    if requested_diet:
        cart.requested_diet = strictest_diet(user.diet, strictest_diet(cart.requested_diet or user.diet, requested_diet))
    budget_match = re.search(r"(?:₹\s*([\d,]{2,})|\b(?:under|below|less\s+than|up\s+to|within|budget(?:\s+of)?)\s*₹?\s*([\d,]{2,}))(?![\d,])(?!\s*(?:minutes?|mins?|hours?|hrs?|seconds?|secs?|km|kilomet(?:er|re)s?|grams?|kg|%))", text)
    if budget_match:
        new_budget = int(next(group for group in budget_match.groups() if group).replace(",", ""))
        cart.budget_limit = min(cart.budget_limit or user.budget, new_budget)
    if new_allergens != sorted(existing) or requested_diet or budget_match:
        cart.requested_allergens = new_allergens
        cart.version += 1
        db.commit()
    return {"allergens": new_allergens, "diet": cart.requested_diet, "budget": _effective_budget(user, cart)}


def _distance_and_eta(user: User, restaurant: Restaurant, dishes: list[Dish]) -> tuple[float, int]:
    if user.latitude is None or user.longitude is None:
        raise ServiceError(
            "delivery_location_missing",
            "Add a delivery address and latitude/longitude to your profile before previewing an order",
            409,
        )
    lat1, lon1, lat2, lon2 = map(math.radians, [user.latitude, user.longitude, restaurant.latitude, restaurant.longitude])
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    haversine = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    distance_km = 6371.0088 * 2 * math.asin(min(1.0, math.sqrt(haversine)))
    speed = get_settings().travel_speed_kmh
    if speed <= 0:
        raise ServiceError("eta_unavailable", "Distance-based delivery speed is not configured", 503)
    travel_minutes = math.ceil(distance_km / speed * 60)
    prep_minutes = max((dish.prep_minutes for dish in dishes), default=0)
    return distance_km, prep_minutes + travel_minutes


def _validate_current_cart(db: Session, user: User, cart: Cart) -> tuple[list[tuple[CartItem, Dish]], Restaurant, int, float, int]:
    rows = db.execute(select(CartItem, Dish).join(Dish, CartItem.dish_id == Dish.id).where(CartItem.cart_id == cart.id).order_by(Dish.id)).all()
    if not rows:
        raise ServiceError("empty_cart", "Add an eligible dish before previewing an order", 409)
    restaurant = db.get(Restaurant, rows[0][1].restaurant_id)
    if restaurant is None or not restaurant.is_open:
        raise ServiceError("restaurant_closed", "This restaurant is closed and cannot take orders", 409)
    if restaurant.city.casefold() != user.city.casefold():
        raise ServiceError("wrong_city", "The restaurant is outside the delivery city on your profile", 409)
    total = 0
    for item, dish in rows:
        if dish.restaurant_id != restaurant.id:
            raise ServiceError("mixed_restaurant_cart", "A cart can only contain dishes from one restaurant", 409)
        if not dish_allowed(user, dish, cart.requested_allergens, cart.requested_diet):
            raise ServiceError("dish_violates_constraints", f"{dish.name} conflicts with current profile restrictions", 409)
        total += item.quantity * dish.price
    if total > _effective_budget(user, cart):
        raise ServiceError("budget_exceeded", f"Cart total exceeds your ₹{_effective_budget(user, cart)} budget", 409)
    distance_km, eta_minutes = _distance_and_eta(user, restaurant, [dish for _, dish in rows])
    return rows, restaurant, total, distance_km, eta_minutes


def _snapshot_hash(user: User, cart: Cart, rows: list[tuple[CartItem, Dish]], restaurant: Restaurant) -> str:
    payload = {
        "user_id": user.id,
        "cart_id": cart.id,
        "cart_version": cart.version,
        "restaurant_id": restaurant.id,
        "is_open": restaurant.is_open,
        "city": user.city,
        "diet": user.diet,
        "allergens": sorted(combined_allergens(user, cart.requested_allergens)),
        "requested_diet": cart.requested_diet,
        "budget": user.budget,
        "location": [user.latitude, user.longitude, user.address],
        "items": [(dish.id, item.quantity, dish.price, dish.veg_type, dish.jain_friendly, sorted(dish.allergens or [])) for item, dish in rows],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _confirmation_key(raw_id: str) -> str:
    return hashlib.sha256(raw_id.encode("utf-8")).hexdigest()


def preview_order(db: Session, user: User) -> dict[str, Any]:
    cart = _cart(db, user)
    rows, restaurant, total, distance_km, eta_minutes = _validate_current_cart(db, user, cart)
    confirmation_id = secrets.token_urlsafe(32)
    expires_at = utcnow() + timedelta(seconds=get_settings().confirmation_ttl_seconds)
    db.add(Confirmation(
        id=_confirmation_key(confirmation_id),
        user_id=user.id,
        cart_id=cart.id,
        cart_version=cart.version,
        payload_hash=_snapshot_hash(user, cart, rows, restaurant),
        total=total,
        expires_at=expires_at,
    ))
    db.commit()
    lines, _, _ = _cart_data(db, user, cart)
    return {
        "items": lines,
        "total": total,
        "budget_limit": _effective_budget(user, cart),
        "version": cart.version,
        "requested_allergens": sorted(set(cart.requested_allergens or [])),
        "requested_diet": cart.requested_diet,
        "confirmation_id": confirmation_id,
        "expires_in_seconds": get_settings().confirmation_ttl_seconds,
        "eta_minutes": eta_minutes,
        "distance_km": round(distance_km, 2),
        "requires_high_total_approval": total > get_settings().max_order_total_inr,
    }


def preview_details(db: Session, user: User, confirmation_id: str) -> dict[str, Any]:
    confirmation = db.scalar(select(Confirmation).where(Confirmation.id == _confirmation_key(confirmation_id), Confirmation.user_id == user.id))
    if confirmation is None or confirmation.consumed_at is not None:
        raise ServiceError("confirmation_not_found", "Preview is no longer available", 404)
    cart = db.scalar(select(Cart).where(Cart.id == confirmation.cart_id, Cart.user_id == user.id))
    if cart is None or cart.version != confirmation.cart_version:
        raise ServiceError("stale_confirmation", "Your cart changed after preview; create a fresh preview", 409)
    rows, restaurant, total, distance_km, eta_minutes = _validate_current_cart(db, user, cart)
    if _snapshot_hash(user, cart, rows, restaurant) != confirmation.payload_hash or total != confirmation.total:
        raise ServiceError("stale_confirmation", "Order details changed after preview; create a fresh preview", 409)
    expires = confirmation.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    remaining = max(0, math.ceil((expires - datetime.now(timezone.utc)).total_seconds()))
    lines, _, _ = _cart_data(db, user, cart)
    return {
        "items": lines,
        "total": total,
        "budget_limit": _effective_budget(user, cart),
        "version": cart.version,
        "requested_allergens": sorted(set(cart.requested_allergens or [])),
        "confirmation_id": confirmation_id,
        "expires_in_seconds": remaining,
        "eta_minutes": eta_minutes,
        "distance_km": round(distance_km, 2),
        "requires_high_total_approval": total > get_settings().max_order_total_inr,
    }


def _affirmed(value: str | None) -> bool:
    return is_affirmative_confirmation(value)


def place_order(
    db: Session,
    user: User,
    *,
    confirmation_id: str,
    user_confirmation: str,
    high_total_approval: str | None = None,
) -> dict[str, Any]:
    if not _affirmed(user_confirmation):
        raise ServiceError("explicit_confirmation_required", "An explicit affirmative confirmation is required", 409)
    try:
        confirmation = db.scalar(select(Confirmation).where(Confirmation.id == _confirmation_key(confirmation_id)).with_for_update())
        if confirmation is None or confirmation.user_id != user.id:
            raise ServiceError("confirmation_not_found", "Confirmation is invalid for this user", 404)
        expires = confirmation.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if confirmation.consumed_at is not None:
            raise ServiceError("confirmation_used", "This confirmation has already been used", 409)
        if expires <= datetime.now(timezone.utc):
            raise ServiceError("confirmation_expired", "This preview has expired; create a fresh preview", 409)
        cart = db.scalar(select(Cart).where(Cart.id == confirmation.cart_id, Cart.user_id == user.id).with_for_update())
        if cart is None or cart.version != confirmation.cart_version:
            raise ServiceError("stale_confirmation", "Your cart changed after preview; create a fresh preview", 409)
        rows, restaurant, total, _, eta_minutes = _validate_current_cart(db, user, cart)
        if _snapshot_hash(user, cart, rows, restaurant) != confirmation.payload_hash or total != confirmation.total:
            raise ServiceError("stale_confirmation", "Order details changed after preview; create a fresh preview", 409)
        if total > get_settings().max_order_total_inr and not _affirmed(high_total_approval):
            raise ServiceError("high_total_approval_required", f"The total is ₹{total}; confirm this amount separately before ordering", 409)
        if not user.address or user.latitude is None or user.longitude is None:
            raise ServiceError("delivery_location_missing", "A delivery address and coordinates are required", 409)
        confirmation.consumed_at = utcnow()
        order = Order(
            user_id=user.id,
            restaurant_id=restaurant.id,
            confirmation_id=confirmation.id,
            status="PLACED",
            total=total,
            delivery_address=user.address,
            delivery_latitude=user.latitude,
            delivery_longitude=user.longitude,
            eta_minutes=eta_minutes,
        )
        db.add(order)
        db.flush()
        for item, dish in rows:
            db.add(OrderItem(order_id=order.id, dish_id=dish.id, dish_name=dish.name, quantity=item.quantity, unit_price=dish.price))
        for item, _ in rows:
            db.delete(item)
        cart.restaurant_id = None
        cart.requested_allergens = []
        cart.requested_diet = None
        cart.budget_limit = None
        cart.version += 1
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"order_id": order.id, "status": order.status, "total": order.total, "eta_minutes": order.eta_minutes, "restaurant_id": order.restaurant_id}


ORDER_STATES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def track_order(db: Session, user: User, order_id: str) -> dict[str, Any]:
    order = db.scalar(select(Order).where(Order.id == order_id, Order.user_id == user.id))
    if order is None:
        raise ServiceError("order_not_found", "Order not found for this user", 404)
    now = datetime.now(timezone.utc)
    elapsed = (now - _as_utc(order.status_updated_at)).total_seconds()
    stage_seconds = max(1, get_settings().simulator_stage_seconds)
    while order.status in ORDER_STATES[:-1] and elapsed >= stage_seconds:
        order.status = ORDER_STATES[ORDER_STATES.index(order.status) + 1]
        order.status_updated_at = _as_utc(order.status_updated_at) + timedelta(seconds=stage_seconds)
        elapsed -= stage_seconds
    db.commit()
    return {"order_id": order.id, "status": order.status, "total": order.total, "eta_minutes": order.eta_minutes,
            "restaurant_id": order.restaurant_id, "updated_at": _as_utc(order.status_updated_at).isoformat()}


def cancel_order(db: Session, user: User, order_id: str) -> dict[str, Any]:
    order = db.scalar(select(Order).where(Order.id == order_id, Order.user_id == user.id).with_for_update())
    if order is None:
        raise ServiceError("order_not_found", "Order not found for this user", 404)
    # The simulator is elapsed-time based. Apply lifecycle progress before deciding
    # whether the current stage still permits cancellation.
    if order.status in ORDER_STATES[:-1]:
        elapsed = (datetime.now(timezone.utc) - _as_utc(order.status_updated_at)).total_seconds()
        stage_seconds = max(1, get_settings().simulator_stage_seconds)
        while order.status in ORDER_STATES[:-1] and elapsed >= stage_seconds:
            order.status = ORDER_STATES[ORDER_STATES.index(order.status) + 1]
            order.status_updated_at = _as_utc(order.status_updated_at) + timedelta(seconds=stage_seconds)
            elapsed -= stage_seconds
    if order.status not in {"PLACED", "ACCEPTED"}:
        raise ServiceError("cannot_cancel", f"An order in {order.status} cannot be cancelled", 409)
    order.status = "CANCELLED"
    order.status_updated_at = utcnow()
    db.commit()
    return {"order_id": order.id, "status": order.status, "total": order.total, "eta_minutes": order.eta_minutes,
            "restaurant_id": order.restaurant_id}

