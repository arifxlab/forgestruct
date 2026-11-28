# ForgeStruct — Product Definition

**Document:** Product Definition
**Version:** 0.1
**Status:** Proposed
**Last Updated:** 2026-11-28

---

## 1. Product Overview

ForgeStruct is a Universal File Intelligence and Transformation Platform designed to understand, organize, analyze, and transform digital assets.

The platform accepts individual files, multiple files, directories, and supported project structures.

It uses deterministic processing, specialized format adapters, structural analysis, optional AI capabilities, and verification workflows to produce useful and maintainable results.

ForgeStruct is not simply a file converter. It aims to understand the structure and relationships of supported digital assets before recommending or executing transformations.

## 2. Product Mission

Turn complicated, unstructured, or poorly organized digital work into understandable, structured, maintainable, and useful outputs.

## 3. Product Vision

Build a reliable platform that makes complex digital information easier to understand, manage, improve, and reuse.

ForgeStruct should provide a consistent intelligence and transformation experience across supported file formats and execution environments.

## 4. Target Users

### 4.1 Software Engineers

Users who need to inspect, understand, refactor, organize, or transform source code and software projects.

### 4.2 Researchers and Students

Users who work with research documents, datasets, reports, and collections of digital resources.

### 4.3 Data Professionals

Users who need to inspect, analyze, organize, and transform structured or semi-structured data.

### 4.4 Business Professionals

Users who work with documents, spreadsheets, presentations, and business information.

### 4.5 General Digital Workspace Users

Users who need help understanding and organizing supported collections of digital files.

These groups represent intended audiences, not a claim that all their workflows are already supported.

## 5. Supported Input Categories

ForgeStruct will introduce support incrementally.

### 5.1 Code and Software Projects

Potential formats and technologies:

- Python
- Java
- JavaScript
- TypeScript
- PHP
- SQL
- HTML
- CSS
- JSON
- YAML
- TOML

Potential capabilities include syntax-aware analysis, project structure inspection, dependency discovery, and safe code transformations.

### 5.2 Documents

Potential formats:

- PDF
- DOCX
- TXT
- Markdown
- PPTX

Potential capabilities include content extraction, document structure analysis, organization, and format conversion.

### 5.3 Structured Data

Potential formats:

- CSV
- XLSX
- JSON
- JSONL
- Parquet
- XML

Potential capabilities include schema discovery, data profiling, quality analysis, and structured transformation.

### 5.4 Media

Potential formats:

- PNG
- JPEG
- WebP
- SVG
- MP3
- WAV
- MP4

Potential capabilities include metadata extraction, format identification, and supported media analysis.

Media support will be evaluated separately for each format and operation.

### 5.5 Archives

Potential formats:

- ZIP
- TAR
- GZIP
- 7Z

Potential capabilities include archive inspection, inventory generation, and controlled extraction.

Archive processing must enforce resource limits and defend against path traversal and decompression bombs.

## 6. Core Product Lifecycle

ForgeStruct follows a structured processing lifecycle.

1. Input acquisition.
2. File identification.
3. Metadata collection.
4. Content extraction.
5. Structural analysis.
6. Relationship discovery.
7. Opportunity identification.
8. Transformation planning.
9. User approval where required.
10. Transformation execution.
11. Result verification.
12. Reporting and delivery.

Not every operation requires every stage.

The engine should select appropriate processing stages according to the input type and requested operation.

## 7. Product Interfaces

### 7.1 Desktop Application

Initial platform: Windows.

Technology: Tauri 2 and React.

Responsibilities:

- Local file and folder access.
- Local processing workflows.
- User-controlled cloud integration.
- Results inspection and export.
- Optional local AI integration.

Future platforms:

- macOS.
- Linux.

### 7.2 Web Application

Technology: React and TypeScript.

Responsibilities:

- Browser-based workspace.
- File uploads.
- Project organization.
- Processing workflow management.
- Results inspection.
- Generated artifact downloads.

### 7.3 Shared Backend

Technology: Python and FastAPI.

Responsibilities:

- Application APIs.
- Project and file management.
- Job orchestration.
- Workflow management.
- Permissions.
- Processing coordination.
- Reporting.

### 7.4 Processing Runtimes

ForgeStruct will eventually support two execution environments.

**Local runtime:**

Processes supported files on the user's machine.

**Cloud runtime:**

Processes uploaded files in isolated backend environments.

Both runtimes must follow shared engine contracts and verification standards.

## 8. AI Philosophy

AI is an optional intelligence enhancement, not a mandatory processing dependency.

ForgeStruct must distinguish between:

- Deterministic results.
- Heuristic findings.
- AI-generated interpretations.
- Unverified recommendations.

AI providers may include:

- OpenAI.
- Anthropic.
- Local models.

Provider integration must use an abstraction layer.

Users should have visibility and control over whether file contents are transmitted to external AI services.

Sensitive processing should not silently invoke cloud providers.

## 9. Human Approval

ForgeStruct must distinguish between analysis and execution.

Examples:

- Identifying duplicate files can be automated.
- Recommending a folder reorganization can be automated.
- Applying a potentially destructive reorganization requires explicit approval.
- Suggesting code changes does not automatically authorize applying them.
- Deleting or overwriting user data requires explicit authorization.

Users must be able to inspect planned changes before consequential transformations are executed.

## 10. Verification Philosophy

Every supported transformation should define appropriate verification criteria.

Examples:

- File existence and readability.
- Expected output format.
- Structural validity.
- Preservation of required content.
- Data integrity.
- Code syntax validity.
- Formula or reference preservation where applicable.

A successful process exit code alone does not establish that a transformation is correct.

ForgeStruct must communicate verification failures and uncertainty honestly.

## 11. Product Boundaries

ForgeStruct will not claim universal compatibility with every digital file format.

Support will depend on:

- Explicit adapter implementation.
- Tested format coverage.
- Defined operation capabilities.
- Resource constraints.
- Available validation mechanisms.

Unsupported or uncertain operations must be identified clearly.

ForgeStruct is not intended to:

- Execute arbitrary uploaded files.
- Replace every specialized professional editing application.
- Guarantee perfect AI-generated transformations.
- Modify user files without appropriate authorization.
- Send sensitive content to cloud AI without user consent.

## 12. Product Differentiation

The intended product differentiation comes from combining:

1. Format-specific intelligence.
2. Cross-file relationship discovery.
3. Structured transformation planning.
4. Local and cloud processing.
5. Optional provider-independent AI.
6. Verifiable transformation results.
7. Consistent workflows across file categories.

These are product objectives that must be demonstrated through implementation and testing.

## 13. Initial Product Priorities

The first product milestones will focus on:

1. Reliable repository and development infrastructure.
2. Backend application foundation.
3. File registration and metadata.
4. File identification.
5. Storage abstractions.
6. Adapter contracts.
7. Initial document and code processing.
8. Analysis and transformation workflows.

Advanced AI capabilities and broad media support will follow only when the foundational architecture is stable.

## 14. Product Success Criteria

ForgeStruct should progressively demonstrate:

- Reliable identification of supported formats.
- Accurate extraction for supported operations.
- Clear separation between adapters and core orchestration.
- Predictable transformation behavior.
- Preservation of original data.
- Meaningful verification results.
- Transparent AI usage.
- Secure processing of untrusted files.
- Reproducible local development.
- Consistent desktop and web processing contracts.

## 15. Product Status

Version 0.1 defines the proposed product direction and boundaries.

It does not represent completed functionality.

All capabilities must be tracked against implemented features, supported formats, test coverage, and documented limitations.
