from __future__ import annotations

import json
import sys
from pathlib import Path

from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database import SessionLocal
from app.models import Dish, Restaurant

DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "twiggy_genie_v1"


def load_seed(session_factory=SessionLocal, data_dir: Path = DATA_DIR) -> tuple[int, int]:
    restaurants = json.loads((data_dir / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((data_dir / "dishes.json").read_text(encoding="utf-8"))
    if len(restaurants) != 120 or len(dishes) != 3000:
        raise ValueError(f"Unexpected dataset size: {len(restaurants)} restaurants and {len(dishes)} dishes")
    if len({row["id"] for row in restaurants}) != len(restaurants) or len({row["id"] for row in dishes}) != len(dishes):
        raise ValueError("Dataset contains duplicate ids")

    with session_factory() as db:
        for row in restaurants:
            db.merge(Restaurant(
                id=row["id"], name=row["name"], city=row["city"], cuisine=row["cuisine"],
                description=row["description"], latitude=float(row["lat"]), longitude=float(row["lng"]),
                rating=float(row["rating"]), open_hours=row["open_hours"], is_open=bool(row["is_open"]),
                price_band=int(row["price_band"]),
            ))
        for row in dishes:
            db.merge(Dish(
                id=row["id"], restaurant_id=row["restaurant_id"], name=row["name"],
                veg_type=row["veg_type"], jain_friendly=bool(row["jain_friendly"]),
                spice_level=int(row["spice_level"]), allergens=list(row["allergens"]),
                price=int(row["price"]), prep_minutes=int(row["prep_minutes"]), rating=float(row["rating"]),
            ))
        db.commit()
        restaurant_count = len(db.scalars(select(Restaurant.id)).all())
        dish_count = len(db.scalars(select(Dish.id)).all())
    if restaurant_count != 120 or dish_count != 3000:
        raise RuntimeError(f"Seed verification failed: {restaurant_count} restaurants, {dish_count} dishes")
    print(f"Seeded and verified {restaurant_count} restaurants and {dish_count} dishes.")
    return restaurant_count, dish_count


if __name__ == "__main__":
    load_seed()

