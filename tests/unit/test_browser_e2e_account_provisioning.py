import pytest
from scripts.provision_browser_e2e_account import validate_browser_e2e_target

_VALID_TARGET = {
    "app_env": "testing",
    "database_url": "postgresql+asyncpg://forgestruct_browser_e2e:test@postgres:5432/forgestruct_browser_e2e",
    "email": "browser-e2e@example.test",
    "password": "a" * 64,
    "workspace_name": "Browser E2E Workspace",
    "second_email": "browser-e2e-isolated@example.test",
    "second_password": "b" * 64,
}


def test_browser_e2e_provisioning_accepts_two_fixed_isolated_accounts() -> None:
    validate_browser_e2e_target(**_VALID_TARGET)


@pytest.mark.parametrize(
    ("field", "value"),
    (
        ("second_email", "operator@example.com"),
        ("second_password", "not-a-generated-secret"),
        ("second_password", "a" * 64),
        ("database_url", "postgresql+asyncpg://user:pass@example.com/production"),
    ),
)
def test_browser_e2e_provisioning_rejects_unapproved_secondary_targets(
    field: str,
    value: str,
) -> None:
    arguments = dict(_VALID_TARGET)
    arguments[field] = value

    with pytest.raises(RuntimeError, match="restricted to synthetic isolated test data"):
        validate_browser_e2e_target(**arguments)
