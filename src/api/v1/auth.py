"""Аутентификация: вход в систему и выдача JWT-токена."""

from fastapi import APIRouter, status
from pydantic import BaseModel

from api.v1.deps import DbSession
from api.validators import validate_login
from schemas.base import AuthData
from shared.core.security import create_access_token

router = APIRouter(prefix='/auth', tags=['Аутентификация'])


class TokenResponse(BaseModel):
    """Ответ с токеном."""

    access_token: str
    token_type: str = 'bearer'


@router.post(
    '/login',
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
    summary='Получение токена авторизации',
    responses={
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            'description': 'Неверный логин или пароль',
        },
    },
)
async def login(
    data: AuthData,
    session: DbSession,
) -> TokenResponse:
    """Проверяет логин/пароль и возвращает JWT."""
    user = await validate_login(data, session)
    token = create_access_token(
        subject=user.id,
        extra_claims={'username': user.username},
    )
    return TokenResponse(access_token=token)
