"""Keep README "Development Setup" and the clean-checkout CI jobs the same."""

import re
from pathlib import Path

import pytest
from backend.app.core.config import Settings

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def _read(relative_path: str) -> str:
    return (REPOSITORY_ROOT / relative_path).read_text(encoding="utf-8")


def _documented_setup_commands() -> list[str]:
    readme = _read("README.md")
    section = readme.split("## Development Setup\n", 1)[1].split("\n## ", 1)[0]
    blocks = re.findall(r"```(?:powershell|bash)\n(.*?)```", section, flags=re.DOTALL)
    commands = [line.strip() for block in blocks for line in block.splitlines()]
    return sorted({line for line in commands if line.startswith(("uv ", "npm ", "docker "))})


def _clean_checkout_jobs() -> str:
    return _read(".github/workflows/ci.yml").split("\n  clean-checkout-linux:\n", 1)[1]


def test_setup_section_has_commands() -> None:
    assert len(_documented_setup_commands()) >= 15


@pytest.mark.parametrize("command", _documented_setup_commands())
def test_clean_checkout_jobs_run_documented_command(command: str) -> None:
    assert command in _clean_checkout_jobs()


def test_development_services_need_only_the_example_settings() -> None:
    compose = _read("infrastructure/docker/docker-compose.dev.yml")
    required = set(re.findall(r"(?<!\$)\$\{(\w+):\?", compose))
    provided = dict(
        line.split("=", 1)
        for line in _read(".env.example").splitlines()
        if "=" in line and not line.startswith("#")
    )

    assert required
    assert {name for name in required if not provided.get(name)} == set()


def _example_settings(prefix: str) -> dict[str, str]:
    lines = _read(".env.example").splitlines()
    return dict(re.findall(rf"^{prefix}([A-Z][A-Z0-9_]*)=(.*)$", "\n".join(lines), re.MULTILINE))


def test_example_settings_cover_every_application_setting() -> None:
    documented = _example_settings("") | _example_settings("# ")

    assert {name.upper() for name in Settings.model_fields} - documented.keys() == set()


def test_commented_example_settings_show_the_defaults() -> None:
    commented = _example_settings("# ")

    assert commented
    for name, value in commented.items():
        default = Settings.model_fields[name.lower()].default
        assert value == ("" if default is None else str(default)), name
