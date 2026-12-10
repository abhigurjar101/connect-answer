"""The shared library over HTTP, for staff (`/admin/knowledge`): the sources, their releases
and rows, loading a release from a file or the source's address, the change and its impact,
approving, publishing, rejecting and rolling back, and policy search over the library.

Looking needs the staff permission `loader.read`; every change needs `loader.manage` and is
written to the staff audit log with the reason. A loaded release waits for approval: nothing
a loader reads is published by itself.
"""

from __future__ import annotations

import base64
import binascii
from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from connect.modules.knowledge.api.dependencies import KnowledgeRuntime, get_knowledge_runtime
from connect.modules.knowledge.api.models import (
    KnowledgeChangeModel,
    KnowledgeCheckResponse,
    KnowledgeCheckResultModel,
    KnowledgeDatasetModel,
    KnowledgeDatasetsResponse,
    KnowledgeDecisionBody,
    KnowledgeFetchBody,
    KnowledgeHitModel,
    KnowledgeItemModel,
    KnowledgeItemsResponse,
    KnowledgePublishBody,
    KnowledgeReleaseDetailModel,
    KnowledgeReleaseModel,
    KnowledgeReleasesResponse,
    KnowledgeRollbackBody,
    KnowledgeSearchResponse,
    KnowledgeSourceBody,
    KnowledgeSourceModel,
    KnowledgeSourcesResponse,
    KnowledgeTermsBody,
    KnowledgeTermsModel,
    KnowledgeTermsResponse,
    KnowledgeUploadBody,
    KnowledgeWithdrawBody,
)
from connect.modules.knowledge.api.permissions import STAFF_MANAGE, STAFF_READ
from connect.modules.knowledge.application.library import LibraryService
from connect.modules.knowledge.domain.datasets import DATASETS
from connect.modules.knowledge.domain.passages import SearchFilter
from connect.modules.knowledge.domain.terms import LICENCES
from connect.platform.common.errors import ValidationError
from connect.platform.common.time import utcnow
from connect.platform.staff_ops import StaffOps, get_staff_ops

router = APIRouter(prefix="/admin/knowledge", tags=["knowledge"])

Staff = Annotated[StaffOps, Depends(get_staff_ops)]
Runtime = Annotated[KnowledgeRuntime, Depends(get_knowledge_runtime)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=10_000_000)]
Text = Annotated[str, Query(max_length=200)]

MAX_UPLOAD = 30 * 1024 * 1024


async def _audit(staff: StaffOps, action: str, subject: str, reason: str) -> None:
    await staff.audit.record_action(
        actor_id=staff.user_id,
        actor_email=staff.email,
        action=action,
        tenant_id=None,
        subject=subject[:200],
        reason=" ".join(reason.split())[:500],
        now=utcnow(),
    )


def _library(staff: StaffOps, runtime: KnowledgeRuntime) -> LibraryService:
    """The library with the staff member's control-plane session, for terms acceptance."""
    if runtime.staff_library is not None:
        return runtime.staff_library(staff.platform, staff.control)
    return runtime.library(staff.platform)


@router.get("/terms")
async def list_knowledge_terms(staff: Staff, runtime: Runtime) -> KnowledgeTermsResponse:
    """Every terms acceptance and licence recorded, current and withdrawn."""
    staff.require(STAFF_READ)
    rows = await _library(staff, runtime).terms()
    return KnowledgeTermsResponse(
        acceptances=[KnowledgeTermsModel.of(a) for a in rows], licences=dict(LICENCES)
    )


@router.post("/terms")
async def accept_knowledge_terms(
    body: KnowledgeTermsBody, staff: Staff, runtime: Runtime
) -> KnowledgeTermsModel:
    """A named staff member accepts a source's terms (as the publisher's own screen shows
    them) or records a held licence (CPT). Kept with who and when; audited."""
    staff.require(STAFF_MANAGE)
    made = await _library(staff, runtime).accept_terms(
        body.source_code, by=staff.user_id, by_name=body.accepted_by_name, note=body.note
    )
    await _audit(
        staff,
        "knowledge.terms_accepted",
        made.source_code,
        f"{made.kind} accepted by {made.accepted_by_name}. {made.terms_note}",
    )
    return KnowledgeTermsModel.of(made)


@router.post("/terms/{acceptance_id}/withdraw")
async def withdraw_knowledge_terms(
    acceptance_id: UUID, body: KnowledgeWithdrawBody, staff: Staff, runtime: Runtime
) -> KnowledgeTermsModel:
    staff.require(STAFF_MANAGE)
    done = await _library(staff, runtime).withdraw_terms(
        acceptance_id, by=staff.user_id, by_name=body.withdrawn_by_name, note=body.note
    )
    await _audit(staff, "knowledge.terms_withdrawn", done.source_code, body.note)
    return KnowledgeTermsModel.of(done)


@router.post("/check")
async def check_knowledge_sources_now(staff: Staff, runtime: Runtime) -> KnowledgeCheckResponse:
    """Run the source check now: each source set to check automatically is read into a
    release that waits for approval."""
    staff.require(STAFF_MANAGE)
    found = await _library(staff, runtime).check_sources(by=staff.email)
    await _audit(staff, "knowledge.sources_checked", "library", f"{len(found)} sources")
    return KnowledgeCheckResponse(results=[KnowledgeCheckResultModel.of(r) for r in found])


@router.get("/datasets")
async def list_knowledge_datasets_staff(staff: Staff) -> KnowledgeDatasetsResponse:
    """The thirty DME datasets, scored."""
    staff.require(STAFF_READ)
    return KnowledgeDatasetsResponse(datasets=[KnowledgeDatasetModel.of(d) for d in DATASETS])


@router.get("/sources")
async def list_knowledge_sources(staff: Staff, runtime: Runtime) -> KnowledgeSourcesResponse:
    staff.require(STAFF_READ)
    views = await _library(staff, runtime).sources()
    return KnowledgeSourcesResponse(sources=[KnowledgeSourceModel.of(v) for v in views])


@router.get("/sources/{code}")
async def get_knowledge_source(code: str, staff: Staff, runtime: Runtime) -> KnowledgeSourceModel:
    staff.require(STAFF_READ)
    return KnowledgeSourceModel.of(await _library(staff, runtime).source(code))


@router.put("/sources/{code}")
async def change_knowledge_source(
    code: str, body: KnowledgeSourceBody, staff: Staff, runtime: Runtime
) -> KnowledgeSourceModel:
    staff.require(STAFF_MANAGE)
    view = await _library(staff, runtime).update_source(
        code, url=body.url, active=body.active, auto_check=body.auto_check, by=staff.email
    )
    await _audit(
        staff,
        "knowledge.source_changed",
        code,
        f"active={body.active} auto_check={body.auto_check}",
    )
    return KnowledgeSourceModel.of(view)


@router.get("/sources/{code}/releases")
async def list_knowledge_releases(
    code: str, staff: Staff, runtime: Runtime, limit: Limit = 50, offset: Offset = 0
) -> KnowledgeReleasesResponse:
    staff.require(STAFF_READ)
    rows, total = await _library(staff, runtime).releases(code, limit=limit, offset=offset)
    return KnowledgeReleasesResponse(
        releases=[KnowledgeReleaseModel.of(r) for r in rows], total=total
    )


def _decoded(text: str) -> bytes:
    try:
        data = base64.b64decode(text, validate=True)
    except binascii.Error, ValueError:
        raise ValidationError("the file could not be read") from None
    if len(data) > MAX_UPLOAD:
        raise ValidationError(
            "the file is larger than 30 MB: read it from the source's address instead"
        )
    return data


@router.post("/sources/{code}/releases/upload")
async def upload_knowledge_release(
    code: str, body: KnowledgeUploadBody, staff: Staff, runtime: Runtime
) -> KnowledgeReleaseDetailModel:
    """A file staff downloaded from the publisher, read into a release that waits for
    approval."""
    staff.require(STAFF_MANAGE)
    library = _library(staff, runtime)
    release = await library.load_file(
        code,
        _decoded(body.data),
        body.file_name,
        by=staff.email,
        version=body.version,
        effective_from=body.effective_from,
        note=body.note,
    )
    await _audit(staff, "knowledge.release_loaded", f"{code} {release.version}", body.note)
    found, change = await library.release(release.id)
    return KnowledgeReleaseDetailModel(
        release=KnowledgeReleaseModel.of(found),
        change=KnowledgeChangeModel.of(change) if change else None,
    )


@router.post("/sources/{code}/releases/fetch")
async def fetch_knowledge_release(
    code: str, body: KnowledgeFetchBody, staff: Staff, runtime: Runtime
) -> KnowledgeReleaseDetailModel:
    """Read the source's file from its address now, into a release that waits for
    approval."""
    staff.require(STAFF_MANAGE)
    library = _library(staff, runtime)
    release = await library.fetch(
        code,
        by=staff.email,
        version=body.version,
        effective_from=body.effective_from,
        note=body.note,
    )
    await _audit(staff, "knowledge.release_fetched", f"{code} {release.version}", body.note)
    found, change = await library.release(release.id)
    return KnowledgeReleaseDetailModel(
        release=KnowledgeReleaseModel.of(found),
        change=KnowledgeChangeModel.of(change) if change else None,
    )


@router.post("/sources/{code}/rollback")
async def roll_back_knowledge_source(
    code: str, body: KnowledgeRollbackBody, staff: Staff, runtime: Runtime
) -> KnowledgeReleaseModel:
    """Publish again the release the published one replaced."""
    staff.require(STAFF_MANAGE)
    restored = await _library(staff, runtime).roll_back(code, by=staff.email, reason=body.reason)
    await _audit(staff, "knowledge.rolled_back", f"{code} {restored.version}", body.reason)
    return KnowledgeReleaseModel.of(restored)


@router.get("/releases/{release_id}")
async def get_knowledge_release(
    release_id: UUID, staff: Staff, runtime: Runtime
) -> KnowledgeReleaseDetailModel:
    staff.require(STAFF_READ)
    release, change = await _library(staff, runtime).release(release_id)
    return KnowledgeReleaseDetailModel(
        release=KnowledgeReleaseModel.of(release),
        change=KnowledgeChangeModel.of(change) if change else None,
    )


@router.get("/releases/{release_id}/items")
async def list_knowledge_items(
    release_id: UUID,
    staff: Staff,
    runtime: Runtime,
    q: Text = "",
    limit: Limit = 50,
    offset: Offset = 0,
) -> KnowledgeItemsResponse:
    staff.require(STAFF_READ)
    library = _library(staff, runtime)
    release, _ = await library.release(release_id)
    rows, total = await library.items(release_id, query=q, limit=limit, offset=offset)
    return KnowledgeItemsResponse(
        items=[KnowledgeItemModel.of(i) for i in rows],
        total=total,
        release=KnowledgeReleaseModel.of(release),
    )


@router.get("/releases/{release_id}/items/{item_key}")
async def get_knowledge_item(
    release_id: UUID, item_key: str, staff: Staff, runtime: Runtime
) -> KnowledgeItemModel:
    staff.require(STAFF_READ)
    found = await _library(staff, runtime).item(release_id, item_key)
    return KnowledgeItemModel.of(found, text_limit=400_000)


@router.post("/releases/{release_id}/impact")
async def assess_knowledge_impact(
    release_id: UUID, staff: Staff, runtime: Runtime
) -> KnowledgeChangeModel:
    """Which organizations' rules and open orders name a changed code or policy, read
    through rules' and orders' own services. Ids and counts only."""
    staff.require(STAFF_MANAGE)
    change = await _library(staff, runtime).assess_impact(release_id)
    await _audit(staff, "knowledge.impact_assessed", str(release_id), "")
    return KnowledgeChangeModel.of(change)


@router.post("/releases/{release_id}/approve")
async def approve_knowledge_release(
    release_id: UUID, body: KnowledgeDecisionBody, staff: Staff, runtime: Runtime
) -> KnowledgeReleaseModel:
    staff.require(STAFF_MANAGE)
    approved = await _library(staff, runtime).approve(release_id, by=staff.email, note=body.note)
    await _audit(
        staff, "knowledge.release_approved", f"{approved.source_code} {approved.version}", body.note
    )
    return KnowledgeReleaseModel.of(approved)


@router.post("/releases/{release_id}/reject")
async def reject_knowledge_release(
    release_id: UUID, body: KnowledgeDecisionBody, staff: Staff, runtime: Runtime
) -> KnowledgeReleaseModel:
    staff.require(STAFF_MANAGE)
    rejected = await _library(staff, runtime).reject(release_id, by=staff.email, note=body.note)
    await _audit(
        staff, "knowledge.release_rejected", f"{rejected.source_code} {rejected.version}", body.note
    )
    return KnowledgeReleaseModel.of(rejected)


@router.post("/releases/{release_id}/publish")
async def publish_knowledge_release(
    release_id: UUID, body: KnowledgePublishBody, staff: Staff, runtime: Runtime
) -> KnowledgeReleaseModel:
    """An approved release goes into use from its effective date; every organization sees it
    among the library's updates. The release it replaces is kept for a rollback."""
    staff.require(STAFF_MANAGE)
    published = await _library(staff, runtime).publish(
        release_id, by=staff.email, effective_from=body.effective_from
    )
    await _audit(
        staff,
        "knowledge.release_published",
        f"{published.source_code} {published.version}",
        body.note,
    )
    return KnowledgeReleaseModel.of(published)


@router.get("/search")
async def search_knowledge_library(
    staff: Staff,
    runtime: Runtime,
    q: Text = "",
    payer: Text = "",
    hcpcs: Annotated[str, Query(max_length=5)] = "",
    jurisdiction: Text = "",
    date_of_service: date | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    state: Annotated[str, Query(max_length=2)] = "",
) -> KnowledgeSearchResponse:
    """Policy search over the library's published policies (no organization's own)."""
    staff.require(STAFF_READ)
    search = await runtime.search(staff.platform, None)
    answer = await search.search(
        q,
        SearchFilter(
            payer=payer,
            hcpcs=hcpcs,
            jurisdiction=jurisdiction,
            date_of_service=date_of_service,
            state=state,
        ),
        limit=limit,
    )
    return KnowledgeSearchResponse(
        hits=[KnowledgeHitModel.of(h) for h in answer.hits],
        vectors=answer.vectors,
        ranker=answer.ranker,
    )
