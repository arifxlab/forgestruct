import json
import os
import sys
from importlib import import_module
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

os.environ.update(
    {
        "APP_ENV": "testing",
        "DATABASE_URL": "postgresql+asyncpg://schema:schema@127.0.0.1:5432/schema",
        "SECRET_KEY": "openapi-generation-only-key-not-used-for-authentication",
        "POSTGRES_PASSWORD": "openapi-generation-only-password",
        "REDIS_URL": "redis://127.0.0.1:6379/0",
        "CELERY_BROKER_URL": "redis://127.0.0.1:6379/0",
        "CELERY_RESULT_BACKEND": "redis://127.0.0.1:6379/1",
    }
)

app = import_module("backend.app.main").app


json.dump(app.openapi(), sys.stdout, separators=(",", ":"))
sys.stdout.write("\n")
