from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic import field_validator

from app.allergens import normalize_allergen

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProfileInput(StrictModel):
    diet: Diet
    allergens: list[str] = Field(default_factory=list, max_length=30)
    city: str = Field(min_length=2, max_length=80)
    budget: int = Field(default=500, ge=1, le=100_000)
    address: str | None = Field(default=None, max_length=500)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("allergens")
    @classmethod
    def validate_allergens(cls, values):
        return sorted({canonical for value in values for canonical in _canonical_allergens(value)})

    @model_validator(mode="after")
    def validate_location_pair(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be supplied together")
        return self


class RegisterInput(ProfileInput):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=10, max_length=200)


class LoginInput(StrictModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=200)


class ProfileUpdate(StrictModel):
    diet: Diet | None = None
    allergens: list[str] | None = Field(default=None, max_length=30)
    city: str | None = Field(default=None, min_length=2, max_length=80)
    budget: int | None = Field(default=None, ge=1, le=100_000)
    address: str | None = Field(default=None, max_length=500)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("allergens")
    @classmethod
    def validate_allergens(cls, values):
        return None if values is None else sorted({canonical for value in values for canonical in _canonical_allergens(value)})

    @model_validator(mode="after")
    def validate_location_pair(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be supplied together")
        return self


def _canonical_allergens(value: str) -> set[str]:
    canonical = normalize_allergen(value)
    return {"peanut", "tree_nut"} if canonical == "nuts" else {canonical}


class RestaurantSearchInput(StrictModel):
    city: str | None = Field(default=None, max_length=80)
    cuisine: str | None = Field(default=None, max_length=80)
    veg_type: Literal["veg", "egg", "nonveg"] | None = None
    max_dish_price: int | None = Field(default=None, ge=1, le=100_000)
    min_rating: float | None = Field(default=None, ge=0, le=5)
    max_spice_level: int | None = Field(default=None, ge=1, le=5)
    avoid_allergens: list[str] = Field(default_factory=list, max_length=30)
    open_only: bool = True


class AddToCartInput(StrictModel):
    dish_id: str = Field(pattern=r"^D\d{4}$")
    quantity: int = Field(default=1, ge=1, le=50)
    avoid_allergens: list[str] = Field(default_factory=list, max_length=30)
    budget_limit: int | None = Field(default=None, ge=1, le=100_000)
    veg_type: Literal["veg", "egg", "nonveg"] | None = None


class PreviewInput(StrictModel):
    pass


class PlaceOrderInput(StrictModel):
    confirmation_id: str = Field(min_length=32, max_length=64)
    user_confirmation: str = Field(min_length=2, max_length=80)
    high_total_approval: str | None = Field(default=None, max_length=80)


class OrderIdInput(StrictModel):
    order_id: str = Field(min_length=36, max_length=36)


class ChatInput(StrictModel):
    message: str = Field(min_length=1, max_length=4000)
    conversation_id: str | None = Field(default=None, min_length=36, max_length=36)


class ProfileOutput(BaseModel):
    id: str
    email: str
    city: str
    diet: Diet
    allergens: list[str]
    budget: int
    address: str | None
    latitude: float | None
    longitude: float | None


class RestaurantOutput(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    description: str
    rating: float
    is_open: bool
    price_band: int
    eligible_dish_count: int


class DishOutput(BaseModel):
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


class CartLineOutput(BaseModel):
    dish_id: str
    restaurant_id: str
    restaurant_name: str
    name: str
    quantity: int
    unit_price: int
    line_total: int


class CartOutput(BaseModel):
    items: list[CartLineOutput]
    total: int
    budget_limit: int
    version: int
    requested_allergens: list[str]


class PreviewOutput(CartOutput):
    confirmation_id: str
    expires_in_seconds: int
    eta_minutes: int
    distance_km: float
    requires_high_total_approval: bool


class OrderOutput(BaseModel):
    order_id: str
    status: str
    total: int
    eta_minutes: int
    restaurant_id: str


class TrackOutput(OrderOutput):
    updated_at: str

