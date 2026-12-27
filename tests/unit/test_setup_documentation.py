"""Keep README "Development Setup" and the clean-checkout CI jobs the same."""

import re
from pathlib import Path

import pytest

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
