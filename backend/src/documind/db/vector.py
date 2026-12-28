"""The pgvector ``halfvec`` type, which stores each number in two bytes."""

from collections.abc import Callable
from typing import Any

from sqlalchemy import Dialect
from sqlalchemy.dialects.postgresql.base import ischema_names
from sqlalchemy.types import UserDefinedType


class HalfVector(UserDefinedType[list[float]]):
    cache_ok = True

    def __init__(self, dimensions: int | str) -> None:
        self.dimensions = int(dimensions)

    def get_col_spec(self, **_: Any) -> str:
        return f"HALFVEC({self.dimensions})"

    def bind_processor(self, dialect: Dialect) -> Callable[[list[float] | None], str | None]:
        # pgvector's text format. The driver does not know the binary one.
        return lambda value: None if value is None else f"[{','.join(map(repr, value))}]"


# Lets SQLAlchemy recognize the type when it inspects a database.
ischema_names["halfvec"] = HalfVector
