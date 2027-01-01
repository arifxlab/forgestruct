"""Measure the API and its workers under load, abuse and failure, and check that no work is lost.

    uv run python -m scripts.load_test --report load-report.json

Starts its own PostgreSQL and Redis, one API process and one worker of each type, like the Compose
deployment, and removes them afterwards. The limits are the defaults, except for the times in
SHORTENED (scripts.load_test_phases), which only make the failure phases finish sooner. The result
describes the machine it ran on: it finds regressions and lost work, and does not predict
production capacity.
"""

import argparse
import signal
import subprocess
import sys
from pathlib import Path

from scripts.run_backend_tests import REPOSITORY_ROOT, disposable_services


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--report", type=Path, default=Path("load-report.json"))
    report = str(parser.parse_args().report.resolve())

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    with disposable_services() as services:
        environment = services.environment()
        services.migrate(environment)
        # The settings are read when the application is imported, so the phases need a new process.
        return subprocess.run(
            [sys.executable, "-m", "scripts.load_test_phases", services.project, report],
            cwd=REPOSITORY_ROOT,
            env=environment,
            check=False,
        ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
