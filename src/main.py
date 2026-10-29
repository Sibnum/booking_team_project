"""Точка входа: сборка FastAPI-приложения и подключение роутеров."""

import logging
from contextlib import asynccontextmanager
from typing import AsyncGenerator

import jwt
import uvicorn
from fastapi import FastAPI, Request
from fastapi.openapi.utils import get_openapi
from starlette.middleware.base import RequestResponseEndpoint

from api.v1 import (
    auth,
    booking,
    cafes,
    media,
    slots,
    tables,
    users,
)
from services.exception_handlers import register_exception_handlers
from shared.core.logging_config import setup_logging, user_context
from shared.core.security import decode_access_token
from shared.core.settings import settings

setup_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator:
    """Жизненный цикл приложения FastAPI."""
    yield


app = FastAPI(
    title=settings.title,
    version=settings.version,
    description=settings.description,
    lifespan=lifespan,
)


def custom_openapi() -> dict:
    """Генерирует OpenAPI-схему в формате целевой спецификации.

    Добавляет `servers` и убирает префикс `/api/v1` из путей, т.к. он
    уже учтён в URL сервера.
    """
    if app.openapi_schema:
        return app.openapi_schema

    schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
    )
    schema['servers'] = [
        {
            'url': 'http://localhost:8000/api/v1/',
            'description': 'Локальный сервер',
        },
    ]

    prefix = '/api/v1'
    paths: dict = {}
    for path, item in schema.get('paths', {}).items():
        new_path = path[len(prefix) :] if path.startswith(prefix) else path
        paths[new_path or '/'] = item
    schema['paths'] = paths

    app.openapi_schema = schema
    return schema


app.openapi = custom_openapi


@app.middleware('http')
async def access_log_middleware(
    request: Request,
    call_next: RequestResponseEndpoint,
) -> object:
    """Логирует HTTP-запрос с указанием пользователя (или SYSTEM).

    Контекст пользователя подставляется во все записи лога во время
    обработки запроса через user_context (см. shared/core/logging_config.py).
    """
    user_label = 'SYSTEM'
    auth_header = request.headers.get('Authorization', '')
    if auth_header.lower().startswith('bearer '):
        try:
            payload = decode_access_token(auth_header[7:])
            user_id = payload.get('sub')
            username = payload.get('username')
            user_label = f'username={username} (id={user_id})' if username is not None else f'id={user_id}'
        except jwt.PyJWTError:
            user_label = 'invalid-token'

    token = user_context.set(user_label)
    try:
        response = await call_next(request)
        logger.info(
            '%s %s -> %s',
            request.method,
            request.url.path,
            response.status_code,
        )
        return response
    finally:
        user_context.reset(token)


register_exception_handlers(app)

app.include_router(auth.router, prefix='/api/v1')
app.include_router(users.router, prefix='/api/v1')
app.include_router(cafes.router, prefix='/api/v1')
app.include_router(tables.router, prefix='/api/v1')
app.include_router(slots.router, prefix='/api/v1')
app.include_router(booking.router, prefix='/api/v1')
app.include_router(media.router, prefix='/api/v1')


@app.get(
    path='/',
    response_model=dict,
)
async def index() -> dict:
    """Основная страница."""
    logger.info('GET / — health-check')
    return {
        'app': f'{settings.title} ({settings.version})',
        'description': settings.description,
        'status': 'OK',
    }


if __name__ == '__main__':
    uvicorn.run(app, host='0.0.0.0', port=8000)
