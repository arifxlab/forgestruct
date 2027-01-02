# ForgeStruct Web

The frontend is a same-origin React application. Set `API_PROXY_TARGET` when starting Vite if FastAPI is not running at `http://127.0.0.1:8000`; the Vite proxy forwards `/api/*` to FastAPI and removes only the `/api` prefix. Browser code uses the relative `VITE_API_BASE_PATH` (default `/api`) and does not call a cross-origin API directly.

Generate the TypeScript API definitions while FastAPI is available at its OpenAPI endpoint:

```powershell
npm run generate:api
```

Generate directly from the checked-out backend without starting an API server, or check that the committed definitions are in sync:

```powershell
npm run generate:api:local
npm run check:api
```

The local commands validate OpenAPI references and ensure every path, operation, and component schema is represented in the generated TypeScript. Set `OPENAPI_URL` to use a different OpenAPI endpoint with `npm run generate:api`. Production routing is intentionally deferred to the deployment milestone: serve the built SPA for application routes, route `/api/*` to FastAPI with the `/api` prefix removed, and preserve the `Authorization` header. Keep production traffic on HTTPS and do not log bearer headers or login request bodies. The browser uses explicit bearer authorization rather than ambient cookies, so this flow does not require CSRF tokens; add CSRF defenses before any future move to cookie authentication.

The access token is held in memory only, so a reload ends the session. The sign-in page then returns to the requested address; see [Sessions](../../docs/OPERATIONS.md#sessions).

Upload and CSV transformation retries reuse their idempotency key only while the current page workflow remains mounted. A reload loses those in-memory keys, so retry-after-reload is not guaranteed to deduplicate an operation.

Run the real Vite-to-FastAPI proxy integration check with `uv run python -m scripts.run_backend_tests tests/integration/test_vite_api_proxy_integration.py`. It starts both local servers and requires Docker and installed web dependencies (`npm ci` in `apps/web`).