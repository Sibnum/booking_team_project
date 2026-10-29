"""Бизнес-логика столов."""

import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from repositories.table import table_crud
from schemas.table import TableUpdate
from services.cafe import get_cafe
from shared.core.errors import NotFoundError, ValidationError
from shared.models.table import Table

from .access import ensure_cafe_access

logger = logging.getLogger(__name__)

TABLE_EDITABLE_FIELDS = frozenset(
    {'description', 'seat_number', 'is_active'},
)
SEAT_NUMBER_MIN = 1


async def get_table(
    session: AsyncSession,
    table_id: int,
    include_inactive: bool = False,
) -> Table:
    """Возвращает стол по ID.

    include_inactive=True — для персонала: «мягко удалённые» столы видны.
    """
    table = await table_crud.get(session=session, obj_id=table_id)
    if table is None:
        raise NotFoundError(f'Стол {table_id} не найден.')
    if not table.is_active and not include_inactive:
        raise NotFoundError(f'Стол {table_id} не найден.')
    return table


async def get_tables(
    session: AsyncSession,
    cafe_id: int | None = None,
    is_active: bool | None = None,
) -> list[Table]:
    """Возвращает список столов кафе.

    is_active=None — все столы; True — только активные; False — только неактивные.
    """
    if cafe_id is None:
        tables = await table_crud.get_multi(session=session)
    else:
        tables = await table_crud.get_by_cafe(session=session, cafe_id=cafe_id)

    if is_active is not None:
        tables = [table for table in tables if table.is_active == is_active]

    return sorted(tables, key=lambda table: table.id)


def _validate_seat_number(seat_number: int) -> None:
    """Проверяет количество мест.

    Схема оставляет значение без ограничения, поэтому проверяем здесь.
    """
    if seat_number < SEAT_NUMBER_MIN:
        raise ValidationError(
            'Количество мест должно быть положительным числом.',
        )


async def create_table(
    session: AsyncSession,
    actor_role: str,
    actor_cafe_id: int | None,
    cafe_id: int,
    description: str | None,
    seat_number: int,
) -> Table:
    """Создаёт новый стол.

    Длину описания проверяет схема TableCreate.
    """
    ensure_cafe_access(actor_role, actor_cafe_id, cafe_id)
    await get_cafe(session, cafe_id)
    _validate_seat_number(seat_number)

    data: dict[str, Any] = {
        'cafe_id': cafe_id,
        'seat_number': seat_number,
    }
    if description is not None:
        data['description'] = description

    table = await table_crud.create_from_dict(session=session, data=data)
    await session.commit()

    logger.info(
        'Создан стол id=%s в кафе id=%s: seat_number=%s',
        table.id,
        cafe_id,
        seat_number,
    )
    return table


async def update_table(
    session: AsyncSession,
    actor_role: str,
    actor_cafe_id: int | None,
    table_id: int,
    **fields: Any,
) -> Table:
    """Обновляет поля стола. Перенос в другое кафе запрещён."""
    table = await get_table(session, table_id)
    ensure_cafe_access(actor_role, actor_cafe_id, table.cafe_id)

    unknown = set(fields) - TABLE_EDITABLE_FIELDS
    if unknown:
        raise ValidationError(
            f'Поля нельзя изменить: {", ".join(sorted(unknown))}.',
        )

    changes = dict(fields)

    if 'seat_number' in changes:
        _validate_seat_number(changes['seat_number'])

    updated = await table_crud.update(
        session=session,
        db_obj=table,
        obj_in=TableUpdate(**changes),
    )
    await session.commit()

    logger.info(
        'Обновлён стол id=%s: изменены поля %s',
        table_id,
        ', '.join(sorted(set(fields))) or '-',
    )
    return updated


async def delete_table(
    session: AsyncSession,
    actor_role: str,
    actor_cafe_id: int | None,
    table_id: int,
) -> None:
    """Мягко удаляет стол."""
    table = await get_table(session, table_id)
    ensure_cafe_access(actor_role, actor_cafe_id, table.cafe_id)

    await table_crud.update(
        session=session,
        db_obj=table,
        obj_in=TableUpdate(is_active=False),
    )
