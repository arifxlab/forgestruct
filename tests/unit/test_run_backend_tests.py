import subprocess
from unittest.mock import Mock

import pytest
from scripts import run_backend_tests

DEVELOPER_URL = "postgresql+asyncpg://developer:secret@db.example.test:5432/important"


@pytest.mark.parametrize(
    "name",
    ["DATABASE_URL", "database_url", "TEST_DATABASE_URL", "MIGRATION_TEST_ADMIN_URL"],
)
def test_inherited_database_settings_never_reach_a_test_run(name: str) -> None:
    environment = run_backend_tests.isolated_environment(
        {name: DEVELOPER_URL, "STORAGE_LOCAL_PATH": "/developer/files", "PATH": "/bin"},
        postgres_port=40001,
        redis_port=40002,
    )

    assert DEVELOPER_URL not in environment.values()
    assert "STORAGE_LOCAL_PATH" not in environment
    assert environment["PATH"] == "/bin"
    urls = [value for key, value in environment.items() if "://" in value]
    assert len(urls) == 10
    assert all("@127.0.0.1:40001/" in url or "//127.0.0.1:40002/" in url for url in urls)


def test_nothing_is_migrated_when_the_identity_check_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    services = run_backend_tests.DisposableServices(project="forgestruct-test-example")
    run = Mock(return_value=subprocess.CompletedProcess([], 0, stdout="other-server\n"))
    monkeypatch.setattr(run_backend_tests.subprocess, "run", run)
    monkeypatch.setattr(
        run_backend_tests.DisposableServices, "server_identity", lambda _: "this-server"
    )

    with pytest.raises(run_backend_tests.IsolationError):
        services.migrate({})

    assert run.call_count == 1
    assert "--print-server-identity" in run.call_args.args[0]


def test_failed_startup_removes_only_its_own_project(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COMPOSE_PROJECT_NAME", "developer-project")
    calls: list[tuple[list[str], dict[str, str]]] = []

    def run(command: list[str], *, env: dict[str, str], **_: object) -> Mock:
        calls.append((command, env))
        if "up" in command:
            raise subprocess.CalledProcessError(1, command)
        return Mock(stdout="")

    monkeypatch.setattr(run_backend_tests.subprocess, "run", run)

    assert run_backend_tests.main([]) == 1
    assert run_backend_tests.main([]) == 1

    projects = [command[command.index("--project-name") + 1] for command, _ in calls]
    assert projects[0] == projects[1] != projects[2] == projects[3]
    assert ["down" in command for command, _ in calls] == [False, True, False, True]
    assert all("COMPOSE_PROJECT_NAME" not in env for _, env in calls)
