"""Provision a user without workspace membership from environment values."""

import asyncio
import os

from backend.app.core.auth import hash_password, normalize_email
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.models.enums import SecurityAuditAction
from backend.app.models.user import User
from backend.app.services.security_audit import begin_administration, record_administration


async def create_user() -> str:
    email = normalize_email(os.environ["CREATE_USER_EMAIL"])
    password_hash = await asyncio.to_thread(hash_password, os.environ["CREATE_USER_PASSWORD"])
    async with AsyncSessionFactory() as session, session.begin():
        run = await begin_administration(session, os.environ.get("ADMINISTRATION_ACTOR_EMAIL"))
        user = User(email=email, password_hash=password_hash)
        session.add(user)
        await session.flush()
        record_administration(
            session, run, SecurityAuditAction.USER_CREATED, target_user_id=user.id
        )
    return email


async def main() -> None:
    try:
        email = await create_user()
        print(f"Created user account {email}; a workspace owner/admin must add membership.")
    finally:
        await dispose_database_engine()


if __name__ == "__main__":
    asyncio.run(main())
