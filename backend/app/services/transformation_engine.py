"""Contracts and registry for deterministic file transformations."""

import hashlib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol


class TransformationFormat(StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    XLSX = "xlsx"
    CSV = "csv"
    JSON = "json"
    HTML = "html"


class TransformationEngineError(ValueError):
    """Base exception for transformation discovery and planning errors."""


class InvalidTransformationFormatError(TransformationEngineError):
    """Raised when a source or target format declaration is invalid."""


class UnsupportedTransformationError(TransformationEngineError):
    """Raised when no registered transformation supports a requested format pair."""


class DuplicateTransformationError(TransformationEngineError):
    """Raised when a transformation identifier is registered more than once."""


class AmbiguousTransformationError(TransformationEngineError):
    """Raised when a format pair maps to multiple transformations without a selection."""


class InvalidTransformationOutputError(TransformationEngineError):
    """Raised when a transformation does not produce bytes as required by the contract."""


def _format(value: TransformationFormat | str) -> TransformationFormat:
    if isinstance(value, TransformationFormat):
        return value
    if not isinstance(value, str):
        raise InvalidTransformationFormatError("Transformation formats must be strings.")
    normalized = value.strip().lower()
    if normalized.startswith("."):
        normalized = normalized[1:]
    try:
        return TransformationFormat(normalized)
    except ValueError:
        raise InvalidTransformationFormatError(
            f"Unsupported transformation format declaration: {value!r}."
        ) from None


@dataclass(frozen=True, slots=True)
class TransformationCapability:
    identifier: str
    source_format: TransformationFormat
    target_format: TransformationFormat
    output_extension: str
    output_media_type: str


@dataclass(frozen=True, slots=True)
class TransformationInput:
    source_format: TransformationFormat | str
    target_format: TransformationFormat | str
    payload: object
    options: Mapping[str, object] = field(default_factory=dict)
    provenance: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class TransformationExecutionResult:
    transformation_id: str
    source_format: TransformationFormat
    target_format: TransformationFormat
    content: bytes
    output_extension: str
    output_media_type: str
    size_bytes: int
    sha256: str
    provenance: Mapping[str, str]


class Transformation(Protocol):
    @property
    def capability(self) -> TransformationCapability: ...

    def execute(self, request: TransformationInput) -> bytes: ...


@dataclass(frozen=True, slots=True)
class TransformationDefinition:
    identifier: str
    source_format: TransformationFormat | str
    target_format: TransformationFormat | str
    output_extension: str
    output_media_type: str
    handler: Callable[[TransformationInput], bytes]

    def __post_init__(self) -> None:
        if not isinstance(self.identifier, str) or not self.identifier.strip():
            raise ValueError("A transformation identifier must not be blank.")
        object.__setattr__(self, "identifier", self.identifier.strip())
        object.__setattr__(self, "source_format", _format(self.source_format))
        object.__setattr__(self, "target_format", _format(self.target_format))
        if (
            not isinstance(self.output_extension, str)
            or not self.output_extension.startswith(".")
            or len(self.output_extension) < 2
            or any(character in self.output_extension for character in "/\\")
        ):
            raise ValueError("A transformation output extension must be a file suffix.")
        if not isinstance(self.output_media_type, str) or not self.output_media_type.strip():
            raise ValueError("A transformation output media type must not be blank.")

    @property
    def capability(self) -> TransformationCapability:
        return TransformationCapability(
            identifier=self.identifier,
            source_format=_format(self.source_format),
            target_format=_format(self.target_format),
            output_extension=self.output_extension,
            output_media_type=self.output_media_type.strip(),
        )

    def execute(self, request: TransformationInput) -> bytes:
        return self.handler(request)


@dataclass(frozen=True, slots=True)
class TransformationPlan:
    transformation: Transformation

    @property
    def capability(self) -> TransformationCapability:
        return self.transformation.capability


class TransformationRegistry:
    """Registers transformations and validates discovery, planning, and execution."""

    def __init__(self, transformations: Iterable[Transformation] = ()) -> None:
        self._transformations: dict[str, Transformation] = {}
        for transformation in transformations:
            self.register(transformation)

    def register(self, transformation: Transformation) -> None:
        identifier = transformation.capability.identifier
        if identifier in self._transformations:
            raise DuplicateTransformationError(
                f"Transformation {identifier!r} is already registered."
            )
        self._transformations[identifier] = transformation

    def capabilities(
        self,
        *,
        source_format: TransformationFormat | str | None = None,
        target_format: TransformationFormat | str | None = None,
    ) -> tuple[TransformationCapability, ...]:
        normalized_source = _format(source_format) if source_format is not None else None
        normalized_target = _format(target_format) if target_format is not None else None
        capabilities = []
        for transformation in self._transformations.values():
            capability = transformation.capability
            if normalized_source is not None and capability.source_format != normalized_source:
                continue
            if normalized_target is not None and capability.target_format != normalized_target:
                continue
            capabilities.append(capability)
        return tuple(capabilities)

    def plan(
        self,
        *,
        source_format: TransformationFormat | str,
        target_format: TransformationFormat | str,
        transformation_id: str | None = None,
    ) -> TransformationPlan:
        normalized_source = _format(source_format)
        normalized_target = _format(target_format)
        if transformation_id is not None:
            transformation = self._transformations.get(transformation_id)
            if transformation is None:
                raise UnsupportedTransformationError(
                    f"Transformation {transformation_id!r} is not registered."
                )
            capability = transformation.capability
            if (
                capability.source_format != normalized_source
                or capability.target_format != normalized_target
            ):
                raise UnsupportedTransformationError(
                    f"Transformation {transformation_id!r} does not support "
                    f"{normalized_source.value} to {normalized_target.value}."
                )
            return TransformationPlan(transformation)

        matches = [
            transformation
            for transformation in self._transformations.values()
            if transformation.capability.source_format == normalized_source
            and transformation.capability.target_format == normalized_target
        ]
        if not matches:
            raise UnsupportedTransformationError(
                f"No transformation supports {normalized_source.value} to "
                f"{normalized_target.value}."
            )
        if len(matches) > 1:
            raise AmbiguousTransformationError(
                f"Multiple transformations support {normalized_source.value} to "
                f"{normalized_target.value}; select a transformation identifier."
            )
        return TransformationPlan(matches[0])

    def execute(
        self,
        plan: TransformationPlan,
        request: TransformationInput,
    ) -> TransformationExecutionResult:
        content = plan.transformation.execute(request)
        return self.result_from_content(plan, request, content)

    def result_from_content(
        self,
        plan: TransformationPlan,
        request: TransformationInput,
        content: bytes,
    ) -> TransformationExecutionResult:
        """Validate transformed bytes and build result metadata in the trusted parent."""

        capability = plan.capability
        source_format = _format(request.source_format)
        target_format = _format(request.target_format)
        if source_format != capability.source_format or target_format != capability.target_format:
            raise InvalidTransformationFormatError(
                "Transformation input formats do not match the execution plan."
            )
        registered = self._transformations.get(capability.identifier)
        if registered is not plan.transformation:
            raise UnsupportedTransformationError(
                "The execution plan does not belong to this transformation registry."
            )

        if not isinstance(content, bytes):
            raise InvalidTransformationOutputError("Transformations must return output bytes.")

        provenance = dict(request.provenance)
        provenance.update(
            {
                "transformation_id": capability.identifier,
                "source_format": source_format.value,
                "target_format": target_format.value,
            }
        )
        return TransformationExecutionResult(
            transformation_id=capability.identifier,
            source_format=source_format,
            target_format=target_format,
            content=content,
            output_extension=capability.output_extension,
            output_media_type=capability.output_media_type,
            size_bytes=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            provenance=provenance,
        )
