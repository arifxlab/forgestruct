"""The contract for environment variables that are not application settings.

See "Unknown environment variables" in docs/OPERATIONS.md for the decision these tests support.
"""

import re
from pathlib import Path

import pytest
from backend.app.core.config import Settings
from pydantic import ValidationError
from pydantic_settings import SettingsConfigDict

EXAMPLE_FILE = Path(__file__).resolve().parents[2] / ".env.example"
REQUIRED_SETTINGS = {name for name, field in Settings.model_fields.items() if field.is_required()}


class FailFastSettings(Settings):
    """The rejected alternative: refuse every unknown name in the environment file."""

    model_config = SettingsConfigDict(extra="forbid")


@pytest.fixture(autouse=True)
def only_the_environment_file(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


@pytest.fixture
def environment_file(tmp_path: Path) -> Path:
    path = tmp_path / "settings.env"
    path.write_text(EXAMPLE_FILE.read_text(encoding="utf-8"), encoding="utf-8")
    return path


def _append(path: Path, line: str) -> None:
    path.write_text(f"{path.read_text(encoding='utf-8')}\n{line}\n", encoding="utf-8")


def test_example_file_shares_names_with_other_consumers_and_still_loads() -> None:
    names = set(re.findall(r"^([A-Z][A-Z0-9_]*)=", EXAMPLE_FILE.read_text("utf-8"), re.MULTILINE))
    other_consumers = names - {name.upper() for name in Settings.model_fields}

    assert {"FORGESTRUCT_HTTP_PORT", "BOOTSTRAP_EMAIL", "VALIDATION_CPU_LIMIT"} <= other_consumers
    assert Settings(_env_file=EXAMPLE_FILE).app_name == "ForgeStruct"


def test_unknown_names_are_ignored_from_the_file_and_the_process(
    monkeypatch: pytest.MonkeyPatch, environment_file: Path
) -> None:
    _append(environment_file, "UNKNOWN_FILE_SETTING=file")
    monkeypatch.setenv("UNKNOWN_PROCESS_SETTING", "process")

    settings = Settings(_env_file=environment_file)

    assert settings == Settings(_env_file=EXAMPLE_FILE)
    assert not hasattr(settings, "unknown_file_setting")
    assert not hasattr(settings, "unknown_process_setting")


def test_a_misspelled_optional_setting_keeps_its_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HEALTH_CHECK_TIMEOUT_SECOND", "1")

    assert Settings(_env_file=EXAMPLE_FILE).health_check_timeout_seconds == 5.0


def test_rejecting_unknown_names_would_break_the_documented_setup() -> None:
    with pytest.raises(ValidationError) as caught:
        FailFastSettings(_env_file=EXAMPLE_FILE)

    errors = caught.value.errors()
    assert {error["type"] for error in errors} == {"extra_forbidden"}
    assert ("forgestruct_http_port",) in {error["loc"] for error in errors}


def test_rejecting_unknown_names_would_not_catch_a_misspelled_process_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("STORAGE_BACKND", "local")

    with pytest.raises(ValidationError) as caught:
        FailFastSettings(_env_file=EXAMPLE_FILE)

    assert ("storage_backnd",) not in {error["loc"] for error in caught.value.errors()}


def test_missing_required_settings_stop_startup() -> None:
    with pytest.raises(ValidationError) as caught:
        Settings(_env_file=None)

    errors = caught.value.errors()
    assert {error["type"] for error in errors} == {"missing"}
    assert {error["loc"][0] for error in errors} == REQUIRED_SETTINGS


def test_an_invalid_known_setting_stops_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_PORT", "70000")

    with pytest.raises(ValidationError, match="api_port"):
        Settings(_env_file=EXAMPLE_FILE)


@pytest.mark.parametrize(
    ("name", "value"),
    [("API_PORT", "70000"), ("APP_ENV", "production")],
    ids=["field error", "cross-field error"],
)
def test_configuration_errors_do_not_print_environment_values(
    monkeypatch: pytest.MonkeyPatch, environment_file: Path, name: str, value: str
) -> None:
    # A shared file can hold a secret that this application does not know about.
    _append(environment_file, "BOOTSTRAP_PASSWORD=not-for-logs")
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError) as caught:
        Settings(_env_file=environment_file)

    assert "not-for-logs" not in str(caught.value)
    assert "input_value" not in str(caught.value)
