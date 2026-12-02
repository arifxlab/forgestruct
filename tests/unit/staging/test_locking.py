import pytest
from backend.app.staging.locking import staging_lock_id


def test_staging_lock_id_is_deterministic() -> None:
    assert staging_lock_id("example-staging-key") == staging_lock_id("example-staging-key")


def test_different_staging_keys_produce_different_lock_ids() -> None:
    assert staging_lock_id("staging-key-one") != staging_lock_id("staging-key-two")


def test_staging_lock_id_fits_signed_64_bit_integer() -> None:
    lock_id = staging_lock_id("example-staging-key")

    assert -(2**63) <= lock_id < 2**63


@pytest.mark.parametrize(
    "invalid_key",
    [
        "",
        " ",
        "\t",
    ],
)
def test_staging_lock_id_rejects_empty_keys(invalid_key: str) -> None:
    with pytest.raises(ValueError):
        staging_lock_id(invalid_key)


def test_staging_lock_id_rejects_non_string_key() -> None:
    with pytest.raises(ValueError):
        staging_lock_id(None)  # type: ignore[arg-type]
