# ForgeStruct — Security Architecture and Threat Model

**Document:** Security Architecture and Threat Model
**Version:** 0.1
**Status:** Implemented controls with documented deferred risks
**Last Updated:** 2026-12-25

---

## 1. Purpose

This document defines ForgeStruct's initial security architecture, threat model, security boundaries, and mandatory protection requirements.

ForgeStruct processes user-provided files and may interact with external AI providers. Consequently, the platform must treat uploaded content, extracted text, metadata, archives, and AI-generated output as potentially untrusted.

Security must be enforced throughout acquisition, storage, processing, transformation, and delivery.

## 2. Security Objectives

The platform must protect:

- Confidentiality of user files and project data.
- Integrity of original inputs and generated artifacts.
- Availability of processing services.
- Isolation between users and projects.
- Correct authorization of operations.
- Integrity of processing and verification records.
- Security of local filesystem access.
- Privacy during optional external AI processing.

## 3. Security Principles

### 3.1 Zero Trust for File Content

Never trust a file because of its extension, MIME type, filename, source, or apparent format.

All file content must be validated according to its actual structure and the capabilities of the selected processing adapter.

### 3.2 Least Privilege

Each component should receive only the permissions required for its task.

Workers and adapters should not receive unrestricted access to the host filesystem, credentials, or unrelated project data.

### 3.3 Defense in Depth

Security must not depend on one validation function.

Use multiple controls at acquisition, storage, parsing, execution, transformation, and output delivery.

### 3.4 Secure Defaults

- AI providers are disabled unless configured.
- External transmission requires authorization.
- Original files are preserved.
- Destructive operations require explicit approval.
- Unsupported formats fail safely.
- Resource limits must be enforced.

### 3.5 Fail Securely

Authorization failures, validation errors, and security policy violations must not result in permissive fallback behavior.

### 3.6 Minimize Sensitive Data

Collect, retain, transmit, and log only the information required for the intended operation.

## 4. Threat Model

### 4.1 Assets

| Asset | Security Importance |
|---|---|
| Original files | Confidentiality and integrity |
| Generated artifacts | Integrity and ownership |
| Project records | Isolation and authorization |
| User credentials | Confidentiality |
| API keys | Confidentiality |
| Database | Integrity and availability |
| Storage | Confidentiality and integrity |
| Job queue | Integrity and availability |
| AI requests | Privacy and confidentiality |
| Processing reports | Confidentiality and provenance |
| Local filesystem | User-controlled access |

### 4.2 Threat Actors

Potential threat actors include:

- Malicious file submitters.
- Authenticated users attempting unauthorized access.
- Malicious insiders.
- Compromised third-party dependencies.
- Malicious or compromised AI providers.
- Attackers exploiting vulnerable parsers.
- External attackers targeting public APIs.

### 4.3 Trust Boundaries

1. Browser or desktop client to backend.
2. User input to file validation.
3. Application to storage.
4. Application to database.
5. Application to job queue.
6. Worker to processing adapter.
7. Adapter to operating system resources.
8. Engine to external AI provider.
9. Desktop runtime to local filesystem.
10. Generated artifacts to client downloads.

Every boundary requires appropriate validation, authorization, and isolation.

## 5. Threat Analysis

### 5.1 Malicious File Uploads

**Threat:** An attacker supplies a crafted file that exploits a parser or causes unsafe processing.

**Potential Impact:**
- Remote code execution.
- Application compromise.
- Data disclosure.
- Worker crashes.
- Resource exhaustion.

**Required Controls:**
- Validate actual file content.
- Enforce file size limits.
- Use maintained parsing libraries.
- Avoid executing uploaded content.
- Isolate risky parsers.
- Maintain dependency security checks.
- Reject unsupported or malformed inputs safely.

### 5.2 Path Traversal

**Threat:** A filename or archive entry attempts to access files outside its authorized directory.

Examples include:
- `../`
- Absolute filesystem paths.
- Windows drive-qualified paths.
- UNC paths.
- Symlink-based escapes.

**Potential Impact:**
- Unauthorized file reads.
- File overwrites.
- Credential disclosure.
- Deletion of unrelated data.

**Required Controls:**
- Generate internal storage identifiers.
- Never trust user filenames as storage paths.
- Resolve and validate paths against authorized roots.
- Reject unsafe archive entries.
- Handle symbolic links explicitly.
- Apply platform-specific path validation.

### 5.3 Archive Bombs

**Threat:** A small compressed archive expands into extremely large content or contains deeply nested archives.

**Potential Impact:**
- Disk exhaustion.
- Memory exhaustion.
- CPU exhaustion.
- Worker unavailability.

**Required Controls:**
- Limit compressed input size.
- Limit total expanded size.
- Limit entry count.
- Limit nesting depth.
- Limit extraction duration.
- Detect suspicious compression ratios.
- Enforce storage quotas.
- Avoid unrestricted recursive extraction.

### 5.4 Parser Exploitation

**Threat:** Malformed documents exploit vulnerabilities in native or third-party parsing libraries.

**Potential Impact:**
- Worker compromise.
- Memory corruption.
- Unexpected code execution.
- Data disclosure.

**Required Controls:**
- Use maintained dependencies.
- Run risky parsers in restricted processes or containers.
- Apply CPU, memory, and execution limits.
- Restrict network access where practical.
- Keep parsing dependencies updated.
- Test malformed input behavior.

Process isolation is a security boundary, not merely a performance optimization.

#### XLSX and OOXML package controls

An XLSX file is an untrusted ZIP package. Detection checks the spreadsheet main-part content type and workbook/worksheet relationships, while extraction repeats independent validation of package content types and targets, duplicate entries, unsafe paths, encryption flags, external relationships, entry count, compressed input bytes, declared and observed expanded bytes, XML depth, shared-string size, physical cells, coordinates, individual content, output, and elapsed wait. No relationship to an external resource is followed, and no archive member is extracted to a filesystem path. DOCX, XLSM, XLTX, XLSB, and arbitrary ZIP packages are not treated as supported XLSX.

XLSX formulas are retained as text but never evaluated. A cached result, when present, is only the value stored in the workbook and may be stale; absence is represented explicitly. The parser uses `openpyxl` in read-only mode for workbook metadata/date-system access and streams worksheet XML, but read-only mode still loads shared strings and workbook-level structures. PDF, DOCX, and XLSX parsing runs in bounded child processes; on Linux, the shared Landlock/seccomp sandbox and CPU, address-space, file-size, and descriptor limits are enforced. The child boundary does not create a separate VM/container or certify resistance to kernel/container escapes. TXT and CSV also run in bounded children using the shared sandbox; TXT probes passed PR #31 and CSV probes passed PR #33 main CI run `51809299275`. Production deployment is not certified.

### 5.5 Denial of Service

**Threat:** Repeated or specially crafted requests consume excessive resources.

**Potential Impact:**
- Worker exhaustion.
- Queue backlog.
- Database overload.
- Service unavailability.

**Required Controls:**
- Request rate limits.
- File size limits.
- Processing timeouts.
- Memory limits.
- Worker concurrency controls.
- Per-project quotas.
- Queue monitoring.
- Cancellation and cleanup policies.

**Current implementation:** [`M10_EXIT_CRITERIA.md`](M10_EXIT_CRITERIA.md) lists the implementation and tests of each control: request bodies (1), rate limits (2), concurrent transfers (3), disk space (4), quotas (5), and parser limits (6). These controls protect one deployment from its own clients. They do not absorb traffic that saturates the network or the proxy; that is the task of the ingress.

### 5.6 Cross-Project Data Access

**Threat:** A user accesses another user's files, reports, artifacts, or processing jobs.

**Potential Impact:**
- Confidentiality breach.
- Unauthorized modification.
- Information disclosure.

**Required Controls:**
- Authenticate protected operations.
- Authorize every resource access.
- Enforce project ownership and membership.
- Scope repository queries appropriately.
- Avoid relying on unpredictable identifiers as authorization.
- Test cross-tenant access attempts.

### 5.7 Credential and Secret Exposure

**Threat:** Secrets leak through Git, logs, error responses, environment dumps, or generated reports.

**Potential Impact:**
- Unauthorized API access.
- Database compromise.
- Service impersonation.

**Required Controls:**
- Keep `.env` out of version control.
- Provide safe example configuration only.
- Use environment-specific secret management.
- Redact sensitive values.
- Never return secrets in API responses.
- Rotate exposed credentials.
- Scan commits and repository history where appropriate.

### 5.8 SQL Injection

**Threat:** Untrusted input alters database queries.

**Required Controls:**
- Use parameterized SQL.
- Use SQLAlchemy expression APIs appropriately.
- Avoid unsafe dynamic SQL construction.
- Validate query parameters.
- Apply least-privilege database credentials.

### 5.9 Cross-Site Scripting

**Threat:** Extracted file content, metadata, or AI-generated text contains executable browser content.

**Required Controls:**
- Treat extracted content as untrusted.
- Escape rendered text.
- Sanitize HTML when rich rendering is required.
- Avoid unsafe HTML injection.
- Apply an appropriate Content Security Policy.
- Validate download and preview behavior.

### 5.10 Cross-Site Request Forgery

**Threat:** An authenticated browser session is tricked into issuing unauthorized requests.

**Required Controls:**
- Select authentication architecture deliberately.
- Apply CSRF protections when cookie-based authentication is used.
- Configure secure cookie attributes.
- Validate request origins where appropriate.
- Avoid permissive credentialed CORS configurations.

### 5.11 Server-Side Request Forgery

**Threat:** A file, URL, or processing instruction causes the backend to access internal or restricted network resources.

**Required Controls:**
- Avoid automatic URL fetching.
- Validate outbound destinations.
- Block private and internal network ranges where applicable.
- Restrict worker network access.
- Apply connection and response limits.
- Separate trusted provider endpoints from user-controlled URLs.

### 5.12 Prompt Injection

**Threat:** A document or other input contains instructions designed to manipulate an AI model into ignoring system policies, revealing information, or taking unintended actions.

**Required Controls:**
- Treat file content as data, never trusted instructions.
- Separate system instructions from retrieved content.
- Do not grant models unrestricted tool access.
- Require authorization for consequential actions.
- Validate structured model outputs.
- Apply output verification.
- Prevent AI suggestions from bypassing application authorization.

### 5.13 AI Data Leakage

**Threat:** Sensitive content is sent to an external AI provider without appropriate authorization.

**Required Controls:**
- Keep AI disabled by default.
- Disclose when external processing is required.
- Obtain authorization before transmitting protected content.
- Support local processing alternatives where feasible.
- Minimize transmitted content.
- Avoid logging prompts containing sensitive data.
- Record provider and model provenance without exposing secrets.

### 5.14 Dependency and Supply Chain Attacks

**Threat:** A compromised or vulnerable package introduces malicious behavior.

**Required Controls:**
- Pin and lock dependencies.
- Review important dependencies.
- Monitor vulnerability advisories.
- Use automated dependency scanning.
- Prefer maintained packages.
- Restrict unnecessary dependencies.
- Review updates before production deployment.

## 6. File Processing Security

### 6.1 File Identification

Classification must use multiple signals.

File extensions and MIME declarations are not sufficient proof of file type.

Detection reads a bounded part of the file. It opens only the metadata of an Office package, only when it is stored or deflated, and only up to a fixed size. XML with a document type or entity declaration is refused. A file that carries the marker of one format inside another, such as a program with a PDF header, is reported as the outer format. [`DATA_FLOW.md`](DATA_FLOW.md#6-file-format-detection) lists the rules.

### 6.2 Safe Parsing

Uploaded source code, scripts, macros, documents, and archives must not be executed merely to understand them.

Parsing and execution are separate capabilities.

### 6.3 Temporary Storage

- Use controlled temporary directories.
- Avoid predictable temporary filenames.
- Restrict access.
- Apply cleanup policies.
- Avoid retaining temporary data indefinitely.
- Prevent temporary paths from escaping their authorized root.

### 6.4 Archive Handling

Archive extraction must defend against:

- Path traversal.
- Symlink escapes.
- Duplicate entry names.
- Nested archive recursion.
- Excessive entry counts.
- Excessive expanded sizes.

### 6.5 Output Security

Generated artifacts must be checked before delivery.

Download operations must enforce ownership and authorization.

### 6.6 Upload Security — Current Implementation

The acquisition and registration services implement the initial upload
security boundary.

Current controls include:

- Enforce `MAX_UPLOAD_SIZE_BYTES` incrementally while consuming asynchronous
  upload chunks.
- Do not rely on `Content-Length` as the sole size check.
- Reject non-byte chunks and oversized uploads.
- Remove temporary staging files when the staging context exits, including
  failure paths.
- Calculate SHA-256 incrementally during staging.
- Independently verify the staged file's actual size and SHA-256 digest
  before registration.
- Reject staged paths that are symbolic links or non-regular files.
- Sanitize the original filename to a basename rather than using it as a
  storage path.
- Generate application-controlled storage keys.
- Attempt compensating storage cleanup if database registration fails after
  the object has been stored.

Every physical object has a durable storage record that is written before the
file and closed after its deletion. A crash, retry, or unknown commit outcome
therefore leaves a record that recovery or reconciliation finishes. The storage
reconciliation service deletes only unowned objects after a minimum age, and
reports missing files instead of changing anything.

#### Malware scanning and quarantine

- Every upload is scanned by ClamAV before it is copied to permanent storage.
  The scanner receives the bytes over a private network and mounts no
  ForgeStruct volume. The verdict counts only if the SHA-256 of the bytes that
  were sent equals the registered hash.
- Anything but an exact clean reply is not clean. An unreachable scanner delays
  the file, and an incomplete scan stops it.
- Infected content stays in staging without a file asset, so no download,
  search, or processing path can reach it. A database constraint also refuses
  to complete an infected registration. Only workspace owners, admins, and
  platform operators may rescan or discard it, and nobody can release it
  without a clean scan.
- ForgeStruct's own parsers never open infected content.
- Staging and production refuse to start without a scanner.

Known limits: signature scanning does not detect unknown malware; encrypted
archives and documents cannot be examined and can be reported as clean; files
are not rescanned when signatures change; transformation results are not scanned
themselves; and backups can contain quarantined content until its retention ends.

#### Batches and relative paths

A relative path is a label that is stored and shown, never a storage location.
Absolute paths, `..`, empty components, backslashes, and control characters are
rejected, not corrected. The number of files and total bytes of a batch are
limited under a lock, and each file passes the same checks as a single upload.

#### Audit trail

Retry, rescan, discard, quarantine, and quarantine expiry are recorded with the
user, previous status, and reason in the same transaction as the change.

The upload API authenticates bearer tokens and checks project/workspace write
membership before accepting an upload. Registration polling and file-asset
retrieval apply workspace reader authorization. The upload endpoint streams
into staging and admits a durable registration operation; authorization is
enforced at the API boundary through reusable dependencies.

## 7. Authentication and Authorization

The production architecture must support:

- Authenticated identities.
- Project ownership.
- Project membership.
- Resource-level authorization.
- Operation-level permissions.
- Administrative privileges.

Authorization must be checked at the application boundary and enforced by relevant services.

An API route must never assume that possession of a file or job identifier proves access rights.

### Access Control Status

Authentication, upload, and workspace authorization are implemented for the
currently exposed tenant APIs. This does not constitute a complete production
security certification: future tenant routes must apply reusable authorization
dependencies, and UUIDs are never authorization credentials or proof of
ownership.

Registration validates project state and optional ingestion-batch ownership
within the service layer. These checks do not replace user authentication,
project membership validation, or API-level authorization.

## 8. Desktop Security

The Tauri application must use restrictive security configuration.

Required considerations:

- Minimal filesystem permissions.
- Restricted IPC commands.
- Strict application capabilities.
- No unrestricted shell execution.
- No unnecessary remote navigation.
- Secure inter-process communication.
- Safe handling of local file references.
- Explicit permissions for local processing.

The desktop application must not expose arbitrary filesystem access to untrusted web content.

## 9. Database and Storage Security

### PostgreSQL

- Use dedicated application credentials.
- Apply least privilege.
- Restrict network exposure.
- Use migrations for schema changes.
- Protect backups.
- Enforce tenant and project authorization in application services.

### Redis

- Do not expose Redis publicly.
- Use network isolation.
- Configure authentication where appropriate.
- Avoid storing sensitive file content unnecessarily.
- Treat queued task payloads as potentially sensitive.

### Storage Security — Current Implementation

The local storage adapter currently enforces the following controls:

- Storage keys must be canonical UUIDs.
- Original filenames are metadata only and are never used as storage paths.
- Source files must be regular files and must not be symbolic links.
- Existing storage objects are inspected using `lstat`.
- Symbolic links and non-regular destination objects are rejected.
- Objects are written to temporary files inside the storage root.
- Completed objects are published atomically without overwriting existing
  objects.
- Temporary-file cleanup is attempted after storage operations.
- Persistent temporary-file cleanup failures are logged; a published
  canonical object remains available when cleanup fails.
- Unsupported storage providers fail explicitly rather than silently
  falling back.

The file staging service enforces the configured size limit while streaming
and calculates SHA-256 incrementally. The registration service independently
verifies the staged file's size and digest before persistent storage.

The storage root must be controlled by the application. Protection against
hostile local processes racing filesystem operations remains outside the
current implementation's guarantees.

Section 6.6 describes how database and storage stay consistent. A missing
file is reported for an operator and is not repaired automatically.

## 10. Logging and Auditability

Security-relevant events should be traceable.

Examples:

- Authentication failures.
- Authorization denials.
- File rejection.
- Quarantine events.
- Transformation approval.
- Destructive operation authorization.
- External AI transmission authorization.
- Administrative actions.

Logs must not contain:

- Passwords.
- API keys.
- Authentication tokens.
- Unnecessarily copied file contents.
- Sensitive prompt content.

Operational logs and audit records should have appropriate access and retention policies.

### Where each event is recorded

| Event | Record |
|---|---|
| Failed authentication, denied access, throttled request | Application log: `authentication_failed`, `authorization_denied`, `request_throttled` |
| File rejection, quarantine, rescan, and discard | `registration_events` in PostgreSQL |
| Retry and recovery of processing | `processing_operation_events` in PostgreSQL |
| Membership changes, file and project deletion, AI analysis, new users, workspaces, and platform operators | `security_audit_events` in PostgreSQL |

The three tables are written in the transaction that makes the change. `security_audit_events` refuses updates and deletions by the application, but [not by the owner of the table](M10_EXIT_CRITERIA.md#what-the-audit-trail-protects-against). It holds identifiers and roles but no names, email addresses, or content, and can be read only by platform operators. A transformation has no approval step of its own: requesting one needs write access, and it never changes its source file.

## 11. Security Testing

Security testing must include:

- Malformed file fixtures.
- Path traversal cases.
- Archive expansion tests.
- Resource exhaustion tests.
- Unauthorized project access.
- API input validation.
- Authentication and authorization failures.
- SQL injection regression tests.
- XSS regression tests.
- Prompt injection scenarios.
- Secret scanning.
- Dependency vulnerability scanning.
- Desktop permission tests.

Security checks should be included in CI where practical.

CI runs the regression tests and scans the Python and npm dependencies. It does not scan for secrets, source code vulnerabilities, or container images. GitHub secret scanning is a repository setting, not a CI check, and has not been confirmed independently; see [Security checks in CI](M10_EXIT_CRITERIA.md#security-checks-in-ci). Nobody has carried out a penetration test or a container-escape review; automated tests do not replace them.

## 12. Security Incident Handling

The platform should have a documented response process.

1. Identify and classify the incident.
2. Contain affected components.
3. Preserve relevant evidence.
4. Revoke or rotate compromised credentials.
5. Assess affected data and users.
6. Recover services safely.
7. Document root cause.
8. Implement preventive controls.

## 13. Security Configuration

Security-sensitive settings must be configurable by environment.

Examples:

- Maximum upload size.
- Maximum expanded archive size.
- Processing timeout.
- Worker concurrency.
- Rate limits.
- Allowed storage roots.
- AI provider availability.
- External transmission policy.
- Temporary-file retention.

Production configuration must reject known development placeholders and unsafe defaults.

## 14. Initial Security Priorities

| Priority | Security Control |
|---|---|
| P0 | Input validation and file size limits |
| P0 | Path traversal prevention |
| P0 | Original-file preservation |
| P0 | Project and resource authorization |
| P0 | Secret protection |
| P0 | Processing time and resource limits |
| P1 | Archive extraction protections |
| P1 | Parser isolation |
| P1 | Rate limiting |
| P1 | Structured security auditing |
| P1 | Dependency vulnerability scanning |
| P1 | AI transmission authorization |
| P2 | Advanced sandboxing |
| P2 | Enterprise audit and policy controls |

Priority indicates implementation order, not permission to ignore other threats.

## 15. Security Acceptance Criteria

Before the first production release:

- Untrusted files cannot escape authorized storage boundaries.
- File and archive resource limits are enforced.
- Unsupported formats fail safely.
- Project isolation is tested.
- Original files remain protected.
- Secrets are not committed or logged.
- Destructive transformations require authorization.
- External AI transmission respects privacy controls.
- Risky parsing has an appropriate isolation strategy.
- Dependency scanning is operational.
- Security-relevant events are traceable.
- Known critical vulnerabilities are addressed.

## 16. Document Status

**Status:** Active security baseline with implemented controls and documented deferred risks.

**Implementation status:** Partial. Local storage controls, bounded uploads,
password authentication, signed access tokens, workspace membership roles,
tenant route authorization, safe 404 behavior, structured logging, Linux
PDF/Office parser and transformation sandboxes, and persistent/staging logical
quotas have CI evidence. TXT parsing now uses a bounded child process and the
shared Linux sandbox; its probes passed PR #31 main CI. CSV parsing now uses a
bounded child and shared sandbox; its Linux probes passed PR #33 main CI run `51809299275`. Production enforcement, hard
volume sizes, container-escape resistance, formal penetration testing, password
recovery, MFA, external identity providers, and production log and audit
retention remain unverified or unimplemented.

This threat model will evolve as the authentication model, additional storage providers, adapter runtime, and deployment architecture become concrete.

Security requirements must be translated into implementation tasks and automated tests rather than remaining documentation-only promises.

## 17. Sprint 9 Implemented Security Boundary

- `pwdlib` Argon2id hashes passwords; plaintext is never persisted. The operator bootstrap and user-provisioning scripts accept secrets through environment variables and never echo passwords.
- PyJWT signs HS256 access tokens. Verification restricts the allowed algorithm and validates signature, issuer, `exp`, `iat`, `sub`, and access-token type; each request checks that the user remains active.
- Users receive access only through a workspace membership. `owner` and `admin` manage membership; `member` and `viewer` are not managers, and `viewer` cannot write. Admins cannot grant owner/admin; the final owner cannot be removed or demoted.
- Project upload and status, file metadata, processing-operation polling, PDF/DOCX/XLSX/CSV/TXT extraction admission/results, and workspace membership endpoints are protected. XLSX worksheet/cell lookup is scoped through the requested asset; cross-tenant/unknown resource IDs share a generic 404 response.
- Structured logs emit an event and an allowlist of operational identifiers only. They do not serialize raw messages, arguments, exceptions, traceback, or arbitrary `extra` fields. Deployments must not attach an alternate raw-record handler.
- PDF, DOCX, XLSX, and registered deterministic transformations use bounded child processes with Linux Landlock/seccomp, CPU, address-space, file-size, descriptor, filesystem, network, and wall-time controls; the Linux enforcement tests for these paths have CI evidence. TXT probes passed PR #31 main CI. CSV parsing now uses a bounded child and shared sandbox; its probes passed PR #33 main CI run `51809299275`. Non-Linux development runs do not provide Linux kernel controls. These per-child bounds do not establish production enforcement, physical host-volume quotas, separate VM/container isolation, or container-escape resistance; see `docs/OPERATIONS.md` for configuration and lifecycle details.
