# ForgeStruct M8 — AI Integration Closeout

**Status:** Complete — implementation and acceptance verification passed on 2026-12-15.

## Delivered capabilities

- Provider-independent Pydantic contracts, provider registry/factory, deterministic mock adapter, Gemini adapter, normalized failures, and non-secret configuration diagnostics.
- File intelligence, project intelligence, and advisory reconstruction planning using selected project sources, deterministic extraction/inventory, and bounded UTF-8 previews for small whitelisted text/config files.
- Structured results distinguishing observed facts, inferences, and recommendations, with confidence, evidence references, limitations, provider/model, usage metadata, and completion time.
- Durable admission, idempotency, per-project daily request limits, result persistence, retries, recovery, lease fencing, operator visibility, and deletion cleanup through the existing M7 processing-operation worker.
- Authenticated capability, submission, project list/detail, and platform-operator diagnostics APIs; project-files AI panel for availability, submission, status, evidence, confidence, recommendations, limitations, and permission/provider errors.

## Provider and configuration

The provider interface isolates orchestration and the rest of the application from Gemini-specific HTTP fields. The Gemini adapter uses Google’s documented Interactions REST API (`v1beta`) at `https://generativelanguage.googleapis.com/v1beta/interactions`, `store=false`, JSON structured output, and a server-only `x-goog-api-key` header. The adapter does not send an `Api-Revision` header. The configurable default model is `gemini-3.8-flash`; response handling supports Interactions `steps` and `output_text` forms and extracts token usage when returned.

Supported settings are:

| Variable | Default | Description |
|---|---:|---|
| `AI_PROVIDER` | `none` | `none`, development/testing-only `mock`, or `gemini`; no silent fallback. |
| `GEMINI_API_KEY` | unset | Backend-only secret; load from the deployment secret manager. |
| `GEMINI_MODEL` | `gemini-3.8-flash` | Gemini model identifier. |
| `AI_REQUEST_TIMEOUT_SECONDS` | `45` | Provider request timeout. |
| `AI_MAX_CONCURRENT_REQUESTS` | `1` | Per processing-worker process concurrency bound. |
| `AI_MAX_INPUT_BYTES` | `32768` | Maximum serialized evidence context. |
| `AI_MAX_FILE_EXCERPT_BYTES` | `8192` | Source-size and excerpt cap for small text/config fallback. |
| `AI_MAX_OUTPUT_TOKENS` | `2048` | Provider generation cap. |
| `AI_MAX_RESPONSE_BYTES` | `65536` | Provider response cap. |
| `AI_MAX_FILES_PER_ANALYSIS` | `10` | Maximum selected project sources. |
| `AI_MAX_DAILY_REQUESTS_PER_PROJECT` | `25` | Rolling per-project admission limit; idempotent repeats are returned without consuming another request. |

`AI_PROVIDER=none` is fully supported and requires no key. The deterministic mock provider performs no network calls and is accepted only with `APP_ENV=development` or `APP_ENV=testing`; staging/production configuration rejects it. With `AI_PROVIDER=gemini` and no key, application startup and deterministic features remain available while `/ai/capabilities` reports AI as unavailable and analysis submission returns `503`. No provider call occurs at startup. Provider quota, free-tier availability, model support, and data-processing terms may change; verify current Google terms for the deployment account and region.

## Durable lifecycle and consistency

`POST /ai/projects/{project_id}/ai-analyses` validates the project writer, locks the project and selected available files, checks idempotency and the daily quota, then atomically writes an `AIAnalysis` provenance record and `ProcessingOperationType.AI_ANALYSIS`. It returns `202`; it does not block upload or deterministic extraction. Project readers retrieve status/results through the project list/detail APIs. Platform-wide provider configuration is restricted to `GET /ai/platform/diagnostics` for platform operators.

The normal processing worker claims AI operations with its existing PostgreSQL lease and fencing generation. It gathers selected, tenant-scoped evidence from deterministic extraction/inventory records first. If no stored extraction is available, the worker may read a checksum-verified UTF-8 prefix only from a small whitelisted text/config file via the storage abstraction. It closes the database transaction before calling the provider, validates the Pydantic result and every cited source ID, then persists result, context digest, provider/model, usage, and operation completion in one fenced transaction. Timeouts and transient rate limits use the configured processing retry/backoff policy; authentication/configuration errors, quota exhaustion, malformed output, invalid citations, and input-limit failures do not retry indefinitely.

The M8 migration `c8d41e7f2a90` (down revision `7a34d9c2e501`) adds `ai_analyses`, its indexes and constraints, and admits `ai_analysis` in the existing operation-type constraint. No new queue, service, Redis authority, or provider dependency is introduced. If any selected source is deleted, M2 cleanup fences/cancels the analysis, clears its result and provider metadata, removes the deleted source’s provenance entry, and leaves the normal storage-intent cleanup authoritative.

## Evidence and security boundaries

- Only explicitly selected files belonging to the authorized project are considered; no archive or complete project is sent wholesale.
- Stored deterministic extraction and inventory are preferred. Context bytes, excerpt bytes, file count, response bytes, output tokens, timeout, provider concurrency, and daily admission are bounded.
- Sensitive filenames (environment files, credential/secret files, private keys, and service-account names) are withheld. Common secret assignments, bearer tokens, known API-key formats, JWTs, and private-key blocks are redacted before provider submission.
- The provider receives only the selected evidence, project context, and a static instruction; it receives no environment secrets, database credentials, tokens, unrelated tenant data, filesystem access, or tools.
- Gemini requests set `store=false`; raw prompts and full file bodies are not persisted. Results use schema-validated text rendered through ordinary React text nodes.
- Uploaded content, filenames, inventory paths, and extracted text are untrusted data. Prompt injection cannot be eliminated; recommendations remain advisory, evidence and citations are validated, and no generated code, commands, or reconstruction instructions are executed.

## Verification

The figures below are the original M8 closeout evidence; the stabilization revalidation at the end of this document is the current verification record.

- Backend: `uv run pytest -q` — **965 passed, 15 skipped** in 58.24 seconds. The skips are Windows symbolic-link creation limitations.
- PostgreSQL integration: durable AI admission/idempotency and project daily limit; actual PostgreSQL claim plus worker executor; checksum-verified text excerpt and deterministic extracted text; secret redaction and prompt-injection boundaries; fenced completion and stale completion rejection; retryable rate limit and permanent quota failure; authorization/tenant isolation; and source-deletion revocation all passed.
- Frontend: Vitest — **102 passed across 22 files**; TypeScript check and Vite production build passed (`127` modules, Vite `6.4.6`).
- OpenAPI: generated contract check passed — **42 paths, 53 operations, 78 schemas, 170 local references**.
- Static checks: `ruff check backend tests` passed; `ruff format --check` passed for all **26 M8-touched Python files**; `mypy backend` passed for **150 source files**.
- Database: Alembic current is `c8d41e7f2a90 (head)`; upgrade from M7 head succeeded on the disposable PostgreSQL 17 database. The shared development database was not modified.
- Runtime: FastAPI started with AI disabled and with Gemini selected but no API key; `/health/live` and `/health/ready` returned `200` in both runs. Mock-provider integration tests completed and persisted an AI result through the real operation worker path.
- No live Gemini request was performed because no credential was available; no automated test makes a paid/live provider call. The final Edge replay exercised deterministic mock AI but did not complete the entire M0–M8 application journey.

## Known limitations and deferred work

- Live Gemini connectivity/quota is account-, region-, and model-dependent and was not verified. Provider diagnostics report configured/missing credentials; they do not make a network probe.
- No Claude/OpenAI/local adapters, embeddings, vector database, RAG subsystem, autonomous tools, or executable reconstruction.
- Daily quotas are project-scoped and concurrency is per worker process; there is no cross-worker global limiter or hard token-based billing ledger. Usage metadata is persisted when the provider supplies it.
- Prompt injection remains a residual probabilistic-model risk despite bounded evidence, redaction, schema validation, citation checks, and the absence of tools/execution.
- The earlier audit found 36 Ruff formatting differences and an Alembic cycle warning. Final stabilization formatted all 264 backend/test files, passed lint and format checks, and removed the metadata cycle warning using the existing named FK with `use_alter=True`; fresh migrations and `alembic check` passed without modifying migration history.
- Full universal software project reconstruction, generated files, and additional providers remain later milestones.

## M0–M8 stabilization revalidation (2026-12-15)

- Backend suite: 1,000 passed, 15 Windows symbolic-link skips; mypy passed for 154 source files.
- Frontend suite: 113 passed across 23 files; production build and OpenAPI parity passed (46 paths, 57 operations, 81 schemas, 180 local references).
- Deterministic mock analysis returned structured facts/evidence and model metadata in the Edge replay; provider usage behavior and rejection of mock mode outside development/testing are covered by backend tests.
- Live Gemini remains unverified; no credential was requested or supplied. Full browser replay and clean frontend installation remain incomplete; see `docs/M0_M8_FINAL_STABILIZATION_CLOSEOUT.md`.