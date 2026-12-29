from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import APIError


def normalize_database_url(database_url: str) -> str:
    if database_url.startswith("postgres://"):
        return "postgresql+psycopg://" + database_url.removeprefix("postgres://")
    if database_url.startswith("postgresql://"):
        return "postgresql+psycopg://" + database_url.removeprefix("postgresql://")
    return database_url


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    database_url = get_settings().database_url
    if not database_url:
        raise APIError(503, "DATABASE_UNAVAILABLE", "Database connection is not configured.")
    return create_engine(
        normalize_database_url(database_url),
        pool_pre_ping=True,
        hide_parameters=True,
    )


def get_db() -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session
