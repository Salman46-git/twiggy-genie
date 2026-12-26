from __future__ import annotations

from typing import Annotated, Literal, TypedDict

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import AnyHttpUrl
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal
from app.models import ApiToken, Cart, User
from app.security import hash_token, user_from_token
from app.services import (
    ServiceError,
    add_to_cart as add_to_cart_service,
    cancel_order as cancel_order_service,
    clear_cart as clear_cart_service,
    get_menu as get_menu_service,
    place_order as place_order_service,
    preview_order as preview_order_service,
    remove_from_cart as remove_from_cart_service,
    search_restaurants as search_restaurants_service,
    set_quantity as set_quantity_service,
    track_order as track_order_service,
    view_cart as view_cart_service,
)


class RestaurantRow(TypedDict):
    id: str
    name: str
    city: str
    cuisine: str
    description: str
    rating: float
    is_open: bool
    price_band: int
    eligible_dish_count: int
    featured_dishes: list[DishRow]


class DishRow(TypedDict):
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float
    eligible: bool


class CartLine(TypedDict):
    dish_id: str
    restaurant_id: str
    restaurant_name: str
    name: str
    quantity: int
    unit_price: int
    line_total: int


class CartResult(TypedDict):
    items: list[CartLine]
    total: int
    budget_limit: int
    version: int
    requested_allergens: list[str]
    requested_diet: str | None


class PreviewResult(CartResult):
    confirmation_id: str
    expires_in_seconds: int
    eta_minutes: int
    distance_km: float
    requires_high_total_approval: bool


class OrderResult(TypedDict):
    order_id: str
    status: str
    total: int
    eta_minutes: int
    restaurant_id: str


class TrackResult(OrderResult):
    updated_at: str


class DBTokenVerifier(TokenVerifier):
    async def verify_token(self, token: str) -> AccessToken | None:
        with SessionLocal() as db:
            user = user_from_token(db, token)
            if user is None:
                return None
            token_record = db.scalar(select(ApiToken).where(ApiToken.token_hash == hash_token(token)))
            expires_at = int(token_record.expires_at.timestamp()) if token_record else None
            return AccessToken(
                token=token,
                client_id=user.id,
                subject=user.id,
                scopes=["commerce"],
                expires_at=expires_at,
                resource=str(get_settings().mcp_resource_url),
            )


settings = get_settings()
mcp = FastMCP(
    "Twiggy Genie Commerce",
    host="0.0.0.0",
    streamable_http_path="/mcp",
    stateless_http=True,
    token_verifier=DBTokenVerifier(),
    auth=AuthSettings(
        issuer_url=AnyHttpUrl(settings.app_base_url),
        resource_server_url=None,
        required_scopes=["commerce"],
    ),
)

RestaurantId = Annotated[str, Field(pattern=r"^R\d{3}$")]
DishId = Annotated[str, Field(pattern=r"^D\d{4}$")]
OrderId = Annotated[str, Field(min_length=36, max_length=36)]
ConfirmationId = Annotated[str, Field(min_length=32, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]
Quantity = Annotated[int, Field(ge=1, le=50)]
Money = Annotated[int, Field(ge=1, le=100_000)]
Limit1To10 = Annotated[int, Field(ge=1, le=10)]
Limit1To20 = Annotated[int, Field(ge=1, le=20)]
Rating = Annotated[float, Field(ge=0, le=5)]
SpiceLevel = Annotated[int, Field(ge=1, le=5)]
CityName = Annotated[str, Field(min_length=2, max_length=80)]
CuisineName = Annotated[str, Field(min_length=1, max_length=80)]
AllergenName = Annotated[str, Field(min_length=1, max_length=80)]
AllergenList = list[AllergenName]


def _authenticated_user(db: Session) -> User:
    access_token = get_access_token()
    if access_token is None:
        raise ToolError("Authentication is required")
    user = db.get(User, access_token.client_id)
    if user is None:
        raise ToolError("Authenticated user is no longer available")
    return user


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ServiceError as exc:
        raise ToolError(f"{exc.code}: {exc.message}") from exc


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
def search_restaurants(
    city: CityName | None = None,
    cuisine: CuisineName | None = None,
    veg_type: Literal["veg", "egg", "nonveg"] | None = None,
    max_dish_price: Money | None = None,
    min_rating: Rating | None = None,
    max_spice_level: SpiceLevel | None = None,
    avoid_allergens: AllergenList | None = None,
    open_only: bool = True,
    limit: Limit1To10 = 5,
) -> list[RestaurantRow]:
    """Search for matching restaurants. Each result includes up to three eligible dishes. Returns at most ten restaurants."""
    with SessionLocal() as db:
        user = _authenticated_user(db)
        results = _call(search_restaurants_service, db, user,
                        city=city, cuisine=cuisine, veg_type=veg_type, max_dish_price=max_dish_price, min_rating=min_rating,
                        max_spice_level=max_spice_level, avoid_allergens=avoid_allergens, open_only=open_only)
        cart = db.scalar(select(Cart).where(Cart.user_id == user.id))
        price_cap = min(user.budget, cart.budget_limit) if cart and cart.budget_limit is not None else user.budget
        if max_dish_price is not None:
            price_cap = min(price_cap, max_dish_price)
        featured = []
        for restaurant in results[:limit]:
            dishes = _call(get_menu_service, db, user, restaurant["id"], avoid_allergens, veg_type)
            dishes = [dish for dish in dishes if dish["eligible"] and dish["price"] <= price_cap
                      and (max_spice_level is None or dish["spice_level"] <= max_spice_level)]
            dishes.sort(key=lambda dish: (-dish["rating"], dish["price"], dish["id"]))
            featured.append({**restaurant, "featured_dishes": dishes[:3]})
        return featured


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
def get_menu(
    restaurant_id: RestaurantId,
    avoid_allergens: AllergenList | None = None,
    veg_type: Literal["veg", "egg", "nonveg"] | None = None,
    max_price: Money | None = None,
    limit: Limit1To20 = 8,
) -> list[DishRow]:
    """Get up to twenty menu dishes, prioritizing eligible, well-rated items and honoring an optional price cap."""
    with SessionLocal() as db:
        user = _authenticated_user(db)
        dishes = _call(get_menu_service, db, user, restaurant_id, avoid_allergens, veg_type)
        if max_price is not None:
            dishes = [dish for dish in dishes if dish["price"] <= max_price]
        dishes.sort(key=lambda dish: (not dish["eligible"], -dish["rating"], dish["price"], dish["id"]))
        return dishes[:limit]


@mcp.tool(annotations=ToolAnnotations(destructiveHint=True, openWorldHint=True))
def add_to_cart(
    dish_id: DishId,
    quantity: Quantity = 1,
    avoid_allergens: AllergenList | None = None,
    budget_limit: Money | None = None,
    veg_type: Literal["veg", "egg", "nonveg"] | None = None,
) -> CartResult:
    """Add an eligible dish to the user's single-restaurant cart. Server-side diet, allergen, availability, city, and budget checks apply."""
    with SessionLocal() as db:
        user = _authenticated_user(db)
        return _call(add_to_cart_service, db, user, dish_id=dish_id, quantity=quantity,
                     avoid_allergens=avoid_allergens, budget_limit=budget_limit, required_veg_type=veg_type)


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
def view_cart() -> CartResult:
    """View only the authenticated user's current cart and total."""
    with SessionLocal() as db:
        user = _authenticated_user(db)
        return view_cart_service(db, user)


@mcp.tool(annotations=ToolAnnotations(openWorldHint=True))
def preview_order() -> PreviewResult:
    """Validate the current cart and create a user-bound confirmation id that expires after ten minutes."""
    with SessionLocal() as db:
        user = _authenticated_user(db)
        return _call(preview_order_service, db, user)


@mcp.tool(annotations=ToolAnnotations(destructiveHint=True, openWorldHint=True))
def place_order(
    confirmation_id: ConfirmationId,
    user_confirmation: Annotated[str, Field(min_length=2, max_length=80)],
    high_total_approval: Annotated[str, Field(min_length=2, max_length=80)] | None = None,
) -> OrderResult:
    """Place only the exact, unchanged preview for this user. Requires an explicit affirmative confirmation; totals over ₹2,000 require a second affirmative approval."""
    with SessionLocal() as db:
        user = _authenticated_user(db)
        return _call(place_order_service, db, user, confirmation_id=confirmation_id,
                     user_confirmation=user_confirmation, high_total_approval=high_total_approval)


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
def track_order(order_id: OrderId) -> TrackResult:
    """Track an order belonging to the authenticated user; the simulator advances valid lifecycle stages by elapsed time."""
    with SessionLocal() as db:
        user = _authenticated_user(db)
        return _call(track_order_service, db, user, order_id)


@mcp.tool(annotations=ToolAnnotations(destructiveHint=True, openWorldHint=True))
def cancel_order(order_id: OrderId) -> OrderResult:
    """Cancel an owned order only while it is PLACED or ACCEPTED."""
    with SessionLocal() as db:
        user = _authenticated_user(db)
        return _call(cancel_order_service, db, user, order_id)


@mcp.tool(annotations=ToolAnnotations(destructiveHint=True, openWorldHint=False))
def remove_from_cart(dish_id: DishId) -> CartResult:
    """Remove one dish from the authenticated user's cart; use this for requested swaps."""
    with SessionLocal() as db:
        user = _authenticated_user(db)
        return _call(remove_from_cart_service, db, user, dish_id)


@mcp.tool(annotations=ToolAnnotations(destructiveHint=True, openWorldHint=False))
def set_cart_quantity(dish_id: DishId, quantity: Quantity) -> CartResult:
    """Set one existing cart line to a positive quantity."""
    with SessionLocal() as db:
        user = _authenticated_user(db)
        return _call(set_quantity_service, db, user, dish_id, quantity)


@mcp.tool(annotations=ToolAnnotations(destructiveHint=True, openWorldHint=False))
def clear_cart() -> CartResult:
    """Empty the cart and clear constraints from one-off requests; saved profile diet and allergens still apply."""
    with SessionLocal() as db:
        user = _authenticated_user(db)
        return clear_cart_service(db, user)


mcp_app = mcp.streamable_http_app()

