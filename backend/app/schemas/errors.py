from pydantic import BaseModel, ConfigDict, Field


class ErrorDetail(BaseModel):
    """A structured detail associated with an API error."""

    model_config = ConfigDict(extra="forbid")

    field: str = Field(
        min_length=1,
        description="The field or location associated with the error.",
    )
    message: str = Field(
        min_length=1,
        description="A safe explanation of the validation or processing issue.",
    )


class ErrorBody(BaseModel):
    """Standardized API error information."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(
        min_length=1,
        description="Stable machine-readable error identifier.",
        examples=["validation_error", "resource_not_found"],
    )
    message: str = Field(
        min_length=1,
        description="Human-readable error description.",
    )
    request_id: str | None = Field(
        default=None,
        description="Correlation ID for tracing the originating request.",
    )
    details: list[ErrorDetail] | None = Field(
        default=None,
        description="Optional structured error details.",
    )


class ErrorResponse(BaseModel):
    """Standard API error response envelope."""

    model_config = ConfigDict(extra="forbid")

    error: ErrorBody
