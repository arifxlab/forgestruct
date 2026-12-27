# ForgeStruct — Engineering Standards

**Document:** Engineering Standards and Development Practices
**Version:** 0.1
**Status:** Proposed
**Last Updated:** 2026-11-28

---

## 1. Purpose

This document establishes the engineering standards for ForgeStruct.

It defines consistent practices for architecture, code quality, naming, error handling, testing, security, documentation, version control, and code review.

The objective is to build a maintainable, secure, testable, and production-oriented software platform.

## 2. Core Engineering Principles

All development must follow these principles:

- Clarity over cleverness.
- Simplicity over unnecessary abstraction.
- Explicit contracts over implicit assumptions.
- Composition over excessive inheritance.
- Dependency injection over hidden global dependencies.
- Deterministic behavior wherever practical.
- Security by design.
- Observability without sensitive-data exposure.
- Testable and independently verifiable functionality.
- Documentation alongside implementation.

## 3. Architecture Standards

### 3.1 Modular Monolith

ForgeStruct begins as a modular monolith.

Modules must have explicit responsibilities and controlled dependencies.

Do not introduce microservices without demonstrated operational or architectural justification.

### 3.2 Separation of Concerns

Maintain separation between:

- API transport.
- Application services.
- Domain logic.
- Infrastructure.
- Persistence.
- File adapters.
- Intelligence engine.
- Background processing.
- External provider integrations.

Business rules must not be embedded unnecessarily in API routes or database models.

### 3.3 Dependency Direction

Higher-level business logic should depend on abstractions rather than concrete infrastructure implementations.

Infrastructure components implement interfaces defined by appropriate application or domain boundaries.

Circular dependencies between modules are prohibited.

### 3.4 Explicit Boundaries

Modules must communicate through documented interfaces, typed contracts, or application services.

Avoid accessing another module's internal implementation directly.

## 4. Python Standards

### 4.1 Supported Version

The initial backend runtime targets Python 3.12.

The supported range is defined in `pyproject.toml`.

### 4.2 Code Style

- Follow PEP 8.
- Use Ruff for linting and formatting.
- Use four spaces for indentation.
- Keep line length within the configured 100-character limit.
- Prefer clear, descriptive identifiers.
- Avoid unexplained abbreviations.

### 4.3 Type Safety

- Add type annotations to public functions.
- Use explicit return types.
- Prefer precise types over unrestricted `Any`.
- Use Pydantic for validated external data contracts.
- Use protocols where behavioral interfaces are appropriate.
- Avoid unnecessary type-ignore directives.

### 4.4 Function Design

Functions should have one clear responsibility.

Avoid excessively large functions, deeply nested conditionals, hidden side effects, and unnecessary parameter lists.

### 4.5 Error Handling

- Use domain-specific exceptions where appropriate.
- Do not silently swallow exceptions.
- Preserve useful exception context.
- Avoid broad exception handling unless the boundary requires it.
- Never expose internal stack traces or secrets to API clients.

## 5. API Standards

API endpoints must:

- Use consistent resource-oriented naming.
- Validate request inputs.
- Return documented response schemas.
- Use appropriate HTTP status codes.
- Enforce authentication and authorization.
- Avoid leaking internal implementation details.
- Support pagination for potentially large collections.
- Document important operational constraints.

API versioning must be introduced when compatibility requirements justify it. [`ARCHITECTURE.md`](ARCHITECTURE.md#119-api-versioning) records the current contract and the conditions for changing it.

## 6. Database Standards

PostgreSQL is the primary relational database.

Requirements:

- Use SQLAlchemy 2.x conventions.
- Use Alembic for schema migrations.
- Define appropriate primary keys and constraints.
- Add indexes based on query patterns.
- Use transactions for logically atomic operations.
- Avoid N+1 query patterns.
- Avoid loading unnecessarily large result sets.
- Define deletion and retention behavior explicitly.

Database migrations must be reviewed and tested before deployment.

## 7. Asynchronous Processing

Long-running operations should use background workers when synchronous execution would negatively affect API responsiveness.

Requirements:

- Keep job state explicit.
- Make retry behavior deliberate.
- Use bounded retries.
- Avoid duplicate side effects.
- Define idempotency where required.
- Support cancellation where practical.
- Preserve failure information.
- Track execution and verification separately.

Redis and Celery are initial infrastructure choices, not permission to introduce unnecessary asynchronous complexity.

## 8. File Processing Standards

File-processing code must:

- Validate file content, not just extensions.
- Treat uploaded content as untrusted.
- Enforce configurable resource limits.
- Use safe temporary storage.
- Prevent path traversal.
- Handle malformed files safely.
- Preserve source integrity.
- Avoid silent overwrites.
- Record relevant processing metadata.
- Verify generated artifacts.

No adapter may bypass platform-level security policies.

## 9. Adapter Standards

Every adapter must:

- Declare its identity and version.
- Declare supported formats.
- Declare actual capabilities.
- Validate its inputs.
- Respect the adapter context.
- Return standardized results.
- Normalize expected errors.
- Enforce resource constraints.
- Pass applicable adapter conformance tests.

Adapters must not advertise unsupported capabilities.

## 10. AI Integration Standards

AI functionality must:

- Use provider abstractions.
- Remain optional.
- Validate structured responses.
- Treat extracted content as untrusted.
- Respect data transmission policies.
- Preserve relevant provenance.
- Enforce tool permissions outside the model.
- Avoid autonomous destructive actions.
- Support deterministic fallback where available.

Provider-specific SDK types must not leak into core domain contracts.

## 11. Security Standards

Security must be considered during design, implementation, testing, and deployment.

Mandatory practices:

- Never commit credentials.
- Use environment-based configuration for secrets.
- Validate untrusted inputs.
- Apply least privilege.
- Enforce ownership and tenant boundaries.
- Protect filesystem operations.
- Use parameterized database operations.
- Avoid logging sensitive content.
- Keep dependencies updated.
- Review security implications of new integrations.

Security-sensitive functionality requires corresponding tests.

## 12. Logging and Observability

Application logging should be structured and useful.

Where appropriate, record:

- Timestamp.
- Severity.
- Component.
- Operation.
- Correlation identifier.
- Job identifier.
- Duration.
- Outcome.
- Error category.

Never log passwords, API keys, authentication tokens, or unnecessary sensitive file contents.

Logs must support troubleshooting without exposing confidential information.

## 13. Testing Standards

Testing must follow `docs/TESTING.md`.

Requirements:

- Add tests for new behavior.
- Add regression tests for fixed defects.
- Test error paths.
- Test important boundary conditions.
- Keep unit tests deterministic.
- Isolate external dependencies.
- Validate security-sensitive behavior.
- Run relevant checks before committing.

Tests must validate meaningful behavior rather than merely execute code.

## 14. Documentation Standards

Documentation must remain synchronized with implementation.

Important changes should update:

- README.
- Product requirements.
- Architecture documentation.
- Data flow documentation.
- Adapter specifications.
- Security policies.
- API documentation.
- Architecture decision records.

Document design decisions that materially affect long-term architecture.

Avoid documenting implementation details that change frequently unless the information is operationally necessary.

## 15. Configuration Standards

- Separate development, testing, and production configuration.
- Keep secrets out of source control.
- Validate configuration during application startup.
- Provide safe example configuration.
- Fail clearly when mandatory configuration is missing.
- Avoid unsafe production defaults.
- Document configuration variables.

Configuration should be explicit rather than hidden in application code.

## 16. Dependency Management

Use `uv` for Python dependency management.

Requirements:

- Declare dependencies in `pyproject.toml`.
- Commit `uv.lock`.
- Use reproducible dependency installation.
- Avoid unnecessary packages.
- Review dependency licenses where applicable.
- Scan dependencies for known vulnerabilities.
- Upgrade deliberately.
- Remove unused dependencies.

Do not manually edit generated lockfile content.

## 17. Git and Version Control

Use Git for all source code and documentation changes.

### Branching

The initial repository uses `main` as its primary branch.

Feature branches should be introduced as collaboration and CI workflows mature.

### Commit Messages

Use clear, descriptive commit messages.

Recommended format:

```text
type(scope): concise description
```

Examples:

```text
docs(architecture): define adapter boundaries
feat(backend): add health endpoint
test(storage): cover path traversal protection
fix(worker): prevent duplicate job execution
```

### Commit Requirements

Before committing:

- Review changed files.
- Run relevant tests.
- Run lint and formatting checks.
- Check for accidental secrets.
- Ensure generated artifacts are excluded.

Never commit credentials, local environment files, or unnecessary generated data.

## 18. Code Review Standards

Changes should be reviewed for:

- Correctness.
- Architectural consistency.
- Security.
- Maintainability.
- Test coverage.
- Performance implications.
- Documentation.
- Backward compatibility.

Reviewers should understand why the change exists and what guarantees it introduces.

## 19. Frontend Standards

Frontend applications will use TypeScript and React.

Requirements:

- Strict TypeScript configuration.
- Reusable components.
- Clear separation of UI and application logic.
- Explicit API contracts.
- Accessible interaction patterns.
- Consistent error and loading states.
- Responsive layouts.
- Component and browser-level tests.

Frontend code must not duplicate authoritative backend business rules.

## 20. Container and Deployment Standards

Docker should provide reproducible application environments.

Requirements:

- Use explicit image versions.
- Prefer minimal production images.
- Avoid running as root where practical.
- Use health checks.
- Keep secrets outside images.
- Separate build and runtime concerns.
- Persist required data using managed volumes.
- Document startup and shutdown procedures.

Production deployment configuration must not be confused with local development configuration.

## 21. Performance and Resource Management

File-processing workloads can be resource-intensive.

Requirements:

- Establish configurable file-size limits.
- Bound memory-intensive operations.
- Avoid unnecessary full-file loading.
- Use streaming where supported.
- Bound concurrency.
- Track processing duration.
- Monitor queue pressure.
- Test large inputs.
- Define cleanup policies for temporary artifacts.

Optimization must be guided by measurements.

## 22. Maintainability Standards

Avoid:

- Premature abstraction.
- Unnecessary design patterns.
- Duplicated business rules.
- Hidden global state.
- Circular imports.
- Uncontrolled module coupling.
- Excessive configuration complexity.
- Dead code.
- Unused dependencies.

Prefer small, explicit, composable modules.

## 23. Definition of Done

A change is complete when:

- Requirements are satisfied.
- Code follows project standards.
- Relevant tests pass.
- Static checks pass.
- Security implications are addressed.
- Documentation is updated.
- No known critical regression is introduced.
- Changes are reviewed.
- Verification evidence is recorded where appropriate.

## 24. Standards Governance

These standards are maintained as the project evolves.

Changes to core engineering conventions should be documented and communicated.

Exceptions require a clear technical justification and should not silently become general practice.

## 25. Document Status

**Status:** Proposed engineering standards.

**Implementation status:** Standards will be enforced incrementally through tooling, CI, code review, and automated tests.
