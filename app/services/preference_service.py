import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import AppError
from app.models import Preference, User
from app.schemas.auth import UserOut
from app.schemas.preference import PreferenceOut, PreferenceUpdate


async def get_user(session: AsyncSession, user_id: uuid.UUID) -> User:
    user = await session.get(User, user_id)
    if user is None:
        raise AppError("Account not found.", 404)
    return user


def to_user_out(user: User) -> UserOut:
    return UserOut(
        name=user.name,
        email=user.email,
        phone=user.phone,
        preferences=PreferenceOut.model_validate(user.preference),
    )


async def update_preferences(
    session: AsyncSession, user_id: uuid.UUID, changes: PreferenceUpdate
) -> Preference:
    preference = (await get_user(session, user_id)).preference
    nullable = {"location", "education", "experience_years", "min_salary"}
    for field, value in changes.model_dump(exclude_unset=True).items():
        if value is not None or field in nullable:
            setattr(preference, field, value)
    await session.commit()
    return preference
