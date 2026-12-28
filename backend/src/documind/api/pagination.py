"""Cursor pagination. IDs are ordered by time, so the last ID is the cursor."""

from collections.abc import Callable
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, Query
from pydantic import BaseModel
from sqlalchemy import Select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute


class PageRequest:
    def __init__(
        self, limit: Annotated[int, Query(ge=1, le=100)] = 50, cursor: UUID | None = None
    ) -> None:
        self.limit = limit
        self.cursor = cursor


Paging = Annotated[PageRequest, Depends()]


class Page[Item](BaseModel):
    items: list[Item]
    next_cursor: UUID | None


async def fetch_page[Item: BaseModel](
    db: AsyncSession,
    statement: Select[*tuple[Any, ...]],
    key: InstrumentedAttribute[UUID],
    paging: PageRequest,
    item: type[Item] | Callable[..., Item],
    *,
    newest_first: bool = False,
) -> Page[Item]:
    """``item`` is a model to read from each row, or a function of the row's columns."""
    if paging.cursor is not None:
        after = key < paging.cursor if newest_first else key > paging.cursor
        statement = statement.where(after)
    # One extra row tells whether there is another page.
    result = await db.execute(
        statement.order_by(key.desc() if newest_first else key).limit(paging.limit + 1)
    )
    rows = result.all()
    # A query for one model returns it wrapped in a row; a query for columns is the row.
    is_model = len(result.keys()) == 1
    shape = item if not isinstance(item, type) else None
    model: Any = item
    items: list[Any] = [
        shape(*row)
        if shape
        else model.model_validate(row[0] if is_model else row, from_attributes=True)
        for row in rows[: paging.limit]
    ]
    more = len(rows) > paging.limit
    return Page(items=items, next_cursor=items[-1].id if more else None)
