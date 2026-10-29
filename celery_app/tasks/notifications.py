"""Задачи для уведомлений."""

import asyncio
import logging
import smtplib
from collections.abc import Coroutine
from datetime import time
from email.message import EmailMessage
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from celery_app.celery import celery_app
from shared.core.db import get_session
from shared.core.enums import BookingStatus
from shared.core.settings import settings
from shared.models.booking import Booking
from shared.models.booking_tables_slot import BookingTablesSlot
from shared.models.cafe_manager import CafeManager
from shared.models.user import User

logger = logging.getLogger(__name__)

BOOKING_LOAD_OPTIONS = (selectinload(Booking.tables_slots).joinedload(BookingTablesSlot.slot),)


@celery_app.task(name='tasks.send_sms')
def send_sms(phone: str, text: str) -> str:
    """Отправка SMS."""
    logger.info('SMS to %s: %s', phone, text)
    return f'SMS sent to {phone}'


@celery_app.task(name='tasks.send_email')
def send_email(email: str, subject: str, text: str) -> str:
    """Отправка email."""
    msg = EmailMessage()
    msg['From'] = settings.smtp_from
    msg['To'] = email
    msg['Subject'] = subject
    msg.set_content(text)

    if settings.smtp_use_ssl:
        server = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port)
    else:
        server = smtplib.SMTP(settings.smtp_host, settings.smtp_port)
        server.starttls()

    server.login(settings.smtp_user, settings.smtp_password)
    server.sendmail(settings.smtp_from, [email], msg.as_string())
    server.quit()
    logger.info('Email sent to %s', email)
    return f'Email sent to {email}'


@celery_app.task(name='tasks.send_telegram')
def send_telegram(tg_id: str, text: str) -> str:
    """Отправка в Telegram (заглушка)."""
    logger.info('Telegram to %s: %s', tg_id, text)
    return f'Telegram sent to {tg_id}'


def _run[T](coro: Coroutine[Any, Any, T]) -> T:
    """Запускает async-корутину в sync-контексте Celery."""
    return asyncio.run(coro)


async def _get_booking(
    session: AsyncSession,
    booking_id: int,
) -> Booking | None:
    """Загружает бронирование со слотами."""
    result = await session.execute(
        select(Booking).options(*BOOKING_LOAD_OPTIONS).where(Booking.id == booking_id),
    )
    return result.scalar_one_or_none()


async def _get_managers(
    session: AsyncSession,
    cafe_id: int,
) -> list[User]:
    """Возвращает активных менеджеров кафе."""
    result = await session.execute(
        select(User)
        .join(CafeManager, CafeManager.user_id == User.id)
        .where(
            CafeManager.cafe_id == cafe_id,
            CafeManager.is_active.is_(True),
            User.is_active.is_(True),
        ),
    )
    return list(result.scalars().all())


def _enqueue_email(email: str, subject: str, text: str) -> None:
    """Отправляет email через отложенную задачу Celery."""
    send_email.delay(  # type: ignore[attr-defined]
        email=email,
        subject=subject,
        text=text,
    )


def _notify_user_and_managers(
    user: User | None,
    managers: list[User],
    user_subject: str,
    user_text: str,
    manager_subject: str,
    manager_text: str,
) -> None:
    """Отправляет email клиенту и менеджерам кафе."""
    if user and user.email:
        _enqueue_email(user.email, user_subject, user_text)
    for manager in managers:
        if manager.email:
            _enqueue_email(manager.email, manager_subject, manager_text)


def _first_slot_time(booking: Booking) -> time | None:
    """Время начала самого раннего слота брони."""
    times = [
        link.slot.start_time
        for link in booking.tables_slots
        if link.slot is not None and link.slot.start_time is not None
    ]
    return min(times) if times else None


@celery_app.task(name='tasks.notify_booking_created')
def notify_booking_created(booking_id: int) -> str:
    """Уведомление о создании брони."""

    async def _notify() -> int:
        async with get_session() as session:
            booking = await _get_booking(session, booking_id)
            if booking is None:
                logger.warning('Booking %s not found', booking_id)
                return booking_id
            logger.info(
                'Booking %s created: user_id=%s, cafe_id=%s, date=%s',
                booking.id,
                booking.user_id,
                booking.cafe_id,
                booking.booking_date,
            )
            user = await session.get(User, booking.user_id)
            managers = await _get_managers(session, booking.cafe_id)
            _notify_user_and_managers(
                user=user,
                managers=managers,
                user_subject='Бронь создана',
                user_text=(
                    f'Здравствуйте! Ваша бронь в кафе {booking.cafe_id} на {booking.booking_date} создана.'
                ),
                manager_subject='Новая бронь в кафе',
                manager_text=(
                    f'Новая бронь #{booking.id} в кафе {booking.cafe_id} на {booking.booking_date}.'
                ),
            )
            return booking.id

    booking_id = _run(_notify())
    return f'Booking {booking_id} created notification sent'


@celery_app.task(name='tasks.notify_booking_updated')
def notify_booking_updated(booking_id: int) -> str:
    """Уведомление об изменении брони."""

    async def _notify() -> int:
        async with get_session() as session:
            booking = await _get_booking(session, booking_id)
            if booking is None:
                logger.warning('Booking %s not found', booking_id)
                return booking_id
            logger.info(
                'Booking %s updated: status=%s',
                booking.id,
                booking.status,
            )
            user = await session.get(User, booking.user_id)
            managers = await _get_managers(session, booking.cafe_id)
            _notify_user_and_managers(
                user=user,
                managers=managers,
                user_subject='Бронь обновлена',
                user_text=(f'Ваша бронь #{booking.id} обновлена. Статус: {booking.status}.'),
                manager_subject='Бронь обновлена',
                manager_text=(
                    f'Бронь #{booking.id} в кафе {booking.cafe_id} обновлена (статус: {booking.status}).'
                ),
            )
            return booking.id

    booking_id = _run(_notify())
    return f'Booking {booking_id} updated notification sent'


@celery_app.task(name='tasks.notify_booking_cancelled')
def notify_booking_cancelled(booking_id: int) -> str:
    """Уведомление об отмене брони."""

    async def _notify() -> int:
        async with get_session() as session:
            booking = await _get_booking(session, booking_id)
            if booking is None:
                logger.warning('Booking %s not found', booking_id)
                return booking_id
            logger.info(
                'Booking %s cancelled: user_id=%s, cafe_id=%s',
                booking.id,
                booking.user_id,
                booking.cafe_id,
            )
            user = await session.get(User, booking.user_id)
            managers = await _get_managers(session, booking.cafe_id)
            _notify_user_and_managers(
                user=user,
                managers=managers,
                user_subject='Бронь отменена',
                user_text=(
                    f'Ваша бронь #{booking.id} в кафе {booking.cafe_id} на {booking.booking_date} отменена.'
                ),
                manager_subject='Бронь отменена',
                manager_text=(
                    f'Бронь #{booking.id} в кафе {booking.cafe_id} на {booking.booking_date} отменена.'
                ),
            )
            return booking.id

    booking_id = _run(_notify())
    return f'Booking {booking_id} cancelled notification sent'


@celery_app.task(name='tasks.notify_booking_reminder')
def notify_booking_reminder(booking_id: int) -> str:
    """Напоминание клиенту о предстоящей брони."""

    async def _notify() -> int:
        async with get_session() as session:
            booking = await _get_booking(session, booking_id)
            if booking is None or not booking.is_active:
                logger.warning(
                    'Booking %s не найдена или неактивна, напоминание пропущено',
                    booking_id,
                )
                return booking_id
            if _as_status(booking.status) == BookingStatus.CANCELED.value:
                logger.info(
                    'Booking %s отменена, напоминание пропущено',
                    booking.id,
                )
                return booking.id

            slot_time = _first_slot_time(booking)
            logger.info(
                'Booking %s reminder: user_id=%s, date=%s, time=%s',
                booking.id,
                booking.user_id,
                booking.booking_date,
                slot_time,
            )

            user = await session.get(User, booking.user_id)
            if user and user.email:
                time_text = f' в {slot_time}' if slot_time else ''
                managers = await _get_managers(session, booking.cafe_id)
                _notify_user_and_managers(
                    user=user,
                    managers=managers,
                    user_subject='Напоминание о брони',
                    user_text=(
                        f'Напоминаем: ваша бронь #{booking.id} в кафе '
                        f'{booking.cafe_id} на {booking.booking_date}'
                        f'{time_text}. Ждём вас!'
                    ),
                    manager_subject='Предстоящая бронь',
                    manager_text=(
                        f'Скоро начнётся бронь #{booking.id} в кафе '
                        f'{booking.cafe_id} на {booking.booking_date}{time_text}.'
                    ),
                )
            return booking.id

    def _as_status(value: Any) -> str:
        """Возвращает строковое значение статуса."""
        return getattr(value, 'value', value)

    booking_id = _run(_notify())
    return f'Booking {booking_id} reminder sent'
