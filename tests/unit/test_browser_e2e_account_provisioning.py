from __future__ import annotations

import pytest
from scripts.provision_browser_e2e_account import validate_browser_e2e_target

_DATABASE_URL = "postgresql+asyncpg://test:test@postgres:5432/forgestruct_browser_e2e"
_REMOTE_DATABASE_URL = "postgresql+asyncpg://test:test@db.example/forgestruct_browser_e2e"
_WRONG_DATABASE_URL = "postgresql+asyncpg://test:test@postgres:5432/forgestruct"
_EMAIL = "browser-e2e@example.test"
_PASSWORD = "a" * 64
_WORKSPACE = "Browser E2E Workspace"


def test_browser_e2e_account_provisioning_accepts_only_synthetic_isolated_target() -> None:
    validate_browser_e2e_target("testing", _DATABASE_URL, _EMAIL, _PASSWORD, _WORKSPACE)


@pytest.mark.parametrize(
    ("app_env", "database_url", "email", "password", "workspace_name"),
    [
        ("production", _DATABASE_URL, _EMAIL, _PASSWORD, _WORKSPACE),
        ("testing", _REMOTE_DATABASE_URL, _EMAIL, _PASSWORD, _WORKSPACE),
        ("testing", _WRONG_DATABASE_URL, _EMAIL, _PASSWORD, _WORKSPACE),
        ("testing", _DATABASE_URL, "real-user@example.com", _PASSWORD, _WORKSPACE),
        ("testing", _DATABASE_URL, _EMAIL, "not-a-generated-password", _WORKSPACE),
        ("testing", _DATABASE_URL, _EMAIL, _PASSWORD, "Production workspace"),
    ],
)
def test_browser_e2e_account_provisioning_rejects_non_test_targets(
    app_env: str,
    database_url: str,
    email: str,
    password: str,
    workspace_name: str,
) -> None:
    with pytest.raises(RuntimeError, match="synthetic isolated test data"):
        validate_browser_e2e_target(app_env, database_url, email, password, workspace_name)


def test_browser_e2e_account_provisioning_rejects_malformed_database_url() -> None:
    with pytest.raises(RuntimeError, match="isolated test database"):
        validate_browser_e2e_target("testing", "://bad", _EMAIL, _PASSWORD, _WORKSPACE)
