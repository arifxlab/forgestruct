from __future__ import annotations

import atexit

from backend.app.validation.broker_api import create_validation_broker_app
from backend.app.validation.config import get_validation_broker_settings
from backend.app.validation.docker_runtime import DockerRuntime

settings = get_validation_broker_settings()
runtime = DockerRuntime(settings)
runtime.preflight()
atexit.register(runtime.close)

app = create_validation_broker_app(runtime, settings)
