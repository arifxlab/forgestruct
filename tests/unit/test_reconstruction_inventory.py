from uuid import uuid4

import pytest
from backend.app.services.project_inventory import (
    ProjectInventoryEntry,
    ProjectInventoryInvalidArchiveError,
    ProjectInventoryResult,
)
from backend.app.services.reconstruction_inventory import (
    ReconstructionInventoryPathConflictError,
    _logical_path,
    _register_logical_path,
    _SourceSnapshot,
)
from backend.app.services.reconstruction_workflow import reconstruction_source_manifest_sha256


def make_source_snapshot(source_path: str) -> _SourceSnapshot:
    return _SourceSnapshot(
        file_asset_id=uuid4(),
        source_path=source_path,
        role="primary",
        source_filename=source_path.rsplit("/", maxsplit=1)[-1],
        source_sha256="a" * 64,
        source_size_bytes=1,
    )


def make_inventory(source_format: str, entry_path: str) -> ProjectInventoryResult:
    entry = ProjectInventoryEntry(
        path=entry_path,
        size_bytes=1,
        sha256="b" * 64,
        file_type="text",
    )
    return ProjectInventoryResult(
        source_sha256="a" * 64,
        source_format=source_format,
        inventory_sha256="c" * 64,
        file_count=1,
        total_bytes=1,
        entries=(entry,),
    )


def test_archive_entries_are_relative_to_the_manifest_archive_path() -> None:
    source = make_source_snapshot("web/site.zip")

    path = _logical_path(
        source,
        make_inventory("zip", "assets/logo.svg"),
        make_inventory("zip", "assets/logo.svg").entries[0],
        max_depth=64,
    )

    assert path == "web/assets/logo.svg"


def test_standalone_asset_uses_its_manifest_path() -> None:
    source = make_source_snapshot("web/assets/logo.svg")
    inventory = make_inventory("file", "logo.svg")

    path = _logical_path(source, inventory, inventory.entries[0], max_depth=64)

    assert path == "web/assets/logo.svg"


@pytest.mark.parametrize("entry_path", ["../escape.html", "C:/drive.html", "web\\escape.html"])
def test_unsafe_logical_paths_are_rejected(entry_path: str) -> None:
    source = make_source_snapshot("site.zip")
    inventory = make_inventory("zip", entry_path)

    with pytest.raises(ProjectInventoryInvalidArchiveError):
        _logical_path(source, inventory, inventory.entries[0], max_depth=64)


def test_logical_path_registry_rejects_casefold_and_file_directory_collisions() -> None:
    registry: dict[str, tuple[str, str]] = {}
    _register_logical_path(registry, "assets/logo.svg")

    with pytest.raises(ReconstructionInventoryPathConflictError):
        _register_logical_path(registry, "Assets/LOGO.svg")

    with pytest.raises(ReconstructionInventoryPathConflictError):
        _register_logical_path(registry, "assets")


def test_source_manifest_hash_is_order_independent_and_content_sensitive() -> None:
    first = {
        "file_asset_id": str(uuid4()),
        "source_path": "index.html",
        "role": "primary",
        "source_filename": "source.html",
        "source_sha256": "a" * 64,
        "source_size_bytes": 100,
    }
    second = {
        "file_asset_id": str(uuid4()),
        "source_path": "assets/theme.css",
        "role": "theme",
        "source_filename": "theme.css",
        "source_sha256": "b" * 64,
        "source_size_bytes": 20,
    }

    assert reconstruction_source_manifest_sha256([first, second]) == (
        reconstruction_source_manifest_sha256([second, first])
    )
    changed = {**first, "source_size_bytes": 101}
    assert reconstruction_source_manifest_sha256([changed, second]) != (
        reconstruction_source_manifest_sha256([first, second])
    )
