"""Provision or grant the explicit platform-operator capability."""

import asyncio
import os

from backend.app.core.auth import hash_password, normalize_email
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.models.enums import SecurityAuditAction
from backend.app.models.user import User
from backend.app.services.security_audit import begin_administration, record_administration
from sqlalchemy import func, select


async def provision_platform_operator(email: str, password: str | None = None) -> tuple[str, bool]:
    normalized_email = normalize_email(email)

    async with AsyncSessionFactory() as session, session.begin():
        run = await begin_administration(session, os.environ.get("ADMINISTRATION_ACTOR_EMAIL"))
        user = await session.scalar(
            select(User).where(func.lower(User.email) == normalized_email).with_for_update()
        )
        created_user = False
        if user is None:
            if not password:
                raise ValueError("A password is required when provisioning a new operator.")
            password_hash = await asyncio.to_thread(hash_password, password)
            user = User(email=normalized_email, password_hash=password_hash, is_active=True)
            session.add(user)
            await session.flush()
            record_administration(
                session, run, SecurityAuditAction.USER_CREATED, target_user_id=user.id
            )
            created_user = True
        if not user.is_active:
            raise ValueError("The inactive user cannot be granted platform-operator privileges.")
        if not user.is_platform_operator:
            user.is_platform_operator = True
            record_administration(
                session, run, SecurityAuditAction.PLATFORM_OPERATOR_GRANTED, target_user_id=user.id
            )

    return normalized_email, created_user


async def main() -> None:
    try:
        email, created_user = await provision_platform_operator(
            os.environ["PLATFORM_OPERATOR_EMAIL"],
            os.environ.get("PLATFORM_OPERATOR_PASSWORD"),
        )
        action = "Provisioned" if created_user else "Granted operator access to"
        print(f"{action} {email}.")
    finally:
        await dispose_database_engine()


if __name__ == "__main__":
    asyncio.run(main())
