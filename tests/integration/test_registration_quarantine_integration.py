"""Nothing becomes available before it is scanned, and infected content never does."""

import asyncio
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from backend.app.core.config import get_settings
from backend.app.db.session import AsyncSessionFactory
from backend.app.main import app
from backend.app.models.enums import WorkspaceRole
from backend.app.scanning.protocols import (
    MalwareScanIncompleteError,
    MalwareScannerUnavailableError,
)
from backend.app.services.file_inspection_backfill import inspect_registered_files
from backend.app.services.file_registration_worker import RegistrationWorkerOutcome
from pypdf import PdfWriter
from tests.integration.registration_support import (
    ScriptedScanner,
    cleanup,
    open_intents,
    scanning,
    signed_in,
    sql,
    upload,
    work,
)
from tests.integration.test_file_registration_commit_outcome_integration import (  # noqa: F401
    Registration,
    dispose_database_engine_after_module,
    registration,
)

pytestmark = pytest.mark.asyncio(loop_scope="module")


def damaged_package() -> bytes:
    package = BytesIO()
    with ZipFile(package, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>" * 20)
    content = bytearray(package.getvalue())
    start = 30 + len("[Content_Types].xml")
    content[start : start + 5] = b"\xff" * 5
    return bytes(content)


def blank_pdf() -> bytes:
    output = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.write(output)
    return output.getvalue()


def pdf_with_first_object_across_4_kib() -> bytes:
    """The object starts at byte 4,088, its value at 4,096, and the stored position is wrong."""

    pdf = b"leading junk\n" + blank_pdf()
    first = pdf.index(b"1 0 obj")
    pdf = pdf[:first] + b"%" + b"c" * (4088 - first - 2) + b"\n" + pdf[first:]
    assert (pdf.index(b"1 0 obj"), pdf.index(b"<<")) == (4088, 4096)
    end = pdf.rindex(b"startxref\n") + len(b"startxref\n")
    return pdf[:end] + b"999999\n%%EOF\n"


def pdf_with_a_long_comment() -> bytes:
    body = b"%PDF-1.7\n%" + b"c" * 5000 + b"\n1 0 obj\n<<>>\nendobj\n"
    return body + b"xref\n0 1\n0000000000 65535 f \nstartxref\n%d\n%%%%EOF\n" % len(body)


def url(target: Registration, operation_id: str, action: str = "") -> str:
    return f"/projects/{target.project_id}/file-registrations/{operation_id}{action}"


async def test_clean_file_is_published_with_its_verdict_and_format(
    registration: Registration,  # noqa: F811
) -> None:
    scanning(registration)
    await upload(registration, b"%PDF-1.7\nnot text", filename="notes.txt")
    assert await work(registration, ScriptedScanner()) == RegistrationWorkerOutcome.COMPLETED
    (asset,) = await registration.assets()
    assert asset.scan_status == "clean"
    assert asset.scan_engine == "ClamAV test/1/today"
    assert asset.scanned_at is not None
    assert (asset.detected_format, asset.file_category) == ("pdf", "document")
    assert asset.extension_mismatch is True


@pytest.mark.parametrize(
    ("filename", "content", "expected"),
    [
        # The archive is intact, but its content types cannot be decompressed.
        ("damaged.docx", damaged_package(), ("zip", "application/zip", "archive", True)),
        (
            "invoice.pdf",
            b"\x7fELF" + bytes(60) + b"%PDF-1.7\n%%EOF\n",
            ("elf", "application/x-executable", "executable", True),
        ),
        (
            "notes.txt",
            b"Quoted prose: %PDF-1.7 means header; %%EOF means end.\n",
            ("txt", "text/plain", "text", False),
        ),
        ("late.pdf", b"x" * 1017 + blank_pdf(), ("pdf", "application/pdf", "document", False)),
        (
            "commented.pdf",
            b"leading junk\n" + pdf_with_a_long_comment(),
            ("pdf", "application/pdf", "document", False),
        ),
        (
            "boundary.pdf",
            pdf_with_first_object_across_4_kib(),
            ("pdf", "application/pdf", "document", False),
        ),
        ("mystery.bin", bytes(range(256)), ("unknown", None, "unknown", False)),
    ],
)
async def test_hostile_or_unknown_content_is_registered_as_what_it_is(
    registration: Registration,  # noqa: F811
    filename: str,
    content: bytes,
    expected: tuple[str, str | None, str, bool],
) -> None:
    # Every upload declares text/plain, so neither the name nor the declared type can explain this.
    operation_id = (await upload(registration, content, filename=filename)).json()["id"]
    assert await work(registration) == RegistrationWorkerOutcome.COMPLETED
    async with signed_in(registration, WorkspaceRole.OWNER):
        body = (await registration.client.get(url(registration, operation_id))).json()
    assert (
        body["detected_format"],
        body["detected_media_type"],
        body["file_category"],
        body["extension_mismatch"],
    ) == expected
    (asset,) = await registration.assets()
    assert (asset.detected_format, asset.declared_media_type) == (expected[0], "text/plain")


async def test_infected_file_is_quarantined_and_never_downloadable(
    registration: Registration,  # noqa: F811
) -> None:
    scanning(registration)
    operation_id = (await upload(registration)).json()["id"]
    scanner = ScriptedScanner()
    scanner.infected = True

    assert await work(registration, scanner) == RegistrationWorkerOutcome.QUARANTINED

    assert await registration.assets() == []
    assert list((registration.staging.root.parent / "storage").glob("*-*")) == []
    assert await work(registration, scanner) == RegistrationWorkerOutcome.NO_WORK
    async with signed_in(registration, WorkspaceRole.OWNER):
        body = (await registration.client.get(url(registration, operation_id))).json()
        files = await registration.client.get(f"/projects/{registration.project_id}/files")
        events = (await registration.client.get(url(registration, operation_id, "/events"))).json()
    assert (body["status"], body["scan_status"]) == ("quarantined", "infected")
    assert body["scan_signature"] == "Eicar-Test-Signature"
    assert body["file_asset_id"] is None
    assert body["detected_format"] is None  # Only the scanner has opened it.
    assert files.json()["items"] == []
    assert [event["action"] for event in events] == ["quarantined"]
    assert events[0]["actor_user_id"] is None


async def test_database_itself_refuses_to_complete_an_infected_registration(
    registration: Registration,  # noqa: F811
) -> None:
    operation_id = (await upload(registration)).json()["id"]
    with pytest.raises(Exception, match="infected_never_completed"):
        await sql(
            "UPDATE file_registration_operations SET status = 'completed', "
            "scan_status = 'infected' WHERE id = CAST(:id AS uuid)",
            id=operation_id,
        )


async def test_only_managers_decide_about_quarantined_content(
    registration: Registration,  # noqa: F811
) -> None:
    scanning(registration)
    operation_id = (await upload(registration)).json()["id"]
    scanner = ScriptedScanner()
    scanner.infected = True
    await work(registration, scanner)

    async with signed_in(registration, WorkspaceRole.MEMBER):
        for action in ("/retry", "/discard"):
            refused = await registration.client.post(
                url(registration, operation_id, action), json={}
            )
            assert refused.status_code == 403
    async with signed_in(registration, WorkspaceRole.ADMIN):
        rescan = await registration.client.post(url(registration, operation_id, "/retry"), json={})
        assert rescan.json()["scan_status"] == "not_scanned"
        # A rescan is no release: the file is still infected, so it returns to quarantine.
        assert await work(registration, scanner) == RegistrationWorkerOutcome.QUARANTINED
        assert await registration.assets() == []
        discarded = await registration.client.post(
            url(registration, operation_id, "/discard"), json={}
        )
    assert discarded.json()["status"] == "discarded"
    assert await open_intents(operation_id) == set()
    assert registration.staging.content(registration.staging.keys[0]) is None


async def test_corrected_false_positive_completes_after_a_rescan(
    registration: Registration,  # noqa: F811
) -> None:
    scanning(registration)
    operation_id = (await upload(registration)).json()["id"]
    scanner = ScriptedScanner()
    scanner.infected = True
    await work(registration, scanner)
    scanner.infected = False
    async with signed_in(registration, WorkspaceRole.OWNER):
        await registration.client.post(url(registration, operation_id, "/retry"), json={})
    assert await work(registration, scanner) == RegistrationWorkerOutcome.COMPLETED
    (asset,) = await registration.assets()
    assert (asset.scan_status, asset.scan_signature) == ("clean", None)


async def test_quarantine_cannot_be_left_while_scanning_is_disabled(
    registration: Registration,  # noqa: F811
) -> None:
    before = registration.settings
    scanning(registration)
    operation_id = (await upload(registration)).json()["id"]
    scanner = ScriptedScanner()
    scanner.infected = True
    await work(registration, scanner)
    registration.settings = before
    app.dependency_overrides[get_settings] = lambda: before
    async with signed_in(registration, WorkspaceRole.OWNER):
        refused = await registration.client.post(url(registration, operation_id, "/retry"), json={})
    assert refused.status_code == 409


async def test_unavailable_scanner_only_delays_the_file(
    registration: Registration,  # noqa: F811
) -> None:
    scanning(registration)
    await upload(registration)
    scanner = ScriptedScanner()
    scanner.error = MalwareScannerUnavailableError("down")
    # More often than the attempt limit: an outage never exhausts a registration.
    for _ in range(registration.settings.registration_worker_max_attempts + 2):
        assert await work(registration, scanner) == RegistrationWorkerOutcome.RETRY_WAIT
        assert await registration.assets() == []
        await sql("UPDATE file_registration_operations SET next_attempt_at = now()")
    (operation,) = await registration.operations()
    assert operation.last_error_code == "malware_scanner_unavailable"
    assert operation.scan_status == "not_scanned"

    scanner.error = None
    assert await work(registration, scanner) == RegistrationWorkerOutcome.COMPLETED


async def test_incomplete_scan_needs_attention_and_is_never_clean(
    registration: Registration,  # noqa: F811
) -> None:
    scanning(registration)
    await upload(registration)
    scanner = ScriptedScanner()
    scanner.error = MalwareScanIncompleteError("limit")
    assert await work(registration, scanner) == RegistrationWorkerOutcome.NEEDS_ATTENTION
    (operation,) = await registration.operations()
    assert operation.last_error_code == "malware_scan_incomplete"
    assert operation.scan_status == "not_scanned"
    assert await registration.assets() == []


async def test_verdict_from_a_worker_that_lost_its_lease_is_ignored(
    registration: Registration,  # noqa: F811
) -> None:
    scanning(registration)
    await upload(registration)
    slow, started, finish = ScriptedScanner(), asyncio.Event(), asyncio.Event()

    async def wait() -> None:
        started.set()
        await finish.wait()

    slow.during_scan = wait
    slow.infected = True
    working = asyncio.create_task(work(registration, slow, "slow"))
    async with asyncio.timeout(20):
        await started.wait()
        await sql(
            "UPDATE file_registration_operations SET lease_expires_at = now() - interval '1 s'"
        )
        finish_now = asyncio.create_task(work(registration, ScriptedScanner(), "fast"))
        await asyncio.sleep(0.2)
        finish.set()
        assert await working == RegistrationWorkerOutcome.LEASE_LOST
        assert await finish_now == RegistrationWorkerOutcome.COMPLETED
    (asset,) = await registration.assets()
    assert asset.scan_status == "clean"


async def test_clean_verdict_survives_a_later_failure_without_a_second_scan(
    registration: Registration,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scanning(registration)
    await upload(registration)
    scanner = ScriptedScanner()

    async def broken(*args: object, **kwargs: object) -> None:
        raise OSError("no space left")

    with monkeypatch.context() as patch:
        patch.setattr(registration.storage, "store_from_staging", broken)
        assert await work(registration, scanner) == RegistrationWorkerOutcome.RETRY_WAIT
    await sql("UPDATE file_registration_operations SET next_attempt_at = now()")
    assert await work(registration, scanner) == RegistrationWorkerOutcome.COMPLETED
    assert scanner.scanned == 1


async def test_quarantine_expires_after_its_retention(
    registration: Registration,  # noqa: F811
) -> None:
    scanning(registration)
    operation_id = (await upload(registration)).json()["id"]
    scanner = ScriptedScanner()
    scanner.infected = True
    await work(registration, scanner)

    assert (await cleanup(registration).run_once()).expired_quarantines == 0
    await sql("UPDATE file_registration_operations SET scanned_at = now() - interval '31 days'")
    assert (await cleanup(registration).run_once()).expired_quarantines == 1
    await sql("UPDATE storage_write_intents SET updated_at = now() - interval '1 hour'")
    await cleanup(registration).run_once()

    assert await open_intents(operation_id) == set()
    assert registration.staging.content(registration.staging.keys[0]) is None
    events = await sql(
        "SELECT action FROM registration_events "
        "WHERE operation_id = CAST(:id AS uuid) ORDER BY created_at",
        id=operation_id,
    )
    assert [event["action"] for event in events] == ["quarantined", "quarantine_expired"]


async def test_backfill_quarantines_an_older_file_and_blocks_its_download(
    registration: Registration,  # noqa: F811
) -> None:
    await upload(registration, b"first")
    await upload(registration, b"second")
    for _ in range(2):
        assert await work(registration) == RegistrationWorkerOutcome.COMPLETED
    await sql("UPDATE file_assets SET detected_format = NULL")
    assets = sorted(await registration.assets(), key=lambda asset: asset.id)
    assert {asset.scan_status for asset in assets} == {"not_scanned"}
    scanner = ScriptedScanner()

    async def run(limit: int, after: object = None):  # type: ignore[no-untyped-def]
        return await inspect_registered_files(
            AsyncSessionFactory,
            registration.storage,
            scanner,
            registration.settings,
            limit=limit,
            after_id=after,
        )

    scanner.infected = True
    first = await run(1)
    scanner.infected = False
    second = await run(1, first.last_id)
    assert (first.quarantined, second.quarantined, (await run(10)).inspected) == (1, 0, 0)

    async with signed_in(registration, WorkspaceRole.OWNER):
        statuses = [
            (await registration.client.get(f"/files/{asset.id}/content")).status_code
            for asset in assets
        ]
        details = (await registration.client.get(f"/files/{assets[0].id}")).json()
        extraction = await registration.client.post(f"/files/{assets[0].id}/txt-extraction")
        deletion = await registration.client.delete(f"/files/{assets[0].id}")
    assert statuses == [404, 200]
    assert extraction.status_code in (404, 409)
    assert deletion.status_code == 202, deletion.text
    assert (details["status"], details["scan_status"]) == ("quarantined", "infected")
