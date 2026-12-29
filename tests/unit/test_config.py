import pytest
from backend.app.core.config import Settings
from pydantic import ValidationError


def build_settings(**overrides: object) -> Settings:
    """Create isolated settings without loading the local .env file."""

    values: dict[str, object] = {
        "postgres_password": "test-postgres-password",
        "database_url": "postgresql+asyncpg://test:test@localhost:5432/test",
        "redis_url": "redis://localhost:6379/0",
        "celery_broker_url": "redis://localhost:6379/1",
        "celery_result_backend": "redis://localhost:6379/2",
        "secret_key": "test-secret-key",
    }
    values.update(overrides)

    return Settings(_env_file=None, **values)


def build_production_settings(tmp_path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "app_env": "production",
        "allowed_hosts": "example.com,127.0.0.1",
        "postgres_password": "a" * 40,
        "database_url": (
            "postgresql+asyncpg://forgestruct:" + "a" * 40 + "@postgres:5432/forgestruct"
        ),
        "redis_url": "redis://redis:6379/0",
        "celery_broker_url": "redis://redis:6379/1",
        "celery_result_backend": "redis://redis:6379/2",
        "secret_key": "production-secret-key-" + "s" * 40,
        "jwt_signing_key": "production-jwt-signing-key-" + "j" * 40,
        "storage_local_path": str(tmp_path / "storage"),
        "staging_local_path": str(tmp_path / "staging"),
        "malware_scanner": "clamd",
    }
    values.update(overrides)
    return build_settings(**values)


def test_production_configuration_accepts_explicit_secrets_and_persistent_paths(tmp_path) -> None:
    settings = build_production_settings(tmp_path)

    assert settings.app_env == "production"
    assert settings.jwt_signing_key is not None


def test_production_refuses_to_publish_unscanned_files(tmp_path) -> None:
    with pytest.raises(ValidationError, match="MALWARE_SCANNER must be enabled"):
        build_production_settings(tmp_path, malware_scanner="disabled")


def test_scanner_limit_must_cover_every_accepted_upload() -> None:
    with pytest.raises(ValidationError, match="MALWARE_SCAN_MAX_BYTES"):
        build_settings(malware_scanner="clamd", malware_scan_max_bytes=1000)


def test_production_requires_a_separate_jwt_signing_key(tmp_path) -> None:
    with pytest.raises(ValidationError, match="JWT_SIGNING_KEY must be configured"):
        build_production_settings(tmp_path, jwt_signing_key=None)


def test_production_rejects_debug_mode(tmp_path) -> None:
    with pytest.raises(ValidationError, match="APP_DEBUG must be disabled"):
        build_production_settings(tmp_path, app_debug=True)


def test_production_rejects_wildcard_allowed_hosts(tmp_path) -> None:
    with pytest.raises(ValidationError, match="ALLOWED_HOSTS must list explicit hosts"):
        build_production_settings(tmp_path, allowed_hosts="*")


def test_production_rejects_local_database_fallback(tmp_path) -> None:
    with pytest.raises(ValidationError, match="non-local PostgreSQL host"):
        build_production_settings(
            tmp_path,
            database_url="postgresql+asyncpg://forgestruct:password@localhost:5432/forgestruct",
        )


def test_production_rejects_a_database_url_with_the_wrong_driver(tmp_path) -> None:
    with pytest.raises(ValidationError, match=r"postgresql\+asyncpg scheme"):
        build_production_settings(
            tmp_path,
            database_url="postgresql://forgestruct:password@postgres:5432/forgestruct",
        )


def test_production_requires_distinct_secret_and_jwt_signing_keys(tmp_path) -> None:
    secret = "shared-production-secret-" + "s" * 40
    with pytest.raises(ValidationError, match="must be distinct from SECRET_KEY"):
        build_production_settings(tmp_path, secret_key=secret, jwt_signing_key=secret)


def test_production_requires_absolute_storage_paths(tmp_path) -> None:
    with pytest.raises(ValidationError, match="STORAGE_LOCAL_PATH must be an absolute"):
        build_production_settings(tmp_path, storage_local_path="./data/storage")


def test_production_rejects_development_secrets(tmp_path) -> None:
    with pytest.raises(ValidationError, match="SECRET_KEY must contain at least 32"):
        build_production_settings(tmp_path, secret_key="local-dev-only-secret-key-" + "s" * 40)


def test_default_max_upload_size_is_100_mib() -> None:
    settings = build_settings()

    assert settings.max_upload_size_bytes == 104857600


def test_supports_custom_max_upload_size() -> None:
    settings = build_settings(max_upload_size_bytes=52428800)

    assert settings.max_upload_size_bytes == 52428800


def test_txt_parser_resource_limits_have_bounded_overrides() -> None:
    settings = build_settings()

    assert settings.processing_txt_max_memory_bytes == 536870912
    assert settings.processing_txt_cpu_limit_seconds == 60
    with pytest.raises(ValidationError):
        build_settings(processing_txt_max_memory_bytes=2147483649)
    with pytest.raises(ValidationError):
        build_settings(processing_txt_cpu_limit_seconds=601)
    with pytest.raises(ValidationError):
        build_settings(processing_txt_timeout_seconds=600.1)


def test_csv_parser_resource_limits_have_bounded_overrides() -> None:
    settings = build_settings()

    assert settings.processing_csv_max_memory_bytes == 536870912
    assert settings.processing_csv_cpu_limit_seconds == 60
    with pytest.raises(ValidationError):
        build_settings(processing_csv_max_memory_bytes=2147483649)
    with pytest.raises(ValidationError):
        build_settings(processing_csv_cpu_limit_seconds=601)
    with pytest.raises(ValidationError):
        build_settings(processing_csv_timeout_seconds=600.1)
    with pytest.raises(ValidationError):
        build_settings(processing_csv_max_rows=1000001)


def test_project_storage_quota_has_a_safe_default_and_bounded_override() -> None:
    defaults = build_settings()
    custom = build_settings(storage_project_quota_bytes=52428800)
    custom_total = build_settings(storage_total_quota_bytes=52428800)

    assert defaults.storage_project_quota_bytes == 10737418240
    assert custom.storage_project_quota_bytes == 52428800
    assert defaults.storage_total_quota_bytes == 1099511627776
    assert custom_total.storage_total_quota_bytes == 52428800
    assert defaults.staging_total_quota_bytes == 2147483648
    with pytest.raises(ValidationError):
        build_settings(storage_project_quota_bytes=1099511627777)
    with pytest.raises(ValidationError):
        build_settings(storage_total_quota_bytes=1125899906842625)
    with pytest.raises(ValidationError):
        build_settings(staging_total_quota_bytes=1099511627777)


def test_default_api_request_body_limit_is_one_mib() -> None:
    settings = build_settings()

    assert settings.api_max_request_body_bytes == 1048576


def test_validation_broker_url_and_token_must_be_configured_together() -> None:
    with pytest.raises(ValidationError, match="must be configured together"):
        build_settings(validation_broker_url="http://validation-broker:8081")


def test_validation_broker_endpoint_is_restricted_to_private_compose_service() -> None:
    with pytest.raises(ValidationError, match="private internal HTTP endpoint"):
        build_settings(
            validation_broker_url="http://example.com:8081",
            validation_broker_token="T" * 43,
        )
    settings = build_settings(
        validation_broker_url="http://validation-broker:8081",
        validation_broker_token="T" * 43,
    )
    assert settings.validation_broker_url == "http://validation-broker:8081"


def test_validation_broker_rejects_weak_credentials() -> None:
    with pytest.raises(ValidationError, match="high-entropy"):
        build_settings(
            validation_broker_url="http://validation-broker:8081",
            validation_broker_token="change-me",
        )


def test_validation_broker_token_file_is_loaded_without_an_environment_token(tmp_path) -> None:
    token_file = tmp_path / "broker-token"
    token_file.write_text("T" * 43, encoding="utf-8")

    settings = build_settings(
        validation_broker_url="http://validation-broker:8081",
        validation_broker_token="",
        validation_broker_token_file=token_file,
    )

    assert settings.validation_broker_token is not None
    assert settings.validation_broker_token.get_secret_value() == "T" * 43


def test_validation_broker_token_file_rejects_oversized_and_missing_files(tmp_path) -> None:
    oversized_file = tmp_path / "oversized-token"
    oversized_file.write_text("T" * 4097, encoding="utf-8")
    with pytest.raises(ValidationError, match="small regular file"):
        build_settings(
            validation_broker_url="http://validation-broker:8081",
            validation_broker_token_file=oversized_file,
        )

    with pytest.raises(ValidationError, match="cannot be read"):
        build_settings(
            validation_broker_url="http://validation-broker:8081",
            validation_broker_token_file=tmp_path / "missing" / "missing-token",
        )


def test_empty_validation_token_environment_overrides_are_treated_as_unset() -> None:
    settings = build_settings(
        validation_broker_token="",
        validation_broker_token_file="",
    )
    assert settings.validation_broker_token is None
    assert settings.validation_broker_token_file is None


def test_rejects_unbounded_api_request_body_limit() -> None:
    with pytest.raises(ValidationError):
        build_settings(api_max_request_body_bytes=16777217)


def test_processing_attempt_limit_has_a_single_shared_default() -> None:
    settings = build_settings()

    assert settings.processing_worker_max_attempts == 8


def test_processing_worker_poll_interval_is_configurable() -> None:
    settings = build_settings(processing_worker_poll_interval_seconds=5)

    assert settings.processing_worker_poll_interval_seconds == 5


def test_pdf_shutdown_drain_timeout_is_configurable() -> None:
    settings = build_settings(processing_pdf_shutdown_drain_seconds=0)

    assert settings.processing_pdf_shutdown_drain_seconds == 0


def test_pdf_shutdown_drain_timeout_environment_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROCESSING_PDF_SHUTDOWN_DRAIN_SECONDS", "1.25")

    settings = build_settings()

    assert settings.processing_pdf_shutdown_drain_seconds == 1.25


@pytest.mark.parametrize("value", [1.0, 1.5, 2.0])
def test_accepts_finite_processing_retry_backoff_multiplier(value: float) -> None:
    settings = build_settings(processing_retry_backoff_multiplier=value)

    assert settings.processing_retry_backoff_multiplier == value


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
def test_rejects_non_finite_processing_retry_backoff_multiplier(value: float) -> None:
    with pytest.raises(ValidationError):
        build_settings(processing_retry_backoff_multiplier=value)


def test_rejects_processing_retry_backoff_multiplier_below_one() -> None:
    with pytest.raises(ValidationError):
        build_settings(processing_retry_backoff_multiplier=0.99)


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
def test_rejects_non_finite_registration_retry_backoff_multiplier(value: float) -> None:
    with pytest.raises(ValidationError):
        build_settings(registration_retry_backoff_multiplier=value)


def test_empty_optional_jwt_signing_key_uses_secret_key_fallback() -> None:
    settings = build_settings(jwt_signing_key="")

    assert settings.jwt_signing_key is None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("processing_pdf_max_input_bytes", 0),
        ("processing_pdf_max_pages", 0),
        ("processing_pdf_max_output_bytes", -1),
        ("processing_pdf_timeout_seconds", float("inf")),
        ("processing_pdf_timeout_seconds", float("nan")),
        ("processing_pdf_shutdown_drain_seconds", -1),
        ("processing_pdf_shutdown_drain_seconds", float("inf")),
        ("health_check_timeout_seconds", 0),
        ("health_check_timeout_seconds", float("inf")),
        ("access_token_expire_minutes", 0),
    ],
)
def test_rejects_invalid_sprint_nine_configuration(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        build_settings(**{field: value})


@pytest.mark.parametrize("value", [0, -1])
def test_rejects_non_positive_processing_worker_poll_interval(value: int) -> None:
    with pytest.raises(ValidationError):
        build_settings(processing_worker_poll_interval_seconds=value)


@pytest.mark.parametrize("value", [0, -1])
def test_rejects_non_positive_processing_attempt_limit(value: int) -> None:
    with pytest.raises(ValidationError):
        build_settings(processing_worker_max_attempts=value)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("auth_login_ip_limit_per_minute", 0),
        ("auth_login_account_limit_per_minute", 0),
        ("auth_login_max_concurrent_verifications", 0),
        ("auth_login_verification_wait_seconds", 0),
        ("auth_login_verification_wait_seconds", float("inf")),
        ("auth_login_verification_wait_seconds", float("nan")),
    ],
)
def test_rejects_invalid_login_protection_configuration(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        build_settings(**{field: value})


def test_rejects_processing_retry_cap_below_initial_delay() -> None:
    with pytest.raises(ValidationError, match="PROCESSING_RETRY_MAX_DELAY_SECONDS"):
        build_settings(
            processing_retry_initial_delay_seconds=10,
            processing_retry_max_delay_seconds=5,
        )


@pytest.mark.parametrize("value", [0, -1])
def test_rejects_non_positive_max_upload_size(value: int) -> None:
    with pytest.raises(ValidationError):
        build_settings(max_upload_size_bytes=value)


def test_max_upload_size_can_be_configured_using_environment_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MAX_UPLOAD_SIZE_BYTES", "209715200")

    settings = build_settings()

    assert settings.max_upload_size_bytes == 209715200


def test_default_staging_path_is_separate_from_storage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("STORAGE_LOCAL_PATH", raising=False)
    monkeypatch.delenv("STAGING_LOCAL_PATH", raising=False)
    settings = build_settings()

    assert settings.storage_local_path == "./data/storage"
    assert settings.staging_local_path == "./data/staging"


def test_supports_custom_staging_path(tmp_path) -> None:
    staging_path = tmp_path / "custom-staging"

    settings = build_settings(staging_local_path=str(staging_path))

    assert settings.staging_local_path == str(staging_path)


def test_rejects_empty_staging_path() -> None:
    with pytest.raises(ValidationError, match="STAGING_LOCAL_PATH"):
        build_settings(staging_local_path="   ")


def test_rejects_identical_staging_and_storage_paths(tmp_path) -> None:
    shared_path = tmp_path / "shared"

    with pytest.raises(ValidationError, match="separate directory trees"):
        build_settings(
            storage_local_path=str(shared_path),
            staging_local_path=str(shared_path),
        )


def test_rejects_staging_nested_inside_storage(tmp_path) -> None:
    storage_path = tmp_path / "data" / "storage"
    staging_path = storage_path / "staging"

    with pytest.raises(ValidationError, match="separate directory trees"):
        build_settings(
            storage_local_path=str(storage_path),
            staging_local_path=str(staging_path),
        )


def test_rejects_storage_nested_inside_staging(tmp_path) -> None:
    staging_path = tmp_path / "data" / "staging"
    storage_path = staging_path / "storage"

    with pytest.raises(ValidationError, match="separate directory trees"):
        build_settings(
            storage_local_path=str(storage_path),
            staging_local_path=str(staging_path),
        )


def test_accepts_sibling_staging_and_storage_directories(tmp_path) -> None:
    settings = build_settings(
        storage_local_path=str(tmp_path / "storage"),
        staging_local_path=str(tmp_path / "staging"),
    )

    assert settings.storage_local_path == str(tmp_path / "storage")
    assert settings.staging_local_path == str(tmp_path / "staging")


def test_staging_path_can_be_configured_using_environment_name(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    staging_path = tmp_path / "environment-staging"
    monkeypatch.setenv("STAGING_LOCAL_PATH", str(staging_path))

    settings = build_settings()

    assert settings.staging_local_path == str(staging_path)


def test_registration_worker_defaults() -> None:
    settings = build_settings()

    assert settings.registration_worker_lease_seconds == 120
    assert settings.registration_worker_lease_renewal_seconds == 30
    assert settings.registration_worker_max_attempts == 8
    assert settings.registration_staging_cleanup_retry_seconds == 300


def test_registration_retry_defaults() -> None:
    settings = build_settings()

    assert settings.registration_retry_initial_delay_seconds == 5
    assert settings.registration_retry_backoff_multiplier == 2.0
    assert settings.registration_retry_max_delay_seconds == 900
    assert settings.registration_retry_jitter_ratio == 0.2


def test_supports_custom_registration_worker_settings() -> None:
    settings = build_settings(
        registration_worker_lease_seconds=180,
        registration_worker_lease_renewal_seconds=45,
        registration_worker_max_attempts=5,
    )

    assert settings.registration_worker_lease_seconds == 180
    assert settings.registration_worker_lease_renewal_seconds == 45
    assert settings.registration_worker_max_attempts == 5


def test_rejects_renewal_interval_equal_to_lease_duration() -> None:
    with pytest.raises(ValidationError, match="shorter than"):
        build_settings(
            registration_worker_lease_seconds=30,
            registration_worker_lease_renewal_seconds=30,
        )


def test_rejects_renewal_interval_greater_than_lease_duration() -> None:
    with pytest.raises(ValidationError, match="shorter than"):
        build_settings(
            registration_worker_lease_seconds=30,
            registration_worker_lease_renewal_seconds=45,
        )


@pytest.mark.parametrize(
    "field",
    [
        "registration_worker_lease_seconds",
        "registration_worker_lease_renewal_seconds",
        "registration_worker_max_attempts",
        "registration_staging_cleanup_retry_seconds",
        "registration_retry_initial_delay_seconds",
        "registration_retry_max_delay_seconds",
    ],
)
def test_rejects_non_positive_registration_worker_settings(field: str) -> None:
    with pytest.raises(ValidationError):
        build_settings(**{field: 0})


def test_rejects_retry_maximum_shorter_than_initial_delay() -> None:
    with pytest.raises(ValidationError, match="greater than or equal"):
        build_settings(
            registration_retry_initial_delay_seconds=60,
            registration_retry_max_delay_seconds=30,
        )


@pytest.mark.parametrize("value", [1.0, 2.0, 3.0])
def test_supports_valid_retry_backoff_multiplier(value: float) -> None:
    settings = build_settings(registration_retry_backoff_multiplier=value)

    assert settings.registration_retry_backoff_multiplier == value


@pytest.mark.parametrize("value", [-0.1, 1.1])
def test_rejects_invalid_retry_jitter_ratio(value: float) -> None:
    with pytest.raises(ValidationError):
        build_settings(registration_retry_jitter_ratio=value)


def test_processing_worker_defaults() -> None:
    settings = build_settings()

    assert settings.processing_worker_lease_seconds == 120
    assert settings.processing_worker_lease_renewal_seconds == 30


def test_rejects_processing_renewal_interval_equal_to_lease_duration() -> None:
    with pytest.raises(ValidationError, match="shorter than"):
        build_settings(
            processing_worker_lease_seconds=30,
            processing_worker_lease_renewal_seconds=30,
        )
