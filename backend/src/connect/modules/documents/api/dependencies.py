"""Composition root for the document routes.

The host builds one `DocumentsRuntime` per process. It says where the bytes are kept and
where the lists of values come from, so this module imports no other module but
`reference`'s types.
"""

from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.documents.application.ports import (
    DeactivationGuard,
    FileStore,
    ListSource,
    Mailer,
    OrderDocumentNotice,
    RecipientCheck,
    TextLayer,
)
from connect.modules.documents.application.service import DocumentService
from connect.modules.documents.infrastructure.manage_repository import SqlManageStore
from connect.modules.documents.infrastructure.repository import SqlDocumentStore
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.permissions import granted_level
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import DOCUMENTS_ORIGINALS_SEE, Level
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class DocumentsRuntime:
    # Where the bytes are kept. The same store Intake keeps its faxes in.
    files: FileStore
    # The lists a document's kind is checked against, on the tenant's session.
    lists: Callable[[AsyncSession], ListSource]
    # The whole service on a tenant's session, with what it asks of other modules (the
    # rules on deactivating, the notice on an order's new document, the mail sender and
    # the text layer). Without it, `documents_on` with none of them.
    service: Callable[[AsyncSession], DocumentService] | None = None


@dataclass(frozen=True, slots=True)
class DocumentsClient:
    """Documents for one signed-in person of one organization."""

    tenant_id: UUID
    user_id: UUID
    documents: DocumentService


class GrantedOriginals:
    """`documents.originals.see` as the person's grants in the organization's own
    database say (D35): the same rule as a route's permission check."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def allowed(self, tenant_id: UUID, user_id: UUID) -> bool:
        return await granted_level(self._session, user_id, DOCUMENTS_ORIGINALS_SEE) >= Level.READ


def documents_on(
    session: AsyncSession,
    files: FileStore,
    lists: ListSource,
    *,
    guards: Sequence[DeactivationGuard] = (),
    notices: OrderDocumentNotice | None = None,
    text: TextLayer | None = None,
    mailer: Mailer | None = None,
    recipients: RecipientCheck | None = None,
) -> DocumentService:
    """The document service on a tenant's session, with the check and the audit log a
    version from before a redaction needs, and the settings, history, zips and search
    index kept by documents itself."""
    return DocumentService(
        SqlDocumentStore(session),
        files,
        lists,
        originals=GrantedOriginals(session),
        audit=SqlAuditLog(session),
        manage=SqlManageStore(session),
        guards=guards,
        notices=notices,
        text=text,
        mailer=mailer,
        recipients=recipients,
    )


def get_documents_runtime(request: Request) -> DocumentsRuntime:
    runtime = getattr(request.app.state, "documents", None)
    if not isinstance(runtime, DocumentsRuntime):
        raise ServiceUnavailableError("documents are not configured")
    return runtime


async def get_documents(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[DocumentsRuntime, Depends(get_documents_runtime)],
) -> AsyncIterator[DocumentsClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use documents")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield DocumentsClient(
                tenant_id=tenant_id,
                user_id=principal.user_id,
                documents=(
                    runtime.service(session)
                    if runtime.service is not None
                    else documents_on(session, runtime.files, runtime.lists(session))
                ),
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise
