"""Run the backend tests against PostgreSQL and Redis that belong to this run only.

Each run starts its own Compose project on free loopback ports and removes only that project.
Inherited settings never reach the migrations or tests, and nothing is migrated until the
application settings are shown to reach this run's PostgreSQL server. The integration tests
check separately that every service carries this run's token; see backend_test_ownership.py.

Usage: python -m scripts.run_backend_tests [--unit-only] [pytest arguments]
"""

import asyncio
import os
import signal
import subprocess
import sys
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from backend.app.core.config import Settings, get_settings
from scripts.backend_test_ownership import (
    DATABASE_URL_VARIABLES,
    REDIS_TOKEN_DATABASE,
    REDIS_TOKEN_KEY,
    REDIS_URL_VARIABLES,
    TOKEN_VARIABLE,
    IsolationError,
)
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
COMPOSE_FILE = REPOSITORY_ROOT / "infrastructure" / "docker" / "docker-compose.test.yml"
DATABASE_USER = "forgestruct_test"
DATABASE_PASSWORD = "forgestruct-ci-only"
TEST_DATABASE = "forgestruct_test"
LIFECYCLE_DATABASE = "forgestruct_lifecycle"
SERVER_IDENTITY_QUERY = "SELECT system_identifier FROM pg_control_system()"
TEST_ONLY_VARIABLES = {TOKEN_VARIABLE, *DATABASE_URL_VARIABLES, *REDIS_URL_VARIABLES}


def isolated_environment(
    inherited: Mapping[str, str], *, postgres_port: int, redis_port: int
) -> dict[str, str]:
    """Return the inherited environment with every application and test setting replaced."""

    def database_url(name: str) -> str:
        return (
            f"postgresql+asyncpg://{DATABASE_USER}:{DATABASE_PASSWORD}"
            f"@127.0.0.1:{postgres_port}/{name}"
        )

    def redis_url(index: int) -> str:
        return f"redis://127.0.0.1:{redis_port}/{index}"

    replaced = {name.upper() for name in Settings.model_fields} | TEST_ONLY_VARIABLES
    environment = {name: value for name, value in inherited.items() if name.upper() not in replaced}
    environment.update(
        APP_ENV="testing",
        POSTGRES_DB=TEST_DATABASE,
        POSTGRES_USER=DATABASE_USER,
        POSTGRES_PASSWORD=DATABASE_PASSWORD,
        DATABASE_URL=database_url(TEST_DATABASE),
        REDIS_URL=redis_url(0),
        CELERY_BROKER_URL=redis_url(1),
        CELERY_RESULT_BACKEND=redis_url(2),
        SECRET_KEY="ci-only-secret-key-not-used-outside-tests-0123456789",
        TEST_DATABASE_URL=database_url(TEST_DATABASE),
        TEST_REDIS_URL=redis_url(3),
        TEST_CELERY_BROKER_URL=redis_url(4),
        TEST_CELERY_RESULT_BACKEND=redis_url(5),
        FORGESTRUCT_DISPOSABLE_DATABASE_URL=database_url(LIFECYCLE_DATABASE),
        MIGRATION_TEST_ADMIN_URL=database_url("postgres"),
        # Test clients share one address and few users, and send far more than any person. The limit
        # itself still runs on every request; its tests use limiters of their own.
        API_RATE_LIMIT_READ_PER_MINUTE="1000000",
        API_RATE_LIMIT_WRITE_PER_MINUTE="1000000",
        API_RATE_LIMIT_UPLOAD_PER_MINUTE="1000000",
        API_RATE_LIMIT_ANONYMOUS_PER_MINUTE="1000000",
    )
    return environment


@dataclass(frozen=True)
class DisposableServices:
    """PostgreSQL and Redis in a Compose project that only one test run knows."""

    project: str
    token: str = field(default_factory=lambda: uuid4().hex, repr=False)

    def compose(self, *arguments: str, capture: bool = False) -> str:
        environment = {
            name: value
            for name, value in os.environ.items()
            if not name.upper().startswith("COMPOSE_")
        }
        environment["FORGESTRUCT_TEST_PROJECT"] = self.project
        result = subprocess.run(
            [
                *("docker", "compose", "--project-name", self.project),
                *("--file", str(COMPOSE_FILE), *arguments),
            ],
            cwd=REPOSITORY_ROOT,
            env=environment,
            check=True,
            text=True,
            stdout=subprocess.PIPE if capture else None,
        )
        return (result.stdout or "").strip()

    def published_port(self, service: str, container_port: int) -> int:
        address = self.compose("port", service, str(container_port), capture=True)
        host, _, port = address.rpartition(":")
        if host != "127.0.0.1" or not port.isdecimal() or port == "0":
            raise IsolationError(f"{service} has no loopback port: {address!r}")
        return int(port)

    def environment(self) -> dict[str, str]:
        return isolated_environment(
            os.environ,
            postgres_port=self.published_port("postgres", 5432),
            redis_port=self.published_port("redis", 6379),
        ) | {TOKEN_VARIABLE: self.token}

    def claim(self) -> None:
        """Write this run's token from inside its own containers, never through a URL."""

        self.compose(
            *("exec", "-T", "postgres", "psql", "-U", DATABASE_USER, "-d", TEST_DATABASE),
            *("-v", "ON_ERROR_STOP=1", "-qc", f"COMMENT ON ROLE {DATABASE_USER} IS '{self.token}'"),
        )
        self.compose(
            *("exec", "-T", "redis", "redis-cli", "-e", "-n", str(REDIS_TOKEN_DATABASE)),
            *("SET", REDIS_TOKEN_KEY, self.token),
            capture=True,
        )

    def server_identity(self) -> str:
        """Read the PostgreSQL identity inside this run's own container."""

        return self.compose(
            *("exec", "-T", "postgres", "psql", "-U", DATABASE_USER, "-d", TEST_DATABASE),
            *("-Atc", SERVER_IDENTITY_QUERY),
            capture=True,
        )

    def migrate(self, environment: Mapping[str, str]) -> None:
        """Migrate the test database, but only after proving that it is this run's database."""

        reached = subprocess.run(
            [sys.executable, "-m", "scripts.run_backend_tests", "--print-server-identity"],
            cwd=REPOSITORY_ROOT,
            env=dict(environment),
            check=False,
            text=True,
            stdout=subprocess.PIPE,
        )
        expected = self.server_identity()
        if reached.returncode != 0 or not expected or reached.stdout.strip() != expected:
            raise IsolationError(
                "The application settings do not reach this run's PostgreSQL. Nothing was migrated."
            )
        for arguments in (("upgrade", "head"), ("check",)):
            subprocess.run(
                [sys.executable, "-m", "alembic", *arguments],
                cwd=REPOSITORY_ROOT,
                env=dict(environment),
                check=True,
            )
        # The storage-cleanup tests need a migrated database without other tests' records.
        self.compose(
            *("exec", "-T", "postgres", "createdb", "-U", DATABASE_USER),
            *("-T", TEST_DATABASE, LIFECYCLE_DATABASE),
        )


@contextmanager
def disposable_services() -> Iterator[DisposableServices]:
    services = DisposableServices(project=f"forgestruct-test-{uuid4().hex}")
    try:
        services.compose("up", "--detach", "--wait", "--wait-timeout", "120")
        services.claim()
        yield services
    finally:
        services.compose("down", "--volumes")


async def configured_server_identity() -> str:
    """Read the identity of the server that the application settings point to."""

    url = make_url(get_settings().database_url.get_secret_value())
    if (url.username, url.host, url.database) != (DATABASE_USER, "127.0.0.1", TEST_DATABASE):
        raise IsolationError("The application settings do not name the test database.")
    engine = create_async_engine(url, poolclass=NullPool, connect_args={"timeout": 10})
    try:
        async with engine.connect() as connection:
            return str(await connection.scalar(text(SERVER_IDENTITY_QUERY)))
    finally:
        await engine.dispose()


def run_pytest(arguments: Sequence[str], environment: Mapping[str, str]) -> int:
    command = [sys.executable, "-m", "pytest", *arguments]
    return subprocess.run(
        command, cwd=REPOSITORY_ROOT, env=dict(environment), check=False
    ).returncode


def main(arguments: Sequence[str]) -> int:
    if list(arguments) == ["--print-server-identity"]:
        print(asyncio.run(configured_server_identity()))
        return 0
    if arguments and arguments[0] == "--unit-only":
        # Port 1 has no server, so a unit test that needs a service fails.
        environment = isolated_environment(os.environ, postgres_port=1, redis_port=1)
        return run_pytest(["tests/unit", *arguments[1:]], environment)

    # Turn a termination request into an exit that still removes this run's services.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        with disposable_services() as services:
            environment = services.environment()
            services.migrate(environment)
            return run_pytest(arguments, environment)
    except IsolationError as error:
        print(f"Refusing to continue: {error}", file=sys.stderr)
    except subprocess.CalledProcessError as error:
        print(f"Command failed with exit code {error.returncode}: {error.cmd}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
