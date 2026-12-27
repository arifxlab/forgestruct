# M1 Exit Criteria — Backend Foundation

## Scope

M1 covers the items in [`ROADMAP.md`](ROADMAP.md#6-m1--backend-foundation): the FastAPI application, configuration, PostgreSQL and async database access, Alembic migrations, health endpoints, and test infrastructure. Logging, error handling, and the OpenAPI document are part of that application foundation.

File handling (M2 and later), production deployment (M11), and URL-prefix API versioning are not M1 criteria. [`ARCHITECTURE.md`](ARCHITECTURE.md#119-api-versioning) records the versioning decision.

## Verdict rule

- A criterion is **PASS** when every listed test passes in the `backend` CI job (and, for criterion 8, the frontend jobs) on the commit under review and its PASS condition holds. A skipped, missing, or failing test makes it **FAIL**.
- M1 is **PASS** when all criteria are PASS and the change is merged to `main`. One FAIL makes M1 **INCOMPLETE**.

## Criteria

| # | Criterion | PASS when | FAIL when | Implementation | Automated tests |
|---|---|---|---|---|---|
| 1 | Configuration | A missing required setting or an invalid known setting stops startup. `.env.example` loads unchanged. Unknown names are ignored as documented. Errors do not print environment values. | Invalid settings are accepted, the example file is rejected, or an error shows a value. | `backend/app/core/config.py`, `.env.example` | `tests/unit/test_config.py`, `tests/unit/test_config_unknown_variables.py`, `tests/unit/test_setup_documentation.py` |
| 2 | Application lifecycle | Services start and stop in the documented order. A failure at any startup stage runs every cleanup and raises the original error. One failed or cancelled cleanup does not stop the others. | A stage leaves a service open, or a cleanup error replaces the startup error. | `backend/app/core/lifespan.py` | `tests/unit/test_lifespan.py`, `tests/unit/test_lifespan_startup_failure.py` |
| 3 | Logging | Logs are JSON lines at the configured level with a request ID. Messages, exception text, and fields that are not allowlisted are left out. | A line is not JSON, repeats, or contains excluded text. | `backend/app/core/logging.py`, `backend/app/core/request_context.py` | `tests/unit/test_configure_logging.py`, `tests/unit/test_application_logging.py`, `tests/unit/test_request_context.py` |
| 4 | Error handling | HTTP, validation, and unexpected errors use one response format with a request ID and no internal details. The production application uses these handlers. | A response has another format or shows internal text. | `backend/app/core/exceptions.py`, `backend/app/core/error_responses.py`, `backend/app/schemas/errors.py` | `tests/unit/test_exceptions.py`, `tests/unit/test_error_schemas.py` |
| 5 | Health checks | Liveness does not use dependencies. Readiness checks the database, Redis, and storage within a time limit and reports a failure without details. | Liveness depends on a service, or readiness reports ready while a dependency is down. | `backend/app/api/health.py` | `tests/unit/test_health.py`, `tests/integration/test_health.py` |
| 6 | Database sessions | After normal completion, an exception, or cancellation, `get_db_session()` closes the session, returns the connection to the pool, and rolls back uncommitted work. The consumer's error is not changed. | A connection stays checked out, uncommitted work is saved, or the error is lost. | `backend/app/db/session.py` | `tests/unit/test_db_session.py`, `tests/integration/test_db_session_integration.py` |
| 7 | Migrations | `alembic upgrade head` succeeds on an empty database, `alembic check` finds no difference from the models, and the database enforces the model constraints. | An upgrade fails, or the schema differs from the models. | `alembic/`, `backend/app/models/` | `scripts/run_backend_tests.py` runs both commands before the tests; `tests/integration/test_database_constraints.py`, `tests/integration/test_m11_m12_migration_regression.py` |
| 8 | OpenAPI | `/openapi.json` and `/docs` are served. The served document equals the exported one, operation IDs are unique, paths follow the versioning contract, and the generated frontend types match. | An endpoint fails, or the document and the frontend types differ. | `backend/app/main.py`, `scripts/export_openapi.py` | `tests/unit/test_openapi_contract.py`; `npm run check:api` in the frontend jobs |
| 9 | Test infrastructure | One command runs the suite on its own PostgreSQL and Redis, refuses other databases, and removes its services. Ruff, formatting, and strict mypy pass, and CI accepts only the approved skips. | A test can reach a database that the run does not own, or a check fails. | `scripts/run_backend_tests.py`, `scripts/backend_test_ownership.py`, `.github/workflows/ci.yml` | `tests/unit/test_run_backend_tests.py`, `tests/unit/test_backend_test_ownership.py`, `tests/integration/test_backend_test_isolation_integration.py`, `tests/unit/test_backend_skip_accountability.py` |

## Evidence

PR #64 run [52116375562](https://github.com/arifxlab/forgestruct/actions/runs/52116375562) on commit `fe79876` passed all nine jobs. The commit that records this evidence changes documentation only. The counts come from the `backend` job's JUnit report and cover the test files listed for each criterion.

| # | Criterion | Result | Passed | Failed or skipped |
|---|---|---|---:|---:|
| 1 | Configuration | PASS | 120 | 0 |
| 2 | Application lifecycle | PASS | 34 | 0 |
| 3 | Logging | PASS | 16 | 0 |
| 4 | Error handling | PASS | 13 | 0 |
| 5 | Health checks | PASS | 13 | 0 |
| 6 | Database sessions | PASS | 8 | 0 |
| 7 | Migrations | PASS | 35 | 0 |
| 8 | OpenAPI | PASS | 5 | 0 |
| 9 | Test infrastructure | PASS | 25 | 0 |

- **Complete backend suite:** Linux 1,517 passed and 7 skipped. Windows unit tests 1,110 passed and 10 skipped. [`TESTING.md`](TESTING.md#expected-skips) lists the skips and the jobs that run those tests.
- **OpenAPI and frontend types:** they match on both Node versions (64 paths, 78 operations).

All nine criteria are PASS on that commit. Under the verdict rule, M1 becomes PASS when PR #64 is merged to `main`.

## Reproduce

```powershell
uv run ruff check .
uv run ruff format --check backend tests scripts
uv run mypy backend scripts --explicit-package-bases
uv run python -m scripts.run_backend_tests
npm --prefix apps/web run check:api
```

## Known limitations

- A misspelled optional setting keeps its default without a warning. [`OPERATIONS.md`](OPERATIONS.md#unknown-environment-variables) explains why.
- After any shutdown, PDF parser admission stays closed until the process restarts. The other parsers reopen when the application starts again in the same process. A deployed API process starts only once, so this does not affect it.
- `/docs` loads its interface files from a public CDN, so it needs internet access. The document itself does not.
