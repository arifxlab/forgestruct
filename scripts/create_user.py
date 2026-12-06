"""Provision a user without workspace membership from environment values."""

import asyncio
import os

from backend.app.core.auth import hash_password, normalize_email
from backend.app.db.session import AsyncSessionFactory, dispose_database_engine
from backend.app.models.user import User


async def create_user() -> str:
    email = normalize_email(os.environ["CREATE_USER_EMAIL"])
    password_hash = await asyncio.to_thread(hash_password, os.environ["CREATE_USER_PASSWORD"])
    async with AsyncSessionFactory() as session, session.begin():
        session.add(User(email=email, password_hash=password_hash))
    return email


async def main() -> None:
    try:
        email = await create_user()
        print(f"Created user account {email}; a workspace owner/admin must add membership.")
    finally:
        await dispose_database_engine()


if __name__ == "__main__":
    asyncio.run(main())
