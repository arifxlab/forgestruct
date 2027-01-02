"""Bounded repair of generated output that failed its type check or build.

A repair never touches a gate. It publishes a new revision, and every gate runs again on it. There
are two kinds. The deterministic one replaces the pages that failed with an inert copy of their
source. The AI-assisted one runs at most once per job, only when the person allowed it for that job
and the server has a provider. Its answer is untrusted: it may edit only the files it was sent, and
the policy below rejects edits that could silence a gate or add new capabilities.
"""

from __future__ import annotations

import hashlib
import io
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from uuid import UUID
from zipfile import ZipFile

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.ai.contracts import AIRepairProposal, AIRepairRequest
from backend.app.ai.prompts import REPAIR_INSTRUCTION, encode_context
from backend.app.ai.providers.base import AIProviderError
from backend.app.ai.providers.registry import create_ai_provider, provider_diagnostics
from backend.app.ai.safety import is_sensitive_filename, redact_sensitive_content
from backend.app.core.config import Settings
from backend.app.models.ai_analysis import AIAnalysis
from backend.app.models.enums import ReconstructionRepairStatus, ReconstructionStage
from backend.app.models.reconstruction import (
    GeneratedProjectRevision,
    GeneratedProjectValidationResult,
    ReconstructionJob,
    ReconstructionRepairAttempt,
    ReconstructionStageCheckpoint,
)
from backend.app.services.reconstruction_generation import (
    REPAIRED_PAGE_REASON,
    ReconstructionSourceRejectedError,
)
from backend.app.services.reconstruction_generation_service import (
    load_generated_project_archive,
    publish_repaired_project,
)
from backend.app.services.reconstruction_workflow import (
    AI_REPAIR_REASON_PREFIX,
    MAX_REPAIR_ATTEMPTS,
    GeneratedProjectRepair,
    record_failed_reconstruction_repair,
)
from backend.app.validation.contracts import ValidationExecutionStatus, ValidationProfile

_REDACTION_MARK = "[REDACTED"
_MAX_REMOVED_SHARE = 0.2
_IMPORT_PATTERN = re.compile(r"""(?:\bfrom|\bimport|\brequire)\s*\(?\s*["']([^"']+)["']""")
# An edit may not add any of these. Source code that already contains one keeps it.
_GUARDED_PATTERNS = tuple(
    re.compile(pattern)
    for pattern in (
        r"@ts-",
        r"eslint-disable",
        r"\bas\s+(?:any|never|unknown)\b",
        r"[:<,|]\s*any\b",
        r"\beval\b",
        r"\bFunction\s*\(",
        r"\bimport\s*\(",
        r"\b(?:fetch|XMLHttpRequest|WebSocket|EventSource|sendBeacon|importScripts)\b",
        r"\b(?:cookie|localStorage|sessionStorage|indexedDB|serviceWorker|postMessage)\b",
        r"\b(?:innerHTML|outerHTML|insertAdjacentHTML|dangerouslySetInnerHTML|srcDoc)\b",
        r"\bdocument\s*\.\s*write",
        r"<\s*(?:script|iframe|object|embed)\b",
        r"(?i)\b(?:https?|wss?|data|javascript):",
        r"//[\w-]+\.[\w-]+",
        r"\\[ux][0-9a-fA-F]",
        re.escape(_REDACTION_MARK),
    )
)


class AIRepairRejected(Exception):
    """The proposal broke the repair policy. The reason is safe to store and show."""

    def __init__(self, reason_code: str) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code


@dataclass(slots=True)
class _FailedRevision:
    """The revision that failed, with everything a repair decision needs."""

    revision: GeneratedProjectRevision
    findings: list[str]
    attempts: list[ReconstructionRepairAttempt]
    ai_allowed: bool
    files: dict[str, bytes] = field(default_factory=dict)

    @property
    def manifest(self) -> Mapping[str, object]:
        return self.revision.file_manifest


def _entries(manifest: Mapping[str, object], key: str) -> list[Mapping[str, object]]:
    value = manifest.get(key)
    return [item for item in value if isinstance(item, Mapping)] if isinstance(value, list) else []


def pages_to_frame(
    manifest: Mapping[str, object], findings: Sequence[str]
) -> frozenset[str] | None:
    """Return every page that must be an inert frame, or None if a frame cannot help."""

    def has_finding(path: object) -> bool:
        return any(str(path) in finding for finding in findings)

    earlier: set[str] = set()
    failed: set[str] = set()
    convertible: set[str] = set()
    for page in _entries(manifest, "pages"):
        source_path = str(page["source_path"])
        if page.get("rendering") == "source_document_frame":
            if page.get("reason") == REPAIRED_PAGE_REASON:
                earlier.add(source_path)
            continue
        convertible.add(source_path)
        # The modules of a source application depend on each other, so they stand or fall together.
        if has_finding("src/" if page.get("rendering") == "react_source" else page["output_path"]):
            failed.add(source_path)
    for change in _entries(manifest, "modernization_changes"):
        source_paths = change.get("source_paths")
        if (
            change.get("change") == "shared_region_component"
            and has_finding(change.get("output_path"))
            and isinstance(source_paths, list)
        ):
            failed.update(convertible.intersection(source_paths))
    return frozenset(earlier | failed) if failed else None


def apply_repair_proposal(files: Mapping[str, str], proposal: AIRepairProposal) -> dict[str, bytes]:
    """Apply untrusted edits to the files that were sent, or reject the whole proposal."""

    changed = dict(files)
    for edit in proposal.edits:
        content = changed.get(edit.path)
        if content is None:
            raise AIRepairRejected("ai_repair_path_not_allowed")
        if content.count(edit.find) != 1:
            raise AIRepairRejected("ai_repair_edit_ambiguous")
        if _REDACTION_MARK in edit.replace:
            raise AIRepairRejected("ai_repair_unsafe_content")
        changed[edit.path] = content.replace(edit.find, edit.replace)

    result: dict[str, bytes] = {}
    for path, content in changed.items():
        before = files[path]
        if content == before:
            continue
        if len(content) < len(before) * (1 - _MAX_REMOVED_SHARE):
            raise AIRepairRejected("ai_repair_removes_too_much")
        if set(_IMPORT_PATTERN.findall(content)) - set(_IMPORT_PATTERN.findall(before)):
            raise AIRepairRejected("ai_repair_new_import")
        if any(
            len(pattern.findall(content)) > len(pattern.findall(before))
            for pattern in _GUARDED_PATTERNS
        ):
            raise AIRepairRejected("ai_repair_unsafe_content")
        result[path] = content.encode("utf-8")
    if not result:
        raise AIRepairRejected("ai_repair_no_change")
    return result


async def _load_failure(
    session_factory: async_sessionmaker[AsyncSession], job_id: UUID, attempt_number: int
) -> _FailedRevision | None:
    """Return the failed revision if its failure is one that a repair may address."""

    async with session_factory() as session:
        job = await session.get(ReconstructionJob, job_id)
        checkpoint = await session.scalar(
            select(ReconstructionStageCheckpoint).where(
                ReconstructionStageCheckpoint.reconstruction_job_id == job_id,
                ReconstructionStageCheckpoint.stage == ReconstructionStage.VALIDATION,
            )
        )
        if job is None or checkpoint is None or not isinstance(checkpoint.checkpoint_data, dict):
            return None
        revision = await session.get(
            GeneratedProjectRevision, UUID(str(checkpoint.checkpoint_data["generated_revision_id"]))
        )
        if revision is None:
            return None
        results = (
            await session.scalars(
                select(GeneratedProjectValidationResult).where(
                    GeneratedProjectValidationResult.generated_project_revision_id == revision.id,
                    GeneratedProjectValidationResult.validation_attempt_number == attempt_number,
                )
            )
        ).all()
        attempts = (
            await session.scalars(
                select(ReconstructionRepairAttempt)
                .where(ReconstructionRepairAttempt.reconstruction_job_id == job_id)
                .order_by(ReconstructionRepairAttempt.attempt_number)
            )
        ).all()
    failed = [
        result for result in results if result.status != ValidationExecutionStatus.SUCCEEDED.value
    ]
    if (
        len(results) != 3
        or not failed
        or len(attempts) >= MAX_REPAIR_ATTEMPTS
        or any(
            result.profile == ValidationProfile.GENERATED_PROJECT_SECURITY.value
            or result.status != ValidationExecutionStatus.FAILED.value
            or not result.diagnostics
            for result in failed
        )
    ):
        return None
    return _FailedRevision(
        revision=revision,
        findings=[item for result in failed for item in result.diagnostics],
        attempts=list(attempts),
        ai_allowed=job.ai_repair_enabled,
    )


async def _daily_ai_requests(
    session_factory: async_sessionmaker[AsyncSession], project_id: UUID
) -> int:
    """Count AI analyses and AI repairs together, because they share the project's daily limit."""

    since = func.clock_timestamp() - text("interval '1 day'")
    async with session_factory() as session:
        analyses = await session.scalar(
            select(func.count(AIAnalysis.id)).where(
                AIAnalysis.project_id == project_id, AIAnalysis.created_at >= since
            )
        )
        repairs = await session.scalar(
            select(func.count(ReconstructionRepairAttempt.id)).where(
                ReconstructionRepairAttempt.parent_project_id == project_id,
                ReconstructionRepairAttempt.created_at >= since,
                ReconstructionRepairAttempt.status != ReconstructionRepairStatus.SKIPPED,
                ReconstructionRepairAttempt.reason_code.startswith(
                    AI_REPAIR_REASON_PREFIX, autoescape=True
                ),
            )
        )
    return int(analyses or 0) + int(repairs or 0)


def _files_for_ai(failure: _FailedRevision) -> dict[str, str]:
    """Return the modules with findings that came from the source, not from the fixed scaffold."""

    source_application = any(
        page.get("rendering") == "react_source" for page in _entries(failure.manifest, "pages")
    )
    prefixes = ("src/",) if source_application else ("src/pages/", "src/components/")
    fixed = {"src/components/SourcePageFrame.tsx", "src/forgestruct-env.d.ts"}
    selected: dict[str, str] = {}
    for path, content in failure.files.items():
        if (
            path.startswith(prefixes)
            and path not in fixed
            and path.endswith((".ts", ".tsx", ".js", ".jsx"))
            and not is_sensitive_filename(path)
            and any(path in finding for finding in failure.findings)
        ):
            selected[path] = content.decode("utf-8")
    return selected


async def _ai_repair(
    session_factory: async_sessionmaker[AsyncSession],
    failure: _FailedRevision,
    settings: Settings,
) -> tuple[dict[str, bytes], dict[str, object]] | None:
    """Ask the provider once. None means that AI may not or cannot be asked about this failure."""

    if (
        not failure.ai_allowed
        or any(item.reason_code.startswith(AI_REPAIR_REASON_PREFIX) for item in failure.attempts)
        or not provider_diagnostics(settings)["available"]
    ):
        return None
    files = _files_for_ai(failure)
    context = encode_context(
        {
            "findings": [redact_sensitive_content(finding) for finding in failure.findings],
            "files": [
                {"path": path, "content": redact_sensitive_content(content)}
                for path, content in sorted(files.items())
            ],
        }
    )
    if (
        not files
        or len(context.encode("utf-8")) > settings.ai_max_input_bytes
        or await _daily_ai_requests(session_factory, failure.revision.parent_project_id)
        >= settings.ai_max_daily_requests_per_project
    ):
        return None
    try:
        response = await create_ai_provider(settings).repair(
            AIRepairRequest(
                system_instruction=REPAIR_INSTRUCTION,
                context_json=context,
                max_output_tokens=settings.ai_max_output_tokens,
                max_response_bytes=settings.ai_max_response_bytes,
            )
        )
    except AIProviderError as error:
        raise AIRepairRejected(error.error_code.lower()[:100]) from error
    replaced = apply_repair_proposal(files, response.proposal)
    record: dict[str, object] = {
        "kind": "ai_assisted",
        "summary": (
            f"An AI model ({response.provider}, {response.model}) edited "
            f"{', '.join(f'`{path}`' for path in sorted(replaced))}. Review these files."
        ),
        "provider": response.provider,
        "model": response.model,
        "context_sha256": hashlib.sha256(context.encode("utf-8")).hexdigest(),
        "usage": response.usage.model_dump(mode="json", exclude_none=True),
        "changed_files": [
            {
                "path": path,
                "before_sha256": hashlib.sha256(files[path].encode("utf-8")).hexdigest(),
                "after_sha256": hashlib.sha256(content).hexdigest(),
            }
            for path, content in sorted(replaced.items())
        ],
    }
    return replaced, record


def _kept_ai_changes(
    failure: _FailedRevision, framed: frozenset[str]
) -> tuple[dict[str, bytes], list[Mapping[str, object]]]:
    """Keep earlier AI edits of files that passed and that the new revision still contains."""

    frames_application = any(
        page.get("rendering") == "react_source" and page["source_path"] in framed
        for page in _entries(failure.manifest, "pages")
    )
    records = [
        item for item in _entries(failure.manifest, "repairs") if item.get("kind") == "ai_assisted"
    ]
    dropped = {
        str(page["output_path"])
        for page in _entries(failure.manifest, "pages")
        if page["source_path"] in framed
    }
    kept: dict[str, bytes] = {}
    kept_records: list[Mapping[str, object]] = []
    for record in records:
        paths = [str(item["path"]) for item in _entries(record, "changed_files")]
        # A shared component can disappear with a framed page, so only whole records are kept.
        if frames_application or any(
            path in dropped or path.startswith("src/components/") for path in paths
        ):
            continue
        kept.update({path: failure.files[path] for path in paths})
        kept_records.append(record)
    return kept, kept_records


async def repair_generated_project(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    job_id: UUID,
    attempt_number: int,
    settings: Settings,
) -> bool:
    """Publish one repaired revision if policy allows it, and say whether to run the gates again."""

    failure = await _load_failure(session_factory, job_id, attempt_number)
    framed = pages_to_frame(failure.manifest, failure.findings) if failure is not None else None
    if failure is None or framed is None:
        return False
    _revision, archive_bytes = await load_generated_project_archive(
        session_factory, failure.revision.id, settings=settings
    )
    with ZipFile(io.BytesIO(archive_bytes)) as archive:
        failure.files = {name: archive.read(name) for name in archive.namelist()}

    try:
        ai_result = await _ai_repair(session_factory, failure, settings)
    except AIRepairRejected as error:
        async with session_factory() as session:
            await record_failed_reconstruction_repair(
                session,
                job_id=job_id,
                attempt_number=attempt_number,
                repair=GeneratedProjectRepair(
                    failure.revision.id, error.reason_code, tuple(failure.findings)
                ),
            )
        ai_result = None
        if len(failure.attempts) + 1 >= MAX_REPAIR_ATTEMPTS:
            return False

    if ai_result is not None:
        replaced, record = ai_result
        already_framed = frozenset(
            str(page["source_path"])
            for page in _entries(failure.manifest, "pages")
            if page.get("reason") == REPAIRED_PAGE_REASON
        )
        repairs = [*_entries(failure.manifest, "repairs"), record]
        reason_code, framed = "ai_assisted_repair", already_framed
    else:
        replaced, kept_records = _kept_ai_changes(failure, framed)
        repairs = [
            *kept_records,
            {
                "kind": "deterministic",
                "summary": (
                    "These pages failed a check, so they are shown as an inert copy of their "
                    f"source: {', '.join(f'`{path}`' for path in sorted(framed))}."
                ),
                "framed_pages": sorted(framed),
            },
        ]
        reason_code = "failed_pages_framed"
    try:
        await publish_repaired_project(
            session_factory,
            job_id=job_id,
            attempt_number=attempt_number,
            settings=settings,
            repair=GeneratedProjectRepair(
                failure.revision.id, reason_code, tuple(failure.findings)
            ),
            framed_pages=framed,
            replaced_files=replaced,
            repairs=repairs,
        )
    except ReconstructionSourceRejectedError:
        # An inert copy of an application is blank. The failed check is the honest result.
        return False
    return True
