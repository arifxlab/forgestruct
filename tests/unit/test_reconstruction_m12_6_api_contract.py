from pathlib import Path
from uuid import uuid4

from backend.app.main import app
from fastapi.testclient import TestClient


def test_reconstruction_generation_and_package_routes_are_exposed() -> None:
    openapi = app.openapi()
    paths = openapi["paths"]
    schema_path = (
        Path(__file__).resolve().parents[2]
        / "apps"
        / "web"
        / "src"
        / "api"
        / "generated"
        / "schema.d.ts"
    )
    schema = schema_path.read_text(encoding="utf-8")

    assert "delete" in paths["/projects/{project_id}"]
    assert (
        "get"
        in paths[
            "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/generated-revisions"
        ]
    )
    for path, method in (
        ("/projects/{project_id}", "delete"),
        (
            "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/generated-revisions",
            "get",
        ),
        (
            "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/generated-revisions/{revision_id}/archive",
            "get",
        ),
        (
            "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/output-packages",
            "get",
        ),
        (
            "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/output-packages/{package_id}/archive",
            "get",
        ),
    ):
        operation_id = paths[path][method]["operationId"]
        assert f'operations["{operation_id}"]' in schema
    assert '"OutputPackageResponse"' in schema
    assert (
        "get"
        in paths[
            "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/generated-revisions/{revision_id}/archive"
        ]
    )
    assert (
        "get"
        in paths[
            "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/output-packages"
        ]
    )
    assert (
        "get"
        in paths[
            "/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}/jobs/{job_id}/output-packages/{package_id}/archive"
        ]
    )


def test_output_package_retrieval_requires_project_authorization() -> None:
    project_id = uuid4()
    reconstruction_project_id = uuid4()
    job_id = uuid4()
    package_id = uuid4()
    route = (
        f"/projects/{project_id}/reconstruction-projects/{reconstruction_project_id}"
        f"/jobs/{job_id}/output-packages/{package_id}/archive"
    )

    with TestClient(app) as client:
        response = client.get(route)

    assert response.status_code == 401
