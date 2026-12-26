from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.models import ApiToken, Cart, User, utcnow
from app.schemas import (
    AddToCartInput,
    ChatInput,
    LoginInput,
    OrderIdInput,
    PlaceOrderInput,
    ProfileInput,
    ProfileOutput,
    ProfileUpdate,
    RegisterInput,
)
from app.security import authenticate_request, create_token, hash_token, password_hash
from app.services import (
    ServiceError,
    add_to_cart,
    cancel_order,
    clear_cart,
    get_menu,
    place_order,
    preview_order,
    remove_from_cart,
    search_restaurants,
    set_quantity,
    track_order,
    view_cart,
)

router = APIRouter(prefix="/api")


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    return authenticate_request(request, db)


def profile_dict(user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "city": user.city,
        "diet": user.diet,
        "allergens": user.allergens or [],
        "budget": user.budget,
        "address": user.address,
        "latitude": user.latitude,
        "longitude": user.longitude,
    }


def set_auth_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        "twiggy_token", token, httponly=True, secure=get_settings().cookie_secure,
        samesite="strict", max_age=get_settings().token_ttl_hours * 3600,
    )


def account_response(db: Session, user: User, response: Response) -> dict:
    token = create_token(db, user)
    db.commit()
    set_auth_cookie(response, token)
    return {"token": token, "user": profile_dict(user)}


def run_service(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc


@router.post("/auth/signup")
def signup(payload: RegisterInput, response: Response, db: Session = Depends(get_db)):
    email = payload.email.strip().lower()
    if "@" not in email or email.startswith("@") or email.endswith("@"):
        raise HTTPException(status_code=422, detail="Enter a valid email address")
    if db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(status_code=409, detail="An account already exists for that email")
    user = User(
        email=email,
        password_hash=password_hash.hash(payload.password),
        city=payload.city.strip(),
        diet=payload.diet,
        allergens=payload.allergens,
        budget=payload.budget,
        address=payload.address,
        latitude=payload.latitude,
        longitude=payload.longitude,
    )
    db.add(user)
    db.flush()
    return account_response(db, user, response)


@router.post("/auth/login")
def login(payload: LoginInput, response: Response, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == payload.email.strip().lower()))
    if user is None or user.password_hash is None or not password_hash.verify(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Email or password is incorrect")
    return account_response(db, user, response)


@router.post("/auth/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    header = request.headers.get("authorization", "")
    _, _, raw_token = header.partition(" ")
    raw_token = raw_token if header.lower().startswith("bearer ") else request.cookies.get("twiggy_token", "")
    if raw_token:
        token = db.scalar(select(ApiToken).where(ApiToken.token_hash == hash_token(raw_token)))
        if token is not None and token.revoked_at is None:
            token.revoked_at = utcnow()
            db.commit()
    response.delete_cookie("twiggy_token", httponly=True, secure=get_settings().cookie_secure, samesite="strict")
    return {"ok": True}


@router.post("/eval/token")
def eval_token(payload: ProfileInput, response: Response, db: Session = Depends(get_db)):
    if get_settings().app_env.casefold() not in {"development", "local", "test"}:
        raise HTTPException(status_code=404, detail="Not found")
    user = User(
        email=f"eval-{uuid.uuid4()}@twiggy.test",
        city=payload.city.strip(),
        diet=payload.diet,
        allergens=payload.allergens,
        budget=payload.budget,
        address=payload.address,
        latitude=payload.latitude,
        longitude=payload.longitude,
    )
    db.add(user)
    db.flush()
    token = create_token(db, user)
    db.commit()
    set_auth_cookie(response, token)
    return {"token": token}


@router.get("/profile", response_model=ProfileOutput)
def get_profile(user: User = Depends(current_user)):
    return profile_dict(user)


@router.patch("/profile", response_model=ProfileOutput)
def update_profile(payload: ProfileUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    values = payload.model_dump(exclude_unset=True)
    if any(values[key] is None for key in ("diet", "allergens", "city", "budget") if key in values):
        raise HTTPException(status_code=422, detail="Diet, allergens, city and budget cannot be empty")
    diet_changed = "diet" in values and values["diet"] != user.diet
    location_changed = ("address" in values and values["address"] != user.address) or ("city" in values and values["city"] != user.city)
    if location_changed and not {"latitude", "longitude"} <= values.keys():
        raise HTTPException(status_code=422, detail="Changing the city or delivery address requires new latitude and longitude")
    for key, value in values.items():
        setattr(user, key, value)
    if diet_changed:
        cart = db.scalar(select(Cart).where(Cart.user_id == user.id))
        if cart is not None:
            cart.requested_diet = None
            cart.version += 1
    db.commit()
    db.refresh(user)
    return profile_dict(user)


@router.get("/restaurants")
def restaurant_search(
    city: str | None = None,
    cuisine: str | None = None,
    veg_type: Literal["veg", "egg", "nonveg"] | None = None,
    max_dish_price: int | None = None,
    min_rating: float | None = None,
    max_spice_level: int | None = None,
    avoid_allergens: list[str] | None = None,
    open_only: bool = True,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return search_restaurants(db, user, city=city, cuisine=cuisine, veg_type=veg_type, max_dish_price=max_dish_price,
                              min_rating=min_rating, max_spice_level=max_spice_level,
                              avoid_allergens=avoid_allergens, open_only=open_only)


@router.get("/restaurants/{restaurant_id}/menu")
def menu(
    restaurant_id: str,
    avoid_allergens: list[str] | None = None,
    veg_type: Literal["veg", "egg", "nonveg"] | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    return run_service(get_menu, db, user, restaurant_id, avoid_allergens, veg_type)


@router.get("/cart")
def cart_view(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return view_cart(db, user)


@router.post("/cart/items")
def cart_add(payload: AddToCartInput, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return run_service(add_to_cart, db, user, dish_id=payload.dish_id, quantity=payload.quantity,
                       avoid_allergens=payload.avoid_allergens, budget_limit=payload.budget_limit,
                       required_veg_type=payload.veg_type)


@router.put("/cart/items/{dish_id}")
def cart_set_quantity(dish_id: str, quantity: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return run_service(set_quantity, db, user, dish_id, quantity)


@router.delete("/cart/items/{dish_id}")
def cart_remove(dish_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return run_service(remove_from_cart, db, user, dish_id)


@router.delete("/cart")
def cart_clear(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return clear_cart(db, user)


@router.post("/orders/preview")
def order_preview(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return run_service(preview_order, db, user)


@router.post("/orders/place")
def order_place(payload: PlaceOrderInput, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return run_service(place_order, db, user, confirmation_id=payload.confirmation_id,
                       user_confirmation=payload.user_confirmation, high_total_approval=payload.high_total_approval)


@router.get("/orders/{order_id}")
def order_track(order_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return run_service(track_order, db, user, order_id)


@router.post("/orders/{order_id}/cancel")
def order_cancel(order_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return run_service(cancel_order, db, user, order_id)


@router.post("/chat")
async def genie_chat(payload: ChatInput, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from app.agent import handle_chat

    header = request.headers.get("authorization", "")
    _, _, token = header.partition(" ")
    if not header.lower().startswith("bearer "):
        token = request.cookies.get("twiggy_token", "")
    return await handle_chat(db, user, payload, token)

