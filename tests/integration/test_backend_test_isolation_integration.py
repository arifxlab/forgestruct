"""Prove that test runs cannot touch another run's services or a developer's database."""

import asyncio
import subprocess
import sys
from collections.abc import Iterator, Mapping
from contextlib import ExitStack

import asyncpg
import pytest
from scripts.backend_test_ownership import (
    DATABASE_URL_VARIABLES,
    REDIS_URL_VARIABLES,
    TOKEN_VARIABLE,
    IsolationError,
)
from scripts.run_backend_tests import REPOSITORY_ROOT, DisposableServices, disposable_services
from sqlalchemy.engine import make_url


def create_lifecycle_database(run: DisposableServices) -> None:
    """Make every configured database exist, so that only the token can cause a refusal."""

    run.compose(
        "exec", "-T", "postgres", "createdb", "-U", "forgestruct_test", "forgestruct_lifecycle"
    )


@pytest.fixture(scope="module")
def other_run() -> Iterator[DisposableServices]:
    """Services this run must not touch: another run, or a developer's database."""

    with disposable_services() as services:
        create_lifecycle_database(services)
        yield services


@pytest.fixture(scope="module")
def own_run() -> Iterator[DisposableServices]:
    """Services that these tests own but never migrate."""

    with disposable_services() as services:
        create_lifecycle_database(services)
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


def redis_command(run: DisposableServices, *arguments: str) -> str:
    return run.compose("exec", "-T", "redis", "redis-cli", *arguments, capture=True)


def owned_resources(project: str) -> dict[str, list[str]]:
    label = f"label=com.docker.compose.project={project}"
    commands = {
        "containers": ["docker", "ps", "--all", "--quiet", "--no-trunc", "--filter", label],
        "networks": ["docker", "network", "ls", "--quiet", "--no-trunc", "--filter", label],
        "volumes": ["docker", "volume", "ls", "--quiet", "--filter", label],
    }
    return {
        kind: subprocess.run(command, check=True, capture_output=True, text=True).stdout.split()
        for kind, command in commands.items()
    }


def run_pytest_directly(environment: Mapping[str, str]) -> subprocess.CompletedProcess[str]:
    """Run an integration test that writes to its database, without the supported command."""

    return subprocess.run(
        [
            *(sys.executable, "-m", "pytest", "-p", "no:cacheprovider"),
            "tests/integration/test_health.py",
            "tests/integration/test_vite_api_proxy_integration.py",
        ],
        cwd=REPOSITORY_ROOT,
        env=dict(environment),
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )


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


@pytest.mark.parametrize(
    ("changed_settings", "reason"),
    [
        ({TOKEN_VARIABLE: ""}, f"{TOKEN_VARIABLE} is not set"),
        ({TOKEN_VARIABLE: "a-token-from-somewhere-else"}, "does not belong to this test run"),
    ],
)
def test_direct_pytest_refuses_a_matching_database_it_does_not_own(
    other_run: DisposableServices, changed_settings: dict[str, str], reason: str
) -> None:
    # Everything but the token matches: APP_ENV, loopback host, port, user, password, and name.
    misleading = other_run.environment() | changed_settings

    result = run_pytest_directly(misleading)

    assert result.returncode == 3
    assert reason in result.stdout + result.stderr
    assert "no tests ran" in result.stdout
    assert table_count(misleading) == 0


@pytest.mark.parametrize(
    "setting", ["DATABASE_URL", *DATABASE_URL_VARIABLES, "REDIS_URL", *REDIS_URL_VARIABLES]
)
def test_direct_pytest_refuses_when_one_setting_names_another_server(
    other_run: DisposableServices, own_run: DisposableServices, setting: str
) -> None:
    mixed = own_run.environment() | {setting: other_run.environment()[setting]}

    result = run_pytest_directly(mixed)

    assert result.returncode == 3
    assert "does not belong to this test run" in result.stdout + result.stderr
    assert "no tests ran" in result.stdout


def test_direct_pytest_refuses_a_server_without_a_token(this_run: DisposableServices) -> None:
    create_lifecycle_database(this_run)
    this_run.compose(
        *("exec", "-T", "postgres", "psql", "-U", "forgestruct_test", "-d", "forgestruct_test"),
        *("-qc", "COMMENT ON ROLE forgestruct_test IS NULL"),
    )

    result = run_pytest_directly(this_run.environment())

    assert result.returncode == 3
    assert "does not belong to this test run" in result.stdout + result.stderr
    assert table_count(this_run.environment()) == 0


def test_stopping_the_first_of_three_runs_leaves_the_others_working() -> None:
    stacks = [ExitStack() for _ in range(3)]
    with stacks[0], stacks[1], stacks[2]:
        runs = [stack.enter_context(disposable_services()) for stack in stacks]
        environments = [run.environment() for run in runs]
        ports = {
            make_url(environment[name]).port
            for environment in environments
            for name in ("DATABASE_URL", "REDIS_URL")
        }
        assert len({run.project for run in runs}) == 3
        assert len({run.server_identity() for run in runs}) == 3
        assert len({redis_command(run, "INFO", "server") for run in runs}) == 3
        assert len(ports) == 6
        before = [owned_resources(run.project) for run in runs]
        assert all(len(resources["containers"]) == 2 for resources in before)

        stacks[0].close()

        assert not any(owned_resources(runs[0].project).values())
        for run, environment, resources in zip(runs[1:], environments[1:], before[1:], strict=True):
            assert owned_resources(run.project) == resources
            assert run.environment() == environment
            assert run.compose("ps", "--format", "{{.Health}}", capture=True).split() == [
                "healthy",
                "healthy",
            ]
            run.migrate(environment)
            assert query(environment, "SELECT count(*) FROM alembic_version") == 1
            assert redis_command(run, "SET", "still-usable", run.project) == "OK"
            assert redis_command(run, "GET", "still-usable") == run.project

    assert not any(resource for run in runs for resource in owned_resources(run.project).values())
