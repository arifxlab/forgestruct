# ForgeStruct — Adapter Architecture Specification

**Document:** Adapter Architecture Specification
**Version:** 0.1
**Status:** Proposed
**Last Updated:** 2026-11-28

---

## 1. Purpose

This document defines the architecture, responsibilities, interfaces, lifecycle, and quality requirements for format-specific adapters in ForgeStruct.

Adapters allow the platform to support multiple file formats without coupling the core intelligence engine to individual parsing and transformation libraries.

This specification establishes a consistent integration model for future adapters.

## 2. Design Goals

The adapter architecture must:

- Support multiple file formats.
- Isolate format-specific dependencies.
- Provide consistent processing contracts.
- Declare supported capabilities explicitly.
- Allow independent adapter testing.
- Support adapter versioning.
- Handle unsupported and malformed inputs safely.
- Enforce processing resource policies.
- Permit future adapter extensions without destabilizing the engine.

## 3. Core Design Principles

### 3.1 Single Responsibility

An adapter should implement a clearly defined format or format family.

It should not own project management, authentication, job orchestration, or unrelated application workflows.

### 3.2 Explicit Capabilities

An adapter must declare exactly which operations it supports.

Supporting extraction does not imply support for analysis, transformation, or verification.

### 3.3 Stable Contracts

The engine interacts with adapters through shared interfaces and validated data contracts.

Third-party library objects must not leak into core engine contracts.

### 3.4 Dependency Isolation

Format-specific libraries belong in adapter implementations or their dependency boundaries.

The engine should not need to import every supported parser.

### 3.5 Safe Failure

Malformed, unsupported, or resource-intensive inputs must produce structured failures.

An adapter must never silently claim success after incomplete processing.

### 3.6 Deterministic Behavior

Where practical, identical inputs and equivalent configuration should produce equivalent deterministic results.

Nondeterministic or AI-assisted results must be identified accordingly.

## 4. Adapter Responsibilities

An adapter may implement one or more capabilities:

| Capability | Responsibility |
|---|---|
| identify | Recognize a supported format |
| extract | Extract structured content |
| analyze | Inspect format-specific structure |
| transform | Produce modified or converted output |
| verify | Validate generated artifacts |

An adapter must not advertise a capability until its implementation and conformance tests are available.

## 5. Adapter Categories

### 5.1 Code Adapters

Potential formats:

- Python.
- Java.
- JavaScript.
- TypeScript.
- PHP.
- SQL.
- HTML.
- CSS.

Potential capabilities:

- Syntax parsing.
- AST inspection.
- Dependency discovery.
- Structural analysis.
- Safe source transformations.
- Syntax verification.

### 5.2 Document Adapters

Potential formats:

- PDF.
- DOCX.
- TXT.
- Markdown.
- PPTX.

Potential capabilities:

- Text extraction.
- Document structure extraction.
- Metadata inspection.
- Document transformation.
- Output validation.

### 5.3 Data Adapters

Potential formats:

- CSV.
- JSON.
- JSONL.
- XLSX.
- XML.
- Parquet.

Potential capabilities:

- Schema inference.
- Structural inspection.
- Data profiling.
- Type validation.
- Format conversion.
- Data integrity checks.

### 5.4 Media Adapters

Potential formats:

- PNG.
- JPEG.
- WebP.
- SVG.
- WAV.
- MP3.
- MP4.

Potential capabilities:

- Metadata extraction.
- Structural inspection.
- Media validation.
- Format conversion where supported.

### 5.5 Archive Adapters

Potential formats:

- ZIP.
- TAR.
- GZIP.
- 7Z.

Potential capabilities:

- Archive identification.
- Entry inventory.
- Metadata extraction.
- Safe content inspection.
- Controlled extraction.

Archive adapters must enforce strict expansion, nesting, entry-count, and path policies.

## 6. Adapter Package Structure

The initial adapter directory should support logical format families.

Proposed structure:

```text
adapters/
├── __init__.py
├── base/
│   ├── __init__.py
│   ├── interfaces.py
│   ├── capabilities.py
│   ├── context.py
│   └── registry.py
├── code/
│   ├── __init__.py
│   └── python/
│       ├── __init__.py
│       ├── adapter.py
│       └── tests/
├── documents/
│   ├── __init__.py
│   └── pdf/
│       ├── __init__.py
│       ├── adapter.py
│       └── tests/
├── data/
│   ├── __init__.py
│   └── json/
│       ├── __init__.py
│       ├── adapter.py
│       └── tests/
└── archives/
    ├── __init__.py
    └── zip/
        ├── __init__.py
        ├── adapter.py
        └── tests/
```

This is a proposed logical structure. Concrete adapter packages will be introduced when implementation begins.

## 7. Adapter Identity and Metadata

Every adapter must expose stable metadata.

Required fields:

| Field | Description |
|---|---|
| adapter_id | Stable unique identifier |
| name | Human-readable name |
| version | Adapter implementation version |
| supported_formats | Explicit format identifiers |
| capabilities | Supported operations |
| dependencies | Relevant implementation dependencies |
| status | Availability status |

Adapter identifiers must remain stable across compatible releases.

Version changes must follow documented compatibility rules.

## 8. Adapter Capability Model

Capabilities should be represented explicitly rather than inferred from method existence alone.

Initial capability identifiers:

- `identify`
- `extract`
- `analyze`
- `transform`
- `verify`

An adapter may support multiple capabilities.

Example:

```json
{
  "adapter_id": "forgestruct.data.json",
  "name": "JSON Adapter",
  "version": "0.1.0",
  "supported_formats": [
    "application/json"
  ],
  "capabilities": [
    "identify",
    "extract",
    "analyze",
    "transform",
    "verify"
  ],
  "status": "available"
}
```

This is an illustrative contract, not an implemented adapter.

## 9. Core Adapter Interfaces

The initial interface model should use Python protocols or abstract base classes.

The final choice will be recorded in an architectural decision record before implementation.

Conceptual interface:

```python
class FileAdapter(Protocol):
    @property
    def metadata(self) -> AdapterMetadata: ...

    async def identify(
        self,
        context: AdapterContext,
    ) -> IdentificationResult: ...

    async def extract(
        self,
        context: AdapterContext,
    ) -> ExtractionResult: ...

    async def analyze(
        self,
        context: AdapterContext,
        extracted: ExtractionResult,
    ) -> AnalysisResult: ...

    async def transform(
        self,
        context: AdapterContext,
        plan: TransformationPlan,
    ) -> TransformationResult: ...

    async def verify(
        self,
        context: AdapterContext,
        artifact: ArtifactReference,
    ) -> VerificationResult: ...
```

The conceptual interface does not require every adapter to implement every operation.

In the actual implementation, capability-specific protocols should be preferred so adapters implement only the operations they declare.

## 10. Adapter Context

An adapter must receive an explicit execution context.

The context may contain:

- Processing job identifier.
- Input file reference.
- Controlled input access.
- Temporary workspace.
- Processing configuration.
- Resource limits.
- Cancellation signal.
- Correlation identifier.
- Relevant execution permissions.

The context must not expose unrestricted application internals.

Secrets should not be passed to adapters unless strictly necessary.

## 11. Standardized Results

All adapters must return shared result contracts.

### 11.1 Identification Result

Should contain:

- Detected format.
- Detection evidence.
- Confidence or certainty category.
- Supporting metadata.
- Warnings.

### 11.2 Extraction Result

Should contain:

- Extracted representation.
- Source references.
- Extraction metadata.
- Adapter identity.
- Warnings.
- Errors where applicable.

### 11.3 Analysis Result

Should contain:

- Findings.
- Evidence.
- Severity.
- Detection method.
- Confidence where meaningful.
- Suggested actions.

### 11.4 Transformation Result

Should contain:

- Operation identifier.
- Input references.
- Output artifact references.
- Execution status.
- Warnings.
- Errors.
- Relevant execution metadata.

### 11.5 Verification Result

Should contain:

- Artifact reference.
- Verification status.
- Checks executed.
- Failed checks.
- Warnings.
- Verification timestamp.

Result contracts must remain independent of the underlying parsing library.

## 12. Adapter Registry

The registry manages available adapters.

Responsibilities:

- Register adapters.
- Prevent duplicate adapter identifiers.
- Discover supported formats.
- Discover capabilities.
- Resolve appropriate adapters.
- Validate adapter metadata.
- Report unavailable adapters.

### Registry Rules

- Adapter registration must be deterministic.
- Duplicate identifiers must be rejected.
- Unavailable adapters must not be selected.
- Unsupported capabilities must be rejected explicitly.
- Dynamic plugin loading must not be introduced without a separate security design.

Initial registration may be static and application-controlled.

## 13. Adapter Selection

Adapter selection should consider:

1. File classification evidence.
2. Supported format identifiers.
3. Adapter availability.
4. Required processing capability.
5. Adapter compatibility.
6. Security restrictions.
7. Execution environment.

The registry should return an explicit selection result.

Ambiguous format detection must not silently choose an unsafe adapter.

## 14. Error Handling

Adapters must use standardized error categories.

Examples:

- `unsupported_format`
- `invalid_input`
- `malformed_content`
- `resource_limit_exceeded`
- `processing_timeout`
- `dependency_unavailable`
- `operation_not_supported`
- `verification_failed`
- `internal_adapter_error`

Errors should include safe diagnostic context.

They must not expose stack traces, secrets, or sensitive file content to untrusted clients.

Unexpected exceptions must be converted into controlled processing failures at the appropriate boundary.

## 15. Resource and Security Policies

Every adapter must comply with platform resource policies.

Controls include:

- Input size limits.
- Execution timeouts.
- Memory constraints.
- Temporary storage quotas.
- Cancellation handling.
- Archive expansion limits.
- Restricted filesystem access.
- Restricted network access where appropriate.

Adapters must never execute untrusted source code merely to inspect it.

Higher-risk adapters must use an appropriate isolation strategy.

## 16. Adapter Versioning

Adapter versions must follow semantic versioning principles where applicable.

- Major: incompatible contract or behavior changes.
- Minor: backward-compatible capability additions.
- Patch: backward-compatible fixes.

Adapter metadata and execution records must preserve the version used for each processing operation.

## 17. Dependency Management

Dependencies should be introduced deliberately.

Requirements:

- Use maintained libraries.
- Avoid duplicate libraries for equivalent capabilities without justification.
- Keep optional dependencies isolated.
- Lock dependency versions.
- Monitor vulnerabilities.
- Document licenses and relevant constraints.
- Test supported Python versions.

The core engine should not import adapter-specific dependencies directly.

## 18. Adapter Conformance Testing

Every adapter must pass a shared conformance suite.

### Metadata Tests

- Stable identifier exists.
- Version is valid.
- Capabilities are declared.
- Supported formats are explicit.

### Contract Tests

- Input context is validated.
- Results follow shared contracts.
- Unsupported operations fail clearly.
- Errors use standardized categories.

### Reliability Tests

- Malformed files are handled safely.
- Resource limits are respected.
- Cancellation is handled where supported.
- Temporary resources are cleaned up.
- Partial failures are reported accurately.

### Security Tests

- No path traversal.
- No unauthorized filesystem access.
- No unintended code execution.
- No unapproved network access.
- No secret disclosure.

### Regression Tests

Representative fixtures should cover:

- Valid files.
- Empty files.
- Malformed files.
- Large files.
- Boundary conditions.
- Unsupported variants.

## 19. Initial Adapter Implementation Order

Proposed implementation sequence:

| Order | Adapter | Reason |
|---|---|---|
| 1 | Plain Text | Simple baseline extraction |
| 2 | JSON | Structured deterministic processing |
| 3 | CSV | Practical tabular data support |
| 4 | Python | AST-based source inspection |
| 5 | PDF | Common document processing |
| 6 | DOCX | Structured document support |
| 7 | XLSX | Spreadsheet analysis |
| 8 | ZIP | Controlled archive inspection |

The sequence may change based on implementation dependencies and security readiness.

## 20. Future Extension Model

Future extensions may include:

- Third-party adapters.
- Signed adapter packages.
- Adapter compatibility manifests.
- Sandboxed adapter execution.
- Remote adapter execution.
- Adapter capability negotiation.

These features require separate trust, installation, and lifecycle policies.

No arbitrary third-party adapter code should be loaded into the application process by default.

## 21. Adapter Acceptance Criteria

An adapter is considered ready for production integration when:

- Metadata is valid.
- Capabilities are explicit.
- Interfaces follow shared contracts.
- Results are standardized.
- Errors are structured.
- Resource limits are enforced.
- Security requirements are satisfied.
- Conformance tests pass.
- Dependencies are documented.
- Version information is recorded.

## 22. Document Status

**Status:** Proposed adapter contract.

**Implementation status:** Not yet implemented.

The first concrete adapter implementation will validate this specification and may result in refinements to interfaces, contracts, and registry behavior.
