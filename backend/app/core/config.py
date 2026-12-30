import re
import stat
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_STORAGE_PROJECT_QUOTA_BYTES = 10737418240
DEFAULT_STORAGE_TOTAL_QUOTA_BYTES = 1099511627776
DEFAULT_STAGING_TOTAL_QUOTA_BYTES = 2147483648
DEFAULT_BATCH_MAX_FILES = 1000
DEFAULT_BATCH_MAX_TOTAL_BYTES = 5368709120


class Settings(BaseSettings):
    """Centralized, validated application configuration."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        # Compose and setup tools share the environment file, so unknown names are expected.
        extra="ignore",
        # A validation error must not print environment values, which can include secrets.
        hide_input_in_errors=True,
        validate_default=True,
    )

    # Application
    app_name: str = "ForgeStruct"
    app_env: Literal["development", "testing", "staging", "production"] = "development"
    app_debug: bool = False
    app_log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    # API
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    api_max_request_body_bytes: int = Field(default=1048576, gt=0, le=16777216)
    api_max_concurrent_uploads: int = Field(default=6, ge=1, le=64)
    api_max_concurrent_uploads_per_user: int = Field(default=3, ge=1, le=64)
    api_max_concurrent_downloads: int = Field(default=12, ge=1, le=256)
    api_max_concurrent_downloads_per_user: int = Field(default=3, ge=1, le=256)
    # A request body that stalls, or stays slower than this after the grace time, is refused.
    api_body_idle_timeout_seconds: float = Field(default=30.0, gt=0, le=600, allow_inf_nan=False)
    api_body_grace_seconds: float = Field(default=30.0, gt=0, le=600, allow_inf_nan=False)
    api_body_min_bytes_per_second: int = Field(default=8192, ge=1, le=104857600)
    # Requests per minute, for each signed-in user or, without a valid token, each source address.
    api_rate_limit_read_per_minute: int = Field(default=1200, gt=0, le=1000000)
    api_rate_limit_write_per_minute: int = Field(default=300, gt=0, le=1000000)
    api_rate_limit_upload_per_minute: int = Field(default=600, gt=0, le=1000000)
    api_rate_limit_anonymous_per_minute: int = Field(default=300, gt=0, le=1000000)
    api_rate_limit_process_count: int = Field(default=1, gt=0, le=1000)
    allowed_hosts: str = "*"

    # PostgreSQL
    postgres_db: str = "forgestruct"
    postgres_user: str = "forgestruct"
    postgres_password: SecretStr
    database_url: SecretStr

    # Redis
    redis_url: SecretStr
    celery_broker_url: SecretStr
    celery_result_backend: SecretStr

    # Background processing
    # Redis/Celery will accelerate scheduling but PostgreSQL remains the
    # source of truth for durable background operations.
    registration_worker_lease_seconds: int = Field(default=120, gt=0)
    registration_worker_lease_renewal_seconds: int = Field(default=30, gt=0)
    registration_worker_max_attempts: int = Field(default=8, gt=0)
    registration_staging_cleanup_retry_seconds: int = Field(default=300, gt=0)

    # An upload that no registration owns after this time was interrupted.
    registration_abandoned_upload_seconds: int = Field(default=3600, ge=300, le=604800)

    registration_retry_initial_delay_seconds: int = Field(default=5, gt=0)
    registration_retry_backoff_multiplier: float = Field(
        default=2.0,
        ge=1.0,
        allow_inf_nan=False,
    )
    registration_retry_max_delay_seconds: int = Field(default=900, gt=0)
    registration_retry_jitter_ratio: float = Field(default=0.2, ge=0.0, le=1.0)

    processing_worker_lease_seconds: int = Field(default=120, gt=0)
    processing_worker_lease_renewal_seconds: int = Field(default=30, gt=0)
    processing_worker_max_attempts: int = Field(default=8, gt=0)
    processing_worker_poll_interval_seconds: int = Field(default=2, gt=0)
    worker_heartbeat_interval_seconds: int = Field(default=10, gt=0, le=300)
    worker_stale_after_seconds: int = Field(default=45, gt=0, le=3600)
    processing_retry_initial_delay_seconds: int = Field(default=5, gt=0)
    processing_retry_backoff_multiplier: float = Field(
        default=2.0,
        ge=1.0,
        allow_inf_nan=False,
    )
    processing_retry_max_delay_seconds: int = Field(default=900, gt=0)
    processing_retry_jitter_ratio: float = Field(default=0.2, ge=0.0, le=1.0)

    # PDF processing safety
    processing_pdf_max_input_bytes: int = Field(default=104857600, gt=0)
    processing_pdf_max_pages: int = Field(default=1000, gt=0)
    processing_pdf_max_output_bytes: int = Field(default=20971520, gt=0)
    processing_pdf_max_memory_bytes: int = Field(default=536870912, gt=0)
    processing_pdf_cpu_limit_seconds: int = Field(default=60, gt=0, le=600)
    processing_pdf_timeout_seconds: float = Field(
        default=120.0,
        gt=0.0,
        allow_inf_nan=False,
    )
    processing_pdf_shutdown_drain_seconds: float = Field(
        default=5.0,
        ge=0.0,
        allow_inf_nan=False,
    )

    # DOCX processing safety
    processing_docx_max_input_bytes: int = Field(default=104857600, gt=0)
    processing_docx_max_archive_entries: int = Field(default=4096, gt=0)
    processing_docx_max_archive_uncompressed_bytes: int = Field(default=134217728, gt=0)
    processing_docx_max_output_bytes: int = Field(default=20971520, gt=0)
    processing_docx_max_blocks: int = Field(default=100000, gt=0)
    processing_docx_max_table_cells: int = Field(default=100000, gt=0)
    processing_docx_max_memory_bytes: int = Field(default=536870912, gt=0)
    processing_docx_cpu_limit_seconds: int = Field(default=60, gt=0, le=600)
    processing_docx_timeout_seconds: float = Field(
        default=120.0,
        gt=0.0,
        allow_inf_nan=False,
    )

    # XLSX processing safety
    processing_xlsx_max_input_bytes: int = Field(default=104857600, gt=0, le=536870912)
    processing_xlsx_max_archive_entries: int = Field(default=4096, gt=0)
    processing_xlsx_max_archive_uncompressed_bytes: int = Field(default=134217728, gt=0)
    processing_xlsx_max_archive_member_bytes: int = Field(default=67108864, gt=0, le=134217728)
    processing_xlsx_max_worksheets: int = Field(default=256, gt=0, le=256)
    processing_xlsx_max_cells: int = Field(default=100000, gt=0, le=100000)
    processing_xlsx_max_output_bytes: int = Field(default=20971520, gt=0)
    processing_xlsx_max_shared_strings_bytes: int = Field(default=20971520, gt=0)
    processing_xlsx_max_shared_strings: int = Field(default=100000, gt=0, le=100000)
    processing_xlsx_max_styles: int = Field(default=10000, gt=0, le=10000)
    processing_xlsx_max_defined_names: int = Field(default=10000, gt=0, le=10000)
    processing_xlsx_max_cell_content_bytes: int = Field(default=1048576, gt=0)
    processing_xlsx_max_xml_depth: int = Field(default=128, gt=0, le=512)
    processing_xlsx_max_row: int = Field(default=100000, gt=0, le=1048576)
    processing_xlsx_max_column: int = Field(default=16384, gt=0, le=16384)
    processing_xlsx_max_memory_bytes: int = Field(default=536870912, gt=0)
    processing_xlsx_cpu_limit_seconds: int = Field(default=60, gt=0, le=600)
    processing_xlsx_timeout_seconds: float = Field(
        default=120.0,
        gt=0.0,
        allow_inf_nan=False,
    )

    # CSV processing safety
    processing_csv_max_input_bytes: int = Field(default=104857600, gt=0, le=536870912)
    processing_csv_max_rows: int = Field(default=100000, gt=0, le=1000000)
    processing_csv_max_columns: int = Field(default=10000, gt=0, le=100000)
    processing_csv_max_cells: int = Field(default=1000000, gt=0, le=10000000)
    processing_csv_max_cell_bytes: int = Field(default=1048576, gt=0, le=16777216)
    processing_csv_max_output_bytes: int = Field(default=20971520, gt=0, le=104857600)
    processing_csv_max_memory_bytes: int = Field(default=536870912, gt=0, le=2147483648)
    processing_csv_cpu_limit_seconds: int = Field(default=60, gt=0, le=600)
    processing_csv_timeout_seconds: float = Field(
        default=120.0,
        gt=0.0,
        le=600.0,
        allow_inf_nan=False,
    )

    # Deterministic transformation process isolation
    processing_transformation_max_input_bytes: int = Field(
        default=134217728,
        gt=0,
        le=536870912,
    )
    processing_transformation_max_output_bytes: int = Field(
        default=20971520,
        gt=0,
        le=268435456,
    )
    processing_transformation_max_memory_bytes: int = Field(
        default=536870912,
        gt=0,
        le=2147483648,
    )
    processing_transformation_cpu_limit_seconds: int = Field(default=60, gt=0, le=600)
    processing_transformation_timeout_seconds: float = Field(
        default=120.0,
        gt=0.0,
        le=600.0,
        allow_inf_nan=False,
    )

    # Plain-text processing safety
    processing_txt_max_input_bytes: int = Field(default=20971520, gt=0, le=104857600)
    processing_txt_max_output_bytes: int = Field(default=20971520, gt=0, le=104857600)
    processing_txt_max_lines: int = Field(default=100000, gt=0, le=1000000)
    processing_txt_max_memory_bytes: int = Field(default=536870912, gt=0, le=2147483648)
    processing_txt_cpu_limit_seconds: int = Field(default=60, gt=0, le=600)
    processing_txt_timeout_seconds: float = Field(
        default=60.0,
        gt=0.0,
        le=600.0,
        allow_inf_nan=False,
    )

    # Health probes
    health_check_timeout_seconds: float = Field(
        default=5.0,
        gt=0.0,
        le=10.0,
        allow_inf_nan=False,
    )

    # Storage
    storage_backend: Literal["local", "s3"] = "local"
    storage_local_path: str = "./data/storage"
    staging_local_path: str = "./data/staging"
    max_upload_size_bytes: int = Field(default=104857600, gt=0)
    storage_project_quota_bytes: int = Field(
        default=DEFAULT_STORAGE_PROJECT_QUOTA_BYTES,
        gt=0,
        le=1099511627776,
    )
    storage_total_quota_bytes: int = Field(
        default=DEFAULT_STORAGE_TOTAL_QUOTA_BYTES,
        gt=0,
        le=1125899906842624,
    )
    staging_total_quota_bytes: int = Field(
        default=DEFAULT_STAGING_TOTAL_QUOTA_BYTES,
        gt=0,
        le=1099511627776,
    )

    # Free space that no upload or stored result may use, on each volume and in /tmp
    storage_min_free_bytes: int = Field(default=1073741824, gt=0, le=1125899906842624)
    temporary_min_free_bytes: int = Field(default=16777216, gt=0, le=1099511627776)

    # Multi-file and directory acquisition
    batch_max_files: int = Field(default=DEFAULT_BATCH_MAX_FILES, gt=0, le=10000)
    batch_max_total_bytes: int = Field(
        default=DEFAULT_BATCH_MAX_TOTAL_BYTES, gt=0, le=1125899906842624
    )

    # Malware scanning before publication
    malware_scanner: Literal["disabled", "clamd"] = "disabled"
    clamd_host: str = "127.0.0.1"
    clamd_port: int = Field(default=3310, ge=1, le=65535)
    malware_scan_timeout_seconds: float = Field(
        default=180.0, gt=0.0, le=3600.0, allow_inf_nan=False
    )
    malware_scan_max_bytes: int = Field(default=104857600, gt=0, le=2147483647)
    malware_scan_retry_delay_seconds: int = Field(default=30, gt=0, le=3600)
    quarantine_retention_days: int = Field(default=30, gt=0, le=3650)

    # Software project inventory safety
    project_inventory_max_archive_compressed_bytes: int = Field(default=104857600, gt=0)
    project_inventory_max_archive_uncompressed_bytes: int = Field(default=536870912, gt=0)
    project_inventory_max_archive_entries: int = Field(default=20000, gt=0)
    project_inventory_max_files: int = Field(default=10000, gt=0)
    project_inventory_max_file_bytes: int = Field(default=67108864, gt=0)
    project_inventory_max_single_file_bytes: int = Field(default=104857600, gt=0)
    project_inventory_max_nesting_depth: int = Field(default=64, gt=0, le=256)

    # Reconstruction source-set inventory safety
    reconstruction_inventory_max_sources: int = Field(default=100, gt=0, le=1000)
    reconstruction_inventory_max_files: int = Field(default=20000, gt=0)
    reconstruction_inventory_max_total_input_bytes: int = Field(default=1073741824, gt=0)
    reconstruction_inventory_max_total_expanded_bytes: int = Field(default=1073741824, gt=0)
    reconstruction_inventory_max_generation_content_bytes: int = Field(
        default=268435456,
        gt=0,
        le=1073741824,
    )
    reconstruction_inventory_max_path_depth: int = Field(default=64, gt=0, le=256)
    reconstruction_inventory_max_parser_file_bytes: int = Field(default=262144, gt=0)
    reconstruction_inventory_max_parser_total_bytes: int = Field(default=1048576, gt=0)
    reconstruction_inventory_max_references: int = Field(default=5000, gt=0)
    reconstruction_inventory_max_dependency_declarations: int = Field(default=5000, gt=0)
    reconstruction_inventory_timeout_seconds: float = Field(
        default=300.0,
        gt=0.0,
        le=3600.0,
        allow_inf_nan=False,
    )

    # Isolated reconstruction validation broker
    validation_broker_url: str | None = None
    validation_broker_token_file: Path | None = None
    validation_broker_token: SecretStr | None = None
    validation_broker_timeout_seconds: float = Field(
        default=90.0,
        gt=0.0,
        le=180.0,
        allow_inf_nan=False,
    )
    validation_broker_max_request_bytes: int = Field(default=17_500_000, gt=0, le=20_000_000)
    validation_max_files: int = Field(default=256, gt=0, le=256)
    validation_max_file_bytes: int = Field(default=4_194_304, gt=0, le=4_194_304)
    validation_max_source_bytes: int = Field(default=16_777_216, gt=0, le=16_777_216)
    validation_max_manifest_bytes: int = Field(default=262_144, gt=0, le=262_144)
    validation_max_response_bytes: int = Field(default=65_536, gt=0, le=65_536)

    # Optional AI analysis
    ai_provider: Literal["none", "gemini", "mock"] = "none"
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.8-flash"
    ai_request_timeout_seconds: float = Field(default=45.0, gt=0.0, le=300.0)
    ai_max_concurrent_requests: int = Field(default=1, gt=0, le=16)
    ai_max_input_bytes: int = Field(default=32768, gt=0, le=1048576)
    ai_max_file_excerpt_bytes: int = Field(default=8192, gt=0, le=32768)
    ai_max_output_tokens: int = Field(default=2048, gt=0, le=8192)
    ai_max_response_bytes: int = Field(default=65536, gt=0, le=262144)
    ai_max_files_per_analysis: int = Field(default=10, gt=0, le=50)
    ai_max_daily_requests_per_project: int = Field(default=25, gt=0, le=1000)

    # Security
    secret_key: SecretStr
    jwt_signing_key: SecretStr | None = None
    access_token_expire_minutes: int = Field(default=30, gt=0, le=1440)
    auth_token_issuer: str = "forgestruct"
    auth_login_ip_limit_per_minute: int = Field(default=30, gt=0, le=1000)
    auth_login_account_limit_per_minute: int = Field(default=10, gt=0, le=1000)
    auth_login_max_concurrent_verifications: int = Field(default=4, gt=0, le=64)
    auth_login_verification_wait_seconds: float = Field(
        default=1.0,
        gt=0.0,
        le=10.0,
        allow_inf_nan=False,
    )

    @field_validator("jwt_signing_key", mode="before")
    @classmethod
    def empty_jwt_signing_key_is_unset(cls, value: object) -> object:
        return None if value == "" else value

    @field_validator("gemini_api_key", mode="before")
    @classmethod
    def empty_gemini_api_key_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("validation_broker_token", mode="before")
    @classmethod
    def load_validation_broker_token_file(
        cls,
        value: object,
        info: ValidationInfo,
    ) -> object:
        if isinstance(value, SecretStr):
            value = value.get_secret_value()
        if isinstance(value, str) and value.strip():
            return value
        token_file = info.data.get("validation_broker_token_file")
        if isinstance(token_file, str) and not token_file.strip():
            return None
        if token_file is None:
            return None
        token_path = Path(token_file)
        if not token_path.is_absolute():
            raise ValueError("VALIDATION_BROKER_TOKEN_FILE must be absolute.")
        try:
            secret_entries = {entry.name for entry in token_path.parent.iterdir()}
            if secret_entries != {token_path.name}:
                raise ValueError(
                    "VALIDATION_BROKER_TOKEN_FILE directory must contain only this token file."
                )
            token_stat = token_path.lstat()
            if not stat.S_ISREG(token_stat.st_mode) or token_stat.st_size > 4096:
                raise ValueError("VALIDATION_BROKER_TOKEN_FILE must be a small regular file.")
            token = token_path.read_text(encoding="utf-8").strip()
        except OSError as error:
            raise ValueError("VALIDATION_BROKER_TOKEN_FILE cannot be read.") from error
        if not token:
            raise ValueError("VALIDATION_BROKER_TOKEN_FILE cannot be empty.")
        return token

    @field_validator("validation_broker_url")
    @classmethod
    def normalize_validation_broker_url(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return value.strip().rstrip("/")

    @field_validator("validation_broker_token_file", mode="before")
    @classmethod
    def empty_validation_broker_token_file_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("gemini_model")
    @classmethod
    def validate_gemini_model(cls, value: str) -> str:
        value = value.strip()
        if not value or len(value) > 100:
            raise ValueError("GEMINI_MODEL must contain between 1 and 100 characters.")
        return value

    @field_validator("app_name")
    @classmethod
    def validate_app_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("APP_NAME cannot be empty.")
        return value

    @field_validator("allowed_hosts")
    @classmethod
    def validate_allowed_hosts(cls, value: str) -> str:
        hosts = [host.strip() for host in value.split(",") if host.strip()]
        if not hosts:
            raise ValueError("ALLOWED_HOSTS must contain at least one host.")
        return ",".join(hosts)

    @field_validator("storage_local_path")
    @classmethod
    def validate_storage_path(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("STORAGE_LOCAL_PATH cannot be empty.")
        return value

    @field_validator("staging_local_path")
    @classmethod
    def validate_staging_path(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("STAGING_LOCAL_PATH cannot be empty.")
        return value

    @model_validator(mode="after")
    def validate_security_configuration(self) -> "Settings":
        """Reject unsafe configuration and invalid filesystem boundaries."""

        secret_values = {
            "POSTGRES_PASSWORD": self.postgres_password.get_secret_value(),
            "SECRET_KEY": self.secret_key.get_secret_value(),
        }

        for name, value in secret_values.items():
            if not value.strip() or value.startswith("CHANGE_ME"):
                raise ValueError(f"{name} must contain a real secret value.")

        if self.ai_provider == "mock" and self.app_env not in {"development", "testing"}:
            raise ValueError("AI_PROVIDER=mock is only available in development or testing.")

        if self.app_env in {"staging", "production"}:
            if self.app_debug:
                raise ValueError("APP_DEBUG must be disabled in staging and production.")

            secret_key = self.secret_key.get_secret_value()
            postgres_password = self.postgres_password.get_secret_value()
            if len(secret_key) < 32 or secret_key.startswith("local-dev-only-"):
                raise ValueError(
                    "SECRET_KEY must contain at least 32 non-development characters "
                    "in staging and production."
                )

            if self.jwt_signing_key is None:
                raise ValueError("JWT_SIGNING_KEY must be configured in staging and production.")

            jwt_signing_key = self.jwt_signing_key.get_secret_value()
            if len(jwt_signing_key) < 32 or jwt_signing_key.startswith("local-dev-only-"):
                raise ValueError(
                    "JWT_SIGNING_KEY must contain at least 32 non-development characters "
                    "in staging and production."
                )
            if jwt_signing_key == secret_key:
                raise ValueError("JWT_SIGNING_KEY must be distinct from SECRET_KEY.")

            if (
                len(postgres_password) < 32
                or not re.fullmatch(r"[A-Za-z0-9_-]+", postgres_password)
                or postgres_password.startswith("local-dev-only-")
            ):
                raise ValueError(
                    "POSTGRES_PASSWORD must be at least 32 URL-safe characters "
                    "in staging and production."
                )

            database_url = urlsplit(self.database_url.get_secret_value())
            if database_url.scheme != "postgresql+asyncpg":
                raise ValueError("DATABASE_URL must use the postgresql+asyncpg scheme.")

            database_host = database_url.hostname
            if database_host in {None, "localhost", "127.0.0.1", "::1"}:
                raise ValueError("DATABASE_URL must reference a non-local PostgreSQL host.")

            if self.malware_scanner == "disabled":
                raise ValueError("MALWARE_SCANNER must be enabled in staging and production.")

            if self.storage_backend != "local":
                raise ValueError("Production currently supports only the local storage backend.")

            for name, configured_path in (
                ("STORAGE_LOCAL_PATH", self.storage_local_path),
                ("STAGING_LOCAL_PATH", self.staging_local_path),
            ):
                if not Path(configured_path).expanduser().is_absolute():
                    raise ValueError(
                        f"{name} must be an absolute persistent path in staging and production."
                    )

        if self.app_env in {"staging", "production"} and "*" in self.allowed_hosts.split(","):
            raise ValueError("ALLOWED_HOSTS must list explicit hosts in staging and production.")

        if self.jwt_signing_key is not None:
            signing_key = self.jwt_signing_key.get_secret_value()
            if len(signing_key) < 32 or signing_key.startswith("CHANGE_ME"):
                raise ValueError(
                    "JWT_SIGNING_KEY must contain at least 32 non-placeholder characters."
                )

        self.validate_registration_worker_configuration()
        self.validate_processing_worker_configuration()
        self.validate_storage_boundaries()
        self.validate_malware_scanner_configuration()
        self.validate_validation_broker_configuration()

        return self

    def validate_validation_broker_configuration(self) -> None:
        if (
            self.validation_broker_max_request_bytes
            < self.validation_max_source_bytes + self.validation_max_manifest_bytes
        ):
            raise ValueError(
                "VALIDATION_BROKER_MAX_REQUEST_BYTES must cover source and manifest bounds."
            )
        if self.validation_broker_url is None and self.validation_broker_token is None:
            return
        if self.validation_broker_url is None or self.validation_broker_token is None:
            raise ValueError(
                "VALIDATION_BROKER_URL and VALIDATION_BROKER_TOKEN must be configured together."
            )

        broker_url = urlsplit(self.validation_broker_url)
        if (
            broker_url.scheme != "http"
            or broker_url.hostname != "validation-broker"
            or broker_url.path not in {"", "/"}
            or broker_url.username is not None
            or broker_url.password is not None
            or broker_url.query
            or broker_url.fragment
        ):
            raise ValueError("VALIDATION_BROKER_URL must be a private internal HTTP endpoint.")

        token = self.validation_broker_token.get_secret_value()
        if re.fullmatch(r"[A-Za-z0-9_-]{43,128}", token) is None:
            raise ValueError("VALIDATION_BROKER_TOKEN must be a high-entropy URL-safe token.")

    def validate_malware_scanner_configuration(self) -> None:
        """Refuse limits under which an accepted upload could never be scanned."""

        if (
            self.malware_scanner != "disabled"
            and self.max_upload_size_bytes > self.malware_scan_max_bytes
        ):
            raise ValueError("MALWARE_SCAN_MAX_BYTES must be at least MAX_UPLOAD_SIZE_BYTES.")

    def validate_registration_worker_configuration(self) -> None:
        """Ensure worker lease and retry settings are internally consistent."""

        if self.registration_worker_lease_renewal_seconds >= self.registration_worker_lease_seconds:
            raise ValueError(
                "REGISTRATION_WORKER_LEASE_RENEWAL_SECONDS must be "
                "shorter than REGISTRATION_WORKER_LEASE_SECONDS."
            )

        if (
            self.registration_retry_max_delay_seconds
            < self.registration_retry_initial_delay_seconds
        ):
            raise ValueError(
                "REGISTRATION_RETRY_MAX_DELAY_SECONDS must be greater than "
                "or equal to REGISTRATION_RETRY_INITIAL_DELAY_SECONDS."
            )

    def validate_processing_worker_configuration(self) -> None:
        """Ensure processing lease and retry settings are internally consistent."""

        if self.processing_worker_lease_renewal_seconds >= self.processing_worker_lease_seconds:
            raise ValueError(
                "PROCESSING_WORKER_LEASE_RENEWAL_SECONDS must be "
                "shorter than PROCESSING_WORKER_LEASE_SECONDS."
            )

        if self.processing_retry_max_delay_seconds < self.processing_retry_initial_delay_seconds:
            raise ValueError(
                "PROCESSING_RETRY_MAX_DELAY_SECONDS must be greater than "
                "or equal to PROCESSING_RETRY_INITIAL_DELAY_SECONDS."
            )

        if self.worker_stale_after_seconds < self.worker_heartbeat_interval_seconds * 2:
            raise ValueError(
                "WORKER_STALE_AFTER_SECONDS must be at least twice "
                "WORKER_HEARTBEAT_INTERVAL_SECONDS."
            )

    def validate_storage_boundaries(self) -> None:
        """Keep staging and permanent storage in separate directory trees."""

        storage_root = Path(self.storage_local_path).expanduser().resolve()
        staging_root = Path(self.staging_local_path).expanduser().resolve()

        storage_contains_staging = staging_root.is_relative_to(storage_root)
        staging_contains_storage = storage_root.is_relative_to(staging_root)

        if storage_contains_staging or staging_contains_storage:
            raise ValueError(
                "STAGING_LOCAL_PATH and STORAGE_LOCAL_PATH must be separate "
                "directory trees; neither path may contain the other."
            )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached application settings instance."""

    return Settings()
