"""Prove that test runs cannot touch another run's services or a developer's database."""

import asyncio
import subprocess
from collections.abc import Iterator, Mapping

import asyncpg
import pytest
from scripts.run_backend_tests import DisposableServices, IsolationError, disposable_services
from sqlalchemy.engine import make_url


@pytest.fixture(scope="module")
def other_run() -> Iterator[DisposableServices]:
    """Services this run must not touch: another run, or a developer's database."""

    with disposable_services() as services:
        yield services


@pytest.fixture
def this_run() -> Iterator[DisposableServices]:
    with disposable_services() as services:
        yield services


def query(environment: Mapping[str, str], sql: str) -> object:
    async def fetch() -> object:
        url = make_url(environment["DATABASE_URL"]).set(drivername="postgresql")
        connection = await asyncpg.connect(url.render_as_string(hide_password=False))
        try:
            return await connection.fetchval(sql)
        finally:
            await connection.close()

    return asyncio.run(fetch())


def table_count(environment: Mapping[str, str]) -> object:
    return query(
        environment, "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'"
    )


def container_ids(project: str) -> list[str]:
    label = f"label=com.docker.compose.project={project}"
    result = subprocess.run(
        ["docker", "ps", "--all", "--quiet", "--filter", label],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.split()


def test_migration_ignores_an_inherited_database_url(
    other_run: DisposableServices,
    this_run: DisposableServices,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    developer_database = other_run.environment()
    monkeypatch.setenv("DATABASE_URL", developer_database["DATABASE_URL"])
    monkeypatch.setenv("COMPOSE_PROJECT_NAME", other_run.project)

    environment = this_run.environment()
    this_run.migrate(environment)

    assert environment["DATABASE_URL"] != developer_database["DATABASE_URL"]
    assert query(environment, "SELECT count(*) FROM alembic_version") == 1
    assert table_count(developer_database) == 0


def test_migration_is_refused_when_settings_reach_another_server(
    other_run: DisposableServices, this_run: DisposableServices
) -> None:
    other_database = other_run.environment()
    redirected = this_run.environment() | {"DATABASE_URL": other_database["DATABASE_URL"]}

    with pytest.raises(IsolationError, match="Nothing was migrated"):
        this_run.migrate(redirected)

    assert table_count(other_database) == 0
    assert table_count(this_run.environment()) == 0


def test_stopping_one_run_leaves_a_concurrent_run_working(other_run: DisposableServices) -> None:
    before = container_ids(other_run.project)
    survivor = other_run.environment()

    with disposable_services() as stopped:
        environment = stopped.environment()
        assert stopped.project != other_run.project
        for name in ("DATABASE_URL", "REDIS_URL"):
            assert make_url(environment[name]).port != make_url(survivor[name]).port
        assert stopped.server_identity() != other_run.server_identity()
        assert len(container_ids(stopped.project)) == 2

    assert container_ids(stopped.project) == []
    assert container_ids(other_run.project) == before
    assert other_run.environment() == survivor
    assert query(survivor, "SELECT 1") == 1
    assert other_run.compose("exec", "-T", "redis", "redis-cli", "ping", capture=True) == "PONG"
