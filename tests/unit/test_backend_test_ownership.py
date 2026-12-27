from unittest.mock import Mock

import pytest
from scripts import backend_test_ownership, run_backend_tests


@pytest.mark.parametrize("token", [None, ""])
async def test_missing_token_is_refused_before_connecting(
    monkeypatch: pytest.MonkeyPatch, token: str | None
) -> None:
    connect = Mock(side_effect=AssertionError("connected to an unproven service"))
    monkeypatch.setattr(backend_test_ownership, "create_async_engine", connect)
    monkeypatch.setattr(backend_test_ownership, "Redis", connect)
    if token is None:
        monkeypatch.delenv(backend_test_ownership.TOKEN_VARIABLE, raising=False)
    else:
        monkeypatch.setenv(backend_test_ownership.TOKEN_VARIABLE, token)

    with pytest.raises(backend_test_ownership.IsolationError, match="is not set"):
        await backend_test_ownership.verify_test_run_ownership()

    connect.assert_not_called()


def test_inherited_token_never_reaches_a_test_run() -> None:
    environment = run_backend_tests.isolated_environment(
        {backend_test_ownership.TOKEN_VARIABLE: "inherited"}, postgres_port=1, redis_port=1
    )

    assert backend_test_ownership.TOKEN_VARIABLE not in environment
