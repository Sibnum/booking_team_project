"""Бизнес-логика бронирований."""

import logging
from datetime import date, datetime, time, timezone
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from repositories.booking import booking_crud
from repositories.cafe import cafe_crud
from repositories.slot import slot_crud
from repositories.table import table_crud
from schemas.booking import BookingUpdate
from shared.core.enums import BookingStatus
from shared.core.errors import (
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from shared.models.booking import Booking
from shared.models.slot import Slot
from shared.models.table import Table
from validators import validate_booking_date, validate_booking_note

from .access import (
    ROLE_ADMIN,
    ensure_cafe_access,
    ensure_owner_or_staff,
    is_staff,
)
from .user import get_user

logger = logging.getLogger(__name__)

BOOKING_EDITABLE_FIELDS = frozenset(
    {
        'guest_number',
        'note',
        'status',
        'booking_date',
        'tables_slots',
    },
)
GUEST_NUMBER_MIN = 1
REMIND_MINUTES_MIN = 1
BUYABLE_STATUSES = (
    BookingStatus.BOOKING.value,
    BookingStatus.COMPLETED.value,
)
SLOT_BUSY_MESSAGE = 'Стол занят в выбранный интервал времени на эту дату.'
USER_OVERLAP_MESSAGE = 'У вас уже есть бронирование на пересекающееся время в эту дату.'


async def get_booking(session: AsyncSession, booking_id: int) -> Booking:
    """Возвращает активное бронирование по ID."""
    booking = await booking_crud.get(session=session, obj_id=booking_id)
    if booking is None or not booking.is_active:
        raise NotFoundError(f'Бронирование {booking_id} не найдено.')
    return booking


async def get_booking_first_start_time(
    session: AsyncSession,
    booking_id: int,
) -> time | None:
    """Время начала самого раннего слота активной брони."""
    links = await booking_crud.get_active_links_with_times(
        session=session,
        booking_id=booking_id,
    )
    times = [start for _, start, end in links if start is not None and end is not None]
    return min(times) if times else None


async def get_bookings(
    session: AsyncSession,
    actor_id: int,
    actor_role: str,
    actor_cafe_id: int | None,
    cafe_id: int | None = None,
    user_id: int | None = None,
    show_active: bool | None = None,
) -> list[Booking]:
    """Возвращает бронирования согласно роли и фильтрам.

    - пользователь: только свои брони, только активные, параметры
      игнорируются, кроме `cafe_id`;
    - администратор: все брони, `show_active`, `cafe_id`, `user_id` — фильтры;
    - менеджер: брони своего кафе, по умолчанию активные.
    """
    if not is_staff(actor_role):
        return await booking_crud.get_filtered(
            session,
            user_id=actor_id,
            cafe_id=cafe_id,
            is_active=True,
        )

    if actor_role == ROLE_ADMIN:
        return await booking_crud.get_filtered(
            session,
            cafe_id=cafe_id,
            user_id=user_id,
            is_active=show_active,
        )

    # Менеджер — только своё кафе.
    if actor_cafe_id is None:
        return []
    if cafe_id is not None and cafe_id != actor_cafe_id:
        raise PermissionDeniedError('Нет прав на бронирования этого кафе.')

    is_active = True if show_active is None else show_active
    return await booking_crud.get_filtered(
        session,
        cafe_id=actor_cafe_id,
        user_id=user_id,
        is_active=is_active,
    )


async def is_table_busy(
    session: AsyncSession,
    table_id: int,
    booking_date: date,
    start_time: time,
    end_time: time,
    exclude_booking_id: int | None = None,
) -> bool:
    """Проверяет, занят ли стол в указанном интервале на дату брони."""
    return await booking_crud.is_table_busy(
        session=session,
        table_id=table_id,
        booking_date=booking_date,
        start_time=start_time,
        end_time=end_time,
        statuses=BUYABLE_STATUSES,
        exclude_booking_id=exclude_booking_id,
    )


async def ensure_no_user_overlap(
    session: AsyncSession,
    user_id: int,
    booking_date: date,
    intervals: list[tuple[time, time]],
    exclude_booking_id: int | None = None,
) -> None:
    """Запрещает пользователю иметь пересекающиеся брони на одну дату."""
    if not intervals:
        return
    existing = await booking_crud.get_user_time_slots_on_date(
        session=session,
        user_id=user_id,
        booking_date=booking_date,
        statuses=BUYABLE_STATUSES,
        exclude_booking_id=exclude_booking_id,
    )
    for _booking_id, start, end in existing:
        for new_start, new_end in intervals:
            if start < new_end and end > new_start:
                raise ValidationError(USER_OVERLAP_MESSAGE)


async def _ensure_cafe_active(
    session: AsyncSession,
    cafe_id: int,
) -> None:
    """Проверяет, что кафе существует и активно."""
    cafe = await cafe_crud.get(session=session, obj_id=cafe_id)
    if cafe is None or not cafe.is_active:
        raise NotFoundError(f'Кафе {cafe_id} не найдено.')


async def _ensure_table_and_slot_in_cafe(
    session: AsyncSession,
    table_id: int,
    slot_id: int,
    cafe_id: int,
) -> tuple[Table, Slot]:
    """Проверяет, что стол и слот принадлежат кафе. Возвращает (стол, слот)."""
    table = await table_crud.get(session=session, obj_id=table_id)
    if table is None or not table.is_active:
        raise NotFoundError(f'Стол {table_id} не найден.')
    if table.cafe_id != cafe_id:
        raise ValidationError('Стол не принадлежит указанному кафе.')

    slot = await slot_crud.get(session=session, obj_id=slot_id)
    if slot is None or not slot.is_active:
        raise NotFoundError(f'Слот {slot_id} не найден.')
    if slot.cafe_id != cafe_id:
        raise ValidationError('Слот не принадлежит указанному кафе.')

    return table, slot


async def _ensure_pairs_free(
    session: AsyncSession,
    pairs: list[tuple[int, int]],
    cafe_id: int,
    booking_date: date,
    exclude_booking_id: int | None = None,
    guest_number: int | None = None,
) -> list[tuple[time, time]]:
    """Проверяет, что столы и слоты принадлежат кафе и свободны.

    Возвращает временные интервалы выбранных слотов.
    """
    await _ensure_cafe_active(session, cafe_id)

    total_seats = 0
    intervals: list[tuple[time, time]] = []
    for table_id, slot_id in pairs:
        table, slot = await _ensure_table_and_slot_in_cafe(
            session,
            table_id,
            slot_id,
            cafe_id,
        )
        total_seats += table.seat_number
        if await is_table_busy(
            session,
            table_id,
            booking_date,
            slot.start_time,
            slot.end_time,
            exclude_booking_id=exclude_booking_id,
        ):
            raise ValidationError(SLOT_BUSY_MESSAGE)
        intervals.append((slot.start_time, slot.end_time))

    if guest_number is not None and guest_number > total_seats:
        raise ValidationError(
            f'Количество гостей ({guest_number}) больше количества мест ({total_seats}).',
        )

    return intervals


async def _ensure_date_is_free(
    session: AsyncSession,
    booking_id: int,
    new_date: date,
) -> None:
    """Проверяет, что на новую дату все столы брони свободны."""
    links = await booking_crud.get_active_links_with_times(
        session=session,
        booking_id=booking_id,
    )
    if not links:
        raise ValidationError(
            'У бронирования не найдена связка стола и слота.',
        )
    for link, start, end in links:
        if await is_table_busy(
            session,
            link.table_id,
            new_date,
            start,
            end,
            exclude_booking_id=booking_id,
        ):
            raise ValidationError(SLOT_BUSY_MESSAGE)


def _normalize_pairs(tables_slots: Any) -> list[tuple[int, int]]:
    """Приводит пары стол/слот из схемы к списку кортежей."""
    pairs: list[tuple[int, int]] = []
    seen: set[tuple[int, int]] = set()
    for item in tables_slots or []:
        if isinstance(item, dict):
            table_id = item.get('table_id')
            slot_id = item.get('slot_id')
        else:
            table_id = getattr(item, 'table_id', None)
            slot_id = getattr(item, 'slot_id', None)
        if table_id is None or slot_id is None:
            raise ValidationError(
                'Для бронирования нужны table_id и slot_id.',
            )
        pair = (int(table_id), int(slot_id))
        if pair in seen:
            raise ValidationError('Стол и слот продублированы.')
        seen.add(pair)
        pairs.append(pair)
    return pairs


def _as_status(value: Any) -> BookingStatus:
    """Приводит значение к BookingStatus."""
    if isinstance(value, BookingStatus):
        return value
    return BookingStatus(value)


def _validate_status_change(
    booking: Booking,
    changes: dict[str, Any],
    actor_id: int,
    actor_role: str,
) -> None:
    """Проверяет смену статуса бронирования."""
    new_status = _as_status(changes['status'])

    if new_status is BookingStatus.CANCELED:
        if is_staff(actor_role) or actor_id == booking.user_id:
            return
        raise PermissionDeniedError(
            'Отменить бронирование может только его владелец или персонал.',
        )

    if not is_staff(actor_role):
        raise PermissionDeniedError(
            'Менять статус бронирования может только персонал.',
        )
    if new_status is BookingStatus.COMPLETED and booking.booking_date > date.today():
        raise ValidationError('Нельзя завершить бронь на будущую дату.')


def _validate_guest_number(guest_number: int) -> None:
    """Проверяет количество гостей."""
    if guest_number < GUEST_NUMBER_MIN:
        raise ValidationError(
            'Количество гостей должно быть положительным числом.',
        )


def _validate_remind_before_minutes(value: int | None) -> None:
    """Проверяет настройку напоминания."""
    if value is not None and value < REMIND_MINUTES_MIN:
        raise ValidationError(
            'Напоминание должно быть задано в положительном количестве минут.',
        )


def _validate_changes(
    booking: Booking,
    changes: dict[str, Any],
    actor_id: int,
    actor_role: str,
) -> None:
    """Проверяет изменяемые поля бронирования."""
    if 'status' in changes:
        changes['status'] = _as_status(changes['status'])
        _validate_status_change(booking, changes, actor_id, actor_role)
    if 'booking_date' in changes:
        validate_booking_date(changes['booking_date'])
    if 'guest_number' in changes:
        _validate_guest_number(changes['guest_number'])
    if 'note' in changes:
        validate_booking_note(changes['note'])


async def create_booking(
    session: AsyncSession,
    actor_id: int,
    actor_role: str,
    actor_cafe_id: int | None,
    user_id: int,
    cafe_id: int,
    guest_number: int,
    note: str | None,
    booking_date: date,
    tables_slots: Any,
    remind_before_minutes: int | None = None,
) -> Booking:
    """Создаёт бронирование и связывает столы со слотами."""
    if is_staff(actor_role):
        ensure_cafe_access(actor_role, actor_cafe_id, cafe_id)
    elif user_id != actor_id:
        raise ValidationError('Клиент может бронировать только для себя.')

    await get_user(session, user_id)

    validate_booking_date(booking_date)
    _validate_guest_number(guest_number)
    validate_booking_note(note)
    _validate_remind_before_minutes(remind_before_minutes)

    pairs = _normalize_pairs(tables_slots)
    if not pairs:
        raise ValidationError('Нужно указать хотя бы один стол и слот.')

    now = datetime.now(tz=timezone.utc)
    if booking_date == now.date():
        for _, slot_id in pairs:
            slot = await slot_crud.get(session=session, obj_id=slot_id)
            if slot is not None and slot.start_time is not None and slot.start_time <= now.time():
                raise ValidationError(
                    'Нельзя бронировать на прошедшее время.',
                )

    intervals = await _ensure_pairs_free(
        session,
        pairs,
        cafe_id,
        booking_date,
        guest_number=guest_number,
    )
    await ensure_no_user_overlap(
        session,
        user_id,
        booking_date,
        intervals,
    )

    booking = await booking_crud.create_from_dict(
        session=session,
        data={
            'user_id': user_id,
            'cafe_id': cafe_id,
            'guest_number': guest_number,
            'note': note or '',
            'status': BookingStatus.BOOKING.value,
            'booking_date': booking_date,
            'remind_before_minutes': remind_before_minutes,
        },
    )

    await booking_crud.create_links(
        session=session,
        booking_id=booking.id,
        pairs=pairs,
    )
    links = await booking_crud.get_active_links(
        session=session,
        booking_id=booking.id,
    )
    booking.tables_slots = links
    await session.commit()

    logger.info(
        'Создана бронь id=%s: user_id=%s, cafe_id=%s, date=%s, слотов=%s',
        booking.id,
        user_id,
        cafe_id,
        booking_date,
        len(pairs),
    )
    return booking


async def update_booking(
    session: AsyncSession,
    actor_id: int,
    actor_role: str,
    actor_cafe_id: int | None,
    booking_id: int,
    **fields: Any,
) -> Booking:
    """Обновляет поля бронирования, при необходимости — столы и слоты."""
    booking = await get_booking(session, booking_id)
    ensure_owner_or_staff(
        booking.user_id,
        actor_id,
        actor_role,
        actor_cafe_id,
        booking.cafe_id,
    )

    unknown = set(fields) - BOOKING_EDITABLE_FIELDS
    if unknown:
        raise ValidationError(
            f'Поля нельзя изменить: {", ".join(sorted(unknown))}.',
        )

    changes = dict(fields)

    pairs: list[tuple[int, int]] | None = None
    if 'tables_slots' in changes:
        pairs = _normalize_pairs(changes.pop('tables_slots'))
        if not pairs:
            raise ValidationError(
                'Нужно указать хотя бы один стол и слот.',
            )

    _validate_changes(booking, changes, actor_id, actor_role)

    new_date = changes.get('booking_date', booking.booking_date)

    intervals: list[tuple[time, time]] | None = None
    if pairs is not None:
        new_guest_number = changes.get('guest_number', booking.guest_number)
        intervals = await _ensure_pairs_free(
            session,
            pairs,
            booking.cafe_id,
            new_date,
            exclude_booking_id=booking_id,
            guest_number=new_guest_number,
        )
    elif new_date != booking.booking_date:
        await _ensure_date_is_free(session, booking_id, new_date)
        links = await booking_crud.get_active_links_with_times(
            session=session,
            booking_id=booking_id,
        )
        intervals = [(start, end) for _, start, end in links]

    if intervals is not None:
        await ensure_no_user_overlap(
            session,
            booking.user_id,
            new_date,
            intervals,
            exclude_booking_id=booking_id,
        )

    if changes:
        booking = await booking_crud.update(
            session=session,
            db_obj=booking,
            obj_in=BookingUpdate(**changes),
        )

    if pairs is not None:
        await booking_crud.replace_links(
            session=session,
            booking_id=booking_id,
            pairs=pairs,
        )
        await session.refresh(booking, attribute_names=['tables_slots'])

    await session.commit()

    logger.info(
        'Обновлена бронь id=%s: изменены поля %s',
        booking.id,
        ', '.join(sorted(set(fields))) or '-',
    )
    return booking


async def delete_booking(
    session: AsyncSession,
    actor_id: int,
    actor_role: str,
    actor_cafe_id: int | None,
    booking_id: int,
) -> None:
    """Мягко удаляет (отменяет) бронирование и его связки."""
    booking = await get_booking(session, booking_id)
    ensure_owner_or_staff(
        booking.user_id,
        actor_id,
        actor_role,
        actor_cafe_id,
        booking.cafe_id,
    )

    status = booking.status
    if _as_status(status) is not BookingStatus.COMPLETED:
        status = BookingStatus.CANCELED

    await booking_crud.update(
        session=session,
        db_obj=booking,
        obj_in=BookingUpdate(is_active=False, status=status),
    )
    await booking_crud.deactivate_links(
        session=session,
        booking_id=booking_id,
    )
    await session.commit()

    logger.info(
        'Отменена бронь id=%s (status=%s)',
        booking_id,
        status,
    )


async def save_reminder_task(
    session: AsyncSession,
    booking_id: int,
    task_id: str | None,
) -> None:
    """Сохраняет ID задачи Celery напоминания в бронировании."""
    booking = await get_booking(session, booking_id)
    booking.reminder_task_id = task_id
    await session.commit()


async def user_has_booking_in_cafe(
    session: AsyncSession,
    user_id: int,
    cafe_id: int,
) -> bool:
    """Проверяет, есть ли у пользователя бронирования в заданном кафе."""
    return await booking_crud.exists_for_user_in_cafe(
        session=session,
        user_id=user_id,
        cafe_id=cafe_id,
    )
