"""Настройка логирования: консоль + файл с ротацией и контекстом пользователя."""

import contextvars
import logging
import os
from logging.handlers import RotatingFileHandler

LOG_DIR = 'logs'
LOG_FILE = os.path.join(LOG_DIR, 'app.log')
MAX_BYTES = 10 * 1024 * 1024  # 10 МБ
BACKUP_COUNT = 5

user_context: contextvars.ContextVar[str] = contextvars.ContextVar(
    'user_context',
    default='SYSTEM',
)


class UserContextFilter(logging.Filter):
    """Добавляет в запись лога информацию о текущем пользователе."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Подставляет значение контекста пользователя в запись."""
        record.user_info = user_context.get()
        return True


def setup_logging() -> None:
    """Настраивает root logger: консоль + файл (ротация) + контекст пользователя."""
    os.makedirs(LOG_DIR, exist_ok=True)

    formatter = logging.Formatter(
        '%(asctime)s | %(levelname)s | %(name)s | %(user_info)s | %(message)s',
    )

    user_filter = UserContextFilter()

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    console_handler.addFilter(user_filter)

    file_handler = RotatingFileHandler(
        LOG_FILE,
        maxBytes=MAX_BYTES,
        backupCount=BACKUP_COUNT,
        encoding='utf-8',
    )
    file_handler.setFormatter(formatter)
    file_handler.addFilter(user_filter)

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(console_handler)
    root.addHandler(file_handler)
