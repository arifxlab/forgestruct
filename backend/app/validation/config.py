from __future__ import annotations

import re
import stat
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from backend.app.validation.policy import ValidationLimits


class ValidationBrokerSettings(BaseSettings):
    """Credential-minimal configuration consumed only by the broker process."""

    model_config = SettingsConfigDict(
        env_prefix="VALIDATION_",
        case_sensitive=False,
        extra="ignore",
        validate_default=True,
    )

    broker_token_file: Path | None = None
    broker_token: SecretStr | None = None
    executor_image: str
    docker_host: str = "unix:///var/run/docker.sock"
    staging_directory: Path = Path("/tmp/validation-broker")
    max_request_bytes: int = Field(default=17_500_000, gt=0, le=20_000_000)
    max_upload_seconds: float = Field(default=30.0, gt=0.0, le=60.0, allow_inf_nan=False)
    max_files: int = Field(default=256, gt=0, le=256)
    max_file_bytes: int = Field(default=4_194_304, gt=0, le=4_194_304)
    max_source_bytes: int = Field(default=16_777_216, gt=0, le=16_777_216)
    max_manifest_bytes: int = Field(default=262_144, gt=0, le=262_144)
    max_output_bytes: int = Field(default=65_536, gt=0, le=65_536)
    max_execution_seconds: int = Field(default=60, gt=0, le=120)
    cleanup_grace_seconds: int = Field(default=5, gt=0, le=15)
    max_concurrent_executions: int = Field(default=2, gt=0, le=4)
    memory_limit_bytes: int = Field(default=268_435_456, gt=0, le=536_870_912)
    cpu_limit: float = Field(default=0.5, gt=0.0, le=1.0, allow_inf_nan=False)
    pids_limit: int = Field(default=64, gt=0, le=128)
    scratch_limit_bytes: int = Field(default=16_777_216, gt=0, le=33_554_432)

    @field_validator("broker_token", mode="before")
    @classmethod
    def load_broker_token_file(cls, value: object, info: ValidationInfo) -> object:
        if isinstance(value, SecretStr):
            value = value.get_secret_value()
        if isinstance(value, str) and value.strip():
            return value
        token_file = info.data.get("broker_token_file")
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

    @field_validator("broker_token")
    @classmethod
    def validate_broker_token(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        token = value.get_secret_value()
        if re.fullmatch(r"[A-Za-z0-9_-]{43,128}", token) is None:
            raise ValueError("VALIDATION_BROKER_TOKEN must be a high-entropy URL-safe token.")
        return value

    @field_validator("broker_token_file", mode="before")
    @classmethod
    def empty_broker_token_file_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("executor_image")
    @classmethod
    def validate_executor_image_digest(cls, value: str) -> str:
        value = value.strip()
        if re.fullmatch(r"sha256:[a-f0-9]{64}", value) is None:
            raise ValueError("VALIDATION_EXECUTOR_IMAGE must be a local SHA-256 image ID.")
        return value

    @field_validator("docker_host")
    @classmethod
    def validate_docker_host(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.scheme != "unix" or not parsed.path.startswith("/") or parsed.netloc:
            raise ValueError("VALIDATION_DOCKER_HOST must use a local Unix socket.")
        return value

    @field_validator("staging_directory")
    @classmethod
    def validate_staging_directory(cls, value: Path) -> Path:
        if not value.is_absolute():
            raise ValueError("VALIDATION_STAGING_DIRECTORY must be absolute.")
        return value

    @model_validator(mode="after")
    def validate_staging_capacity(self) -> ValidationBrokerSettings:
        if self.broker_token is None:
            raise ValueError("VALIDATION_BROKER_TOKEN or VALIDATION_BROKER_TOKEN_FILE is required.")
        if self.max_request_bytes < self.max_source_bytes + self.max_manifest_bytes:
            raise ValueError("Request limit must cover bounded source and manifest bytes.")
        return self

    @property
    def limits(self) -> ValidationLimits:
        return ValidationLimits(
            max_request_bytes=self.max_request_bytes,
            max_files=self.max_files,
            max_file_bytes=self.max_file_bytes,
            max_source_bytes=self.max_source_bytes,
            max_manifest_bytes=self.max_manifest_bytes,
            max_output_bytes=self.max_output_bytes,
        )


@lru_cache(maxsize=1)
def get_validation_broker_settings() -> ValidationBrokerSettings:
    return ValidationBrokerSettings()
