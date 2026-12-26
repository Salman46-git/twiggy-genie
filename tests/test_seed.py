from pathlib import Path

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import Dish, Restaurant
from scripts.seed import DATA_DIR, load_seed


def test_seed_is_idempotent_and_preserves_ids(tmp_path: Path):
    engine = create_engine(f"sqlite:///{tmp_path / 'seed-test.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    assert load_seed(factory, DATA_DIR) == (120, 3000)
    assert load_seed(factory, DATA_DIR) == (120, 3000)
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Restaurant)) == 120
        assert db.scalar(select(func.count()).select_from(Dish)) == 3000
        assert db.get(Restaurant, "R001") is not None
        assert db.get(Restaurant, "R120") is not None
        assert db.get(Dish, "D0001") is not None
        assert db.get(Dish, "D3000") is not None
    engine.dispose()

