"""The shared library's use cases, for staff: the sources, loading a release from a file or
the source's address, the change against the published release and its impact, approving,
publishing, rejecting and rolling back; and the weekly jobs' record of their releases.

Who may do it is decided before the call (the staff permission `knowledge.manage`, written to
the staff audit log by the route). The rule that never bends is here: a loader's release is
pending until staff approve it, and only an approved release is published.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from uuid import UUID, uuid4

import structlog

from connect.modules.knowledge.application.ports import (
    DatasetParser,
    Embedder,
    Fetch,
    ImpactReader,
    LibraryStore,
    NeedsAuthorizedAccess,
    ParsedRelease,
    ProposalDrafter,
    PublishNotifier,
    SnapshotStore,
    TermsStore,
)
from connect.modules.knowledge.domain.library import (
    SOURCES,
    Change,
    Diff,
    Impact,
    Item,
    Release,
    Source,
    SourceInfo,
    affected_keys,
    approve,
    check_url,
    clean_items,
    clean_note,
    clean_version,
    codes_and_policies,
    diff,
    items_checksum,
    publish,
    reject,
    roll_back,
    source_info,
    supersede,
)
from connect.modules.knowledge.domain.passages import Passage, chunk
from connect.modules.knowledge.domain.terms import (
    CPT_LICENCE,
    TermsAcceptance,
    accept,
    may_fetch,
    strip_cpt,
    withdraw,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.time import utcnow

log = structlog.get_logger()

MAX_PAGE = 200
MAX_FILE = 800 * 1024 * 1024
EMBED_BATCH = 64


@dataclass(frozen=True, slots=True)
class SourceView:
    source: Source
    info: SourceInfo
    published: Release | None
    pending: int
    terms: TermsAcceptance | None = None
    """The current acceptance of its terms, when it has terms to accept."""


@dataclass(frozen=True, slots=True)
class CheckResult:
    """What the scheduled source check did with one source."""

    code: str
    outcome: str
    """`loaded` (a new release waits for approval), `same` (no change), `skipped`, `failed`."""
    detail: str = ""
    release_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class FollowUp:
    """What happened after a publish: organizations told and rule proposals drafted."""

    told: int = 0
    drafted: int = 0


def _file_name(url: str) -> str:
    return url.split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1][-200:] or "download"


def _content_type(file_name: str) -> str:
    lower = file_name.lower()
    if lower.endswith(".zip"):
        return "application/zip"
    if lower.endswith(".json"):
        return "application/json"
    if lower.endswith((".csv", ".txt")):
        return "text/plain"
    return "application/octet-stream"


def snapshot_of(items: Sequence[Item]) -> bytes:
    """A release's items as JSON lines: the snapshot a job's release keeps."""
    lines = [
        json.dumps(
            {
                "key": i.key,
                "title": i.title,
                "body": i.body,
                "text": i.text,
                "hcpcs": list(i.hcpcs),
                "payer": i.payer,
                "jurisdiction": i.jurisdiction,
                "effective_from": i.effective_from.isoformat() if i.effective_from else None,
                "effective_to": i.effective_to.isoformat() if i.effective_to else None,
            },
            sort_keys=True,
            default=str,
            ensure_ascii=False,
        )
        for i in items
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


async def embed_all(embedder: Embedder | None, texts: Sequence[str]) -> list[tuple[float, ...]]:
    """Vectors for each text, or empty ones when no embedding model is set up."""
    if embedder is None or not texts:
        return [() for _ in texts]
    found: list[tuple[float, ...]] = []
    for start in range(0, len(texts), EMBED_BATCH):
        batch = list(texts[start : start + EMBED_BATCH])
        vectors = await asyncio.to_thread(embedder.embed, batch)
        found.extend(tuple(float(v) for v in vector) for vector in vectors)
    return found


async def passages_of(
    release: Release, info: SourceInfo, items: Sequence[Item], embedder: Embedder | None
) -> list[Passage]:
    """The policy text of a release's items in passages, each with its citation."""
    pending: list[Passage] = []
    for item in items:
        if not item.text:
            continue
        name = item.title or item.key
        citation = f"{name} ({item.key}), {info.name}, version {release.version}, {info.publisher}"
        for ordinal, piece in enumerate(chunk(item.text)):
            pending.append(
                Passage(
                    key=f"{release.id}:{item.key}:{ordinal}"[:300],
                    scope="public",
                    origin_id=release.id,
                    item_key=item.key,
                    ordinal=ordinal,
                    title=name[:1000],
                    text=piece,
                    citation=citation[:500],
                    hcpcs=item.hcpcs,
                    payer=item.payer,
                    jurisdiction=item.jurisdiction,
                    effective_from=item.effective_from or release.effective_from,
                    effective_to=item.effective_to,
                )
            )
    vectors = await embed_all(embedder, [f"{p.title}\n{p.text}" for p in pending])
    return [replace(p, embedding=v) for p, v in zip(pending, vectors, strict=True)]


class LibraryService:
    def __init__(
        self,
        store: LibraryStore,
        *,
        parsers: Mapping[str, DatasetParser],
        snapshots: SnapshotStore | None = None,
        fetch: Fetch | None = None,
        impact: ImpactReader | None = None,
        embedder: Embedder | None = None,
        terms: TermsStore | None = None,
        notifier: PublishNotifier | None = None,
        drafter: ProposalDrafter | None = None,
        require_terms: bool = False,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._terms = terms
        # On (`CONNECT_KNOWLEDGE_JOBS_REQUIRE_TERMS`): a source with terms is not fetched until
        # a named staff member accepts them. Off (default): fetching works as before; the
        # acceptance is still kept and shown.
        self._require_terms = require_terms
        self._notifier = notifier
        self._drafter = drafter
        self._store = store
        self._parsers = parsers
        self._snapshots = snapshots
        self._fetch = fetch
        self._impact = impact
        self._embedder = embedder
        self._now = now
        self._new_id = new_id

    # ---- reading -----------------------------------------------------------------------

    async def _current_terms(self, code: str) -> TermsAcceptance | None:
        if self._terms is None:
            return None
        return await self._terms.current(code)

    async def sources(self) -> list[SourceView]:
        kept = {s.code: s for s in await self._store.sources()}
        for code, info in SOURCES.items():
            if code not in kept:
                await self._store.ensure_source(info)
        kept = {s.code: s for s in await self._store.sources()}
        pending = await self._store.pending_counts()
        found: list[SourceView] = []
        for code, info in SOURCES.items():
            source = kept.get(code)
            if source is None:
                continue
            found.append(
                SourceView(
                    source,
                    info,
                    await self._store.published(code),
                    pending.get(code, 0),
                    await self._current_terms(code) if info.terms_required else None,
                )
            )
        return found

    async def source(self, code: str) -> SourceView:
        info = source_info(code)
        source = await self._store.source(info.code)
        if source is None:
            await self._store.ensure_source(info)
            source = await self._store.source(info.code)
        if source is None:
            raise NotFoundError("that source is not in the library")
        pending = await self._store.pending_counts()
        return SourceView(
            source,
            info,
            await self._store.published(info.code),
            pending.get(info.code, 0),
            await self._current_terms(info.code) if info.terms_required else None,
        )

    # ---- terms and licences ------------------------------------------------------------

    def _terms_store(self) -> TermsStore:
        if self._terms is None:
            raise ServiceUnavailableError("terms acceptance is not set up here")
        return self._terms

    async def terms(self) -> list[TermsAcceptance]:
        return await self._terms_store().all()

    async def accept_terms(
        self, code: str, *, by: UUID, by_name: str, note: str
    ) -> TermsAcceptance:
        """A named staff member accepts a source's terms (or records a held licence). The
        acceptance is kept with who and when; the source may be fetched from then on."""
        store = self._terms_store()
        made = accept(
            code.strip(),
            new_id=self._new_id(),
            by=by,
            by_name=by_name,
            at=self._now(),
            note=note,
            current=await store.current(code.strip()),
        )
        await store.add(made)
        return made

    async def withdraw_terms(
        self, acceptance_id: UUID, *, by: UUID, by_name: str, note: str
    ) -> TermsAcceptance:
        store = self._terms_store()
        found = await store.acceptance(acceptance_id)
        if found is None:
            raise NotFoundError("that acceptance is not recorded")
        done = withdraw(found, by=by, by_name=by_name, at=self._now(), note=note)
        await store.save(done)
        return done

    async def _without_cpt(
        self, info: SourceInfo, items: Sequence[Item]
    ) -> tuple[Sequence[Item], str]:
        """CPT text is licensed-only: without a recorded CPT licence it is taken out."""
        if not info.may_hold_cpt:
            return items, ""
        if await self._current_terms(CPT_LICENCE) is not None:
            return items, ""
        kept, taken = strip_cpt(items)
        if not taken:
            return kept, ""
        return kept, f"{taken} CPT lines or fields taken out: no CPT licence is recorded."

    async def releases(
        self, code: str, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[Release], int]:
        info = source_info(code)
        return await self._store.releases(
            info.code, limit=max(1, min(limit, MAX_PAGE)), offset=max(0, offset)
        )

    async def release(self, release_id: UUID) -> tuple[Release, Change | None]:
        found = await self._store.release(release_id)
        if found is None:
            raise NotFoundError("that release is not in the library")
        return found, await self._store.change_of(found.id)

    async def items(
        self, release_id: UUID, *, query: str = "", limit: int = 50, offset: int = 0
    ) -> tuple[list[Item], int]:
        await self.release(release_id)
        return await self._store.items(
            release_id,
            query=" ".join(query.split())[:100],
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def item(self, release_id: UUID, key: str) -> Item:
        found = await self._store.item(release_id, key)
        if found is None:
            raise NotFoundError("that row is not in the release")
        return found

    async def published_items(
        self, code: str, *, query: str = "", limit: int = 50, offset: int = 0
    ) -> tuple[Release | None, list[Item], int]:
        """The rows of a source's published release (what other modules look up)."""
        info = source_info(code)
        release = await self._store.published(info.code)
        if release is None:
            return None, [], 0
        rows, total = await self.items(release.id, query=query, limit=limit, offset=offset)
        return release, rows, total

    async def related(self, key: str) -> list[tuple[str, str, str, str]]:
        """An LCD's billing and coding articles, or an article's LCDs, in the published
        releases: (source, key, title, relation)."""
        wanted = key.strip().upper()[:200]
        found: list[tuple[str, str, str, str]] = []
        articles = await self._store.published("cms_articles")
        lcds = await self._store.published("cms_lcd")
        if articles is not None:
            for item in await self._store.items_relating(articles.id, wanted):
                found.append(("cms_articles", item.key, item.title, "article of this LCD"))
            article = await self._store.item(articles.id, wanted)
            if article is not None:
                raw = article.body.get("related_lcds") or []
                names = [str(v) for v in raw] if isinstance(raw, list) else []
                for lcd in names:
                    row = await self._store.item(lcds.id, lcd) if lcds is not None else None
                    found.append(("cms_lcd", lcd, row.title if row else "", "LCD of this article"))
        return found

    async def changes(
        self, *, published_only: bool = True, limit: int = 50, offset: int = 0
    ) -> tuple[list[Change], int]:
        return await self._store.changes(
            published_only=published_only,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    # ---- the catalogue -----------------------------------------------------------------

    async def update_source(
        self, code: str, *, url: str, active: bool, auto_check: bool, by: str
    ) -> SourceView:
        view = await self.source(code)
        await self._store.save_source(
            replace(
                view.source,
                url=check_url(url),
                active=active,
                auto_check=auto_check,
                updated_at=self._now(),
                updated_by=by,
            )
        )
        return await self.source(code)

    # ---- loading -----------------------------------------------------------------------

    def _parser(self, info: SourceInfo) -> DatasetParser:
        parser = self._parsers.get(info.loader)
        if parser is None:
            raise ValidationError("this source is recorded by its weekly job, not loaded by hand")
        return parser

    async def load_file(
        self,
        code: str,
        data: bytes,
        file_name: str,
        *,
        by: str,
        version: str = "",
        effective_from: date | None = None,
        note: str = "",
    ) -> Release:
        """Read a file into a new release, waiting for approval, with its change against
        the published release."""
        view = await self.source(code)
        if not view.source.active:
            raise ConflictError("this source is switched off")
        if not data:
            raise ValidationError("the file is empty")
        if len(data) > MAX_FILE:
            raise ValidationError("the file is larger than the library takes")
        parser = self._parser(view.info)
        try:
            parsed: ParsedRelease = await asyncio.to_thread(parser.parse, data, file_name)
        except NeedsAuthorizedAccess as error:
            raise ServiceUnavailableError(str(error)) from error
        except (ValueError, KeyError) as error:
            raise ValidationError(f"the file could not be read: {error}") from error
        stripped, cpt_note = await self._without_cpt(view.info, parsed.items)
        items = clean_items(stripped)
        if not items:
            raise ValidationError("the file holds no rows this source keeps")
        checksum = items_checksum(items)
        same = await self._store.same_file(view.info.code, checksum)
        if same is not None:
            raise ConflictError(f"this file is already release {same.version}")
        release_id = self._new_id()
        name = file_name[-300:]
        snapshot_key, snapshot_note = await self._snapshot(
            f"knowledge/{view.info.code}/{release_id}/{_file_name(name)}", data, name
        )
        published = await self._store.published(view.info.code)
        release = Release(
            id=release_id,
            source_code=view.info.code,
            version=clean_version(version or parsed.version or self._now().date().isoformat()),
            retrieved_at=self._now(),
            sha256=checksum,
            state="pending",
            recorded_by=by[:200],
            effective_from=effective_from or parsed.effective_from,
            file_name=name,
            snapshot_key=snapshot_key,
            licence_note=view.info.licence_note,
            item_count=len(items),
            previous_id=published.id if published else None,
            note=clean_note(
                " ".join(x for x in (note, parsed.note, snapshot_note, cpt_note) if x)[:1000]
            ),
        )
        await self._store.add_release(release, items)
        await self._store.add_change(
            Change(
                id=self._new_id(),
                source_code=release.source_code,
                release_id=release.id,
                kind="release",
                diff=await self._diff(published, items),
                state="pending",
                created_at=self._now(),
                created_by=release.recorded_by,
                previous_release_id=release.previous_id,
            )
        )
        return release

    async def fetch(
        self,
        code: str,
        *,
        by: str,
        version: str = "",
        effective_from: date | None = None,
        note: str = "",
    ) -> Release:
        """Read the source's file from its address, then load it as `load_file` does."""
        view = await self.source(code)
        if self._require_terms:
            may_fetch(view.info.code, view.terms)
        if view.info.access == "needs_authorized_access":
            raise ServiceUnavailableError(
                f"{view.info.name} needs authorized access, which is not set up:"
                f" {view.info.licence_note}"
            )
        url = view.source.url.strip()
        if not url:
            raise ValidationError("this source has no address to read; upload its file")
        if self._fetch is None:
            raise ServiceUnavailableError("reading sources from the web is not set up here")
        data = await self._fetch(url)
        return await self.load_file(
            code,
            data,
            _file_name(url),
            by=by,
            version=version,
            effective_from=effective_from,
            note=note,
        )

    async def _snapshot(self, key: str, data: bytes, file_name: str) -> tuple[str, str]:
        if self._snapshots is None:
            return "", "Snapshot not kept: no blob storage here."
        try:
            await self._snapshots.put(key=key, data=data, content_type=_content_type(file_name))
        except Exception:  # Storage that is not connected must not lose the release.
            log.warning("knowledge.snapshot_not_kept", key=key)
            return "", "Snapshot not kept: blob storage did not answer."
        return key, ""

    async def _diff(self, published: Release | None, items: Sequence[Item]) -> Diff:
        before = await self._store.fingerprints(published.id) if published else {}
        return diff(before, {i.key: i.fingerprint() for i in items})

    async def record_job_release(
        self,
        code: str,
        items: Sequence[Item],
        *,
        job: str,
        version: str,
        effective_from: date | None,
        file_name: str,
    ) -> Release | None:
        """A weekly job read its file and put the data into use (as it always has): the
        library records the release as published, with its change. None when the job read
        the same file as the release already recorded."""
        info = source_info(code)
        stripped, cpt_note = await self._without_cpt(info, items)
        cleaned = clean_items(stripped)
        checksum = items_checksum(cleaned)
        if await self._store.same_file(info.code, checksum) is not None:
            return None
        release_id = self._new_id()
        snapshot_key, snapshot_note = await self._snapshot(
            f"knowledge/{info.code}/{release_id}/items.jsonl", snapshot_of(cleaned), "items.jsonl"
        )
        now = self._now()
        published = await self._store.published(info.code, lock=True)
        change_diff = await self._diff(published, cleaned)
        if published is not None:
            await self._store.save_release(supersede(published))
            await self._store.remove_passages(published.id)
        release = Release(
            id=release_id,
            source_code=info.code,
            version=clean_version(version),
            retrieved_at=now,
            sha256=checksum,
            state="published",
            recorded_by=f"job:{job}"[:200],
            effective_from=effective_from,
            file_name=file_name[-300:],
            snapshot_key=snapshot_key,
            licence_note=info.licence_note,
            item_count=len(cleaned),
            previous_id=published.id if published else None,
            published_by=f"job:{job}"[:200],
            published_at=now,
            note=clean_note(
                f"Put into use by the weekly job {job}. {snapshot_note} {cpt_note}".strip()
            ),
        )
        await self._store.add_release(release, cleaned)
        await self._store.add_change(
            Change(
                id=self._new_id(),
                source_code=info.code,
                release_id=release.id,
                kind="release",
                diff=change_diff,
                state="recorded",
                created_at=now,
                created_by=release.recorded_by,
                previous_release_id=release.previous_id,
            )
        )
        if info.policy_text:
            await self._store.replace_passages(
                release.id, await passages_of(release, info, cleaned, self._embedder)
            )
        return release

    # ---- the change and its impact -----------------------------------------------------

    async def assess_impact(self, release_id: UUID) -> Change:
        release, change = await self.release(release_id)
        if change is None:
            raise NotFoundError("that release has no change to assess")
        if self._impact is None:
            raise ServiceUnavailableError("impact is not set up here")
        keys = affected_keys(change.diff)
        items = await self._store.items_by_key(release.id, keys)
        if change.previous_release_id is not None:
            items += await self._store.items_by_key(change.previous_release_id, keys)
        codes, policies = codes_and_policies(items, keys)
        organizations = await self._impact.assess(codes, policies, source=release.source_code)
        assessed = replace(
            change,
            impact=Impact(
                assessed_at=self._now(),
                codes=codes,
                policies=policies,
                organizations=tuple(organizations),
            ),
        )
        await self._store.save_change(assessed)
        return assessed

    # ---- deciding ----------------------------------------------------------------------

    async def _decidable(self, release_id: UUID) -> tuple[Release, Change]:
        release = await self._store.release(release_id, lock=True)
        if release is None:
            raise NotFoundError("that release is not in the library")
        change = await self._store.change_of(release.id)
        if change is None:
            raise NotFoundError("that release has no change")
        return release, change

    async def approve(self, release_id: UUID, *, by: str, note: str = "") -> Release:
        release, change = await self._decidable(release_id)
        now = self._now()
        approved = approve(release, by=by, at=now, note=note)
        await self._store.save_release(approved)
        await self._store.save_change(
            replace(
                change, state="approved", decided_by=by, decided_at=now, note=approved.decided_note
            )
        )
        return approved

    async def reject(self, release_id: UUID, *, by: str, note: str) -> Release:
        release, change = await self._decidable(release_id)
        now = self._now()
        rejected = reject(release, by=by, at=now, note=note)
        await self._store.save_release(rejected)
        await self._store.save_change(
            replace(
                change, state="rejected", decided_by=by, decided_at=now, note=rejected.decided_note
            )
        )
        return rejected

    async def publish(
        self, release_id: UUID, *, by: str, effective_from: date | None = None
    ) -> Release:
        """The approved release goes into use; the one before it is superseded and kept, so
        it can be published again by a rollback."""
        release, change = await self._decidable(release_id)
        now = self._now()
        published = publish(release, by=by, at=now, effective_from=effective_from)
        current = await self._store.published(release.source_code, lock=True)
        if current is not None:
            await self._store.save_release(supersede(current))
            await self._store.remove_passages(current.id)
            published = replace(published, previous_id=current.id)
        await self._store.save_release(published)
        await self._store.save_change(
            replace(
                change,
                state="published",
                decided_by=by,
                decided_at=now,
                previous_release_id=published.previous_id,
            )
        )
        await self._index(published)
        await self.follow_up(published.id)
        return published

    async def follow_up(self, release_id: UUID) -> FollowUp:
        """After a publish: every active organization is told (a work item), and each
        organization whose rules a changed policy touches gets a rule proposal drafted from
        the new text, for its own people to test and approve. Neither ever stops the
        publish: a failure is logged."""
        release, change = await self.release(release_id)
        if change is None or release.state != "published":
            return FollowUp()
        told = 0
        drafted = 0
        info = SOURCES.get(release.source_code)
        if self._notifier is not None:
            try:
                told = await self._notifier.published(
                    change, info.name if info else release.source_code, release.version
                )
            except Exception:  # Telling organizations must not undo the publish.
                log.warning("knowledge.notify_failed", release_id=str(release.id))
        if self._drafter is not None and info is not None and info.policy_text:
            if change.impact is None and self._impact is not None:
                try:
                    change = await self.assess_impact(release.id)
                except Exception:
                    log.warning("knowledge.impact_failed", release_id=str(release.id))
            impact = change.impact
            if impact is not None:
                drafted = await self._draft_proposals(release, impact)
        return FollowUp(told=told, drafted=drafted)

    async def _draft_proposals(self, release: Release, impact: Impact) -> int:
        assert self._drafter is not None
        drafted = 0
        texts = {
            i.key: i
            for i in await self._store.items_by_key(release.id, impact.policies)
            if i.text.strip()
        }
        for org in impact.organizations:
            if not org.rules:
                continue
            for key, item in texts.items():
                cited = any(key.upper() in r.why.upper() for r in org.rules)
                named = any(c in item.hcpcs for c in impact.codes)
                if not (cited or named):
                    continue
                scope = {"hcpcs": item.hcpcs[0]} if len(item.hcpcs) == 1 else {}
                try:
                    made = await self._drafter.draft(org.tenant_id, release.id, key, scope)
                except Exception:  # One organization must not stop the others.
                    log.warning("knowledge.draft_failed", tenant_id=str(org.tenant_id))
                    continue
                if made is not None:
                    drafted += 1
        return drafted

    # ---- the scheduled source check ------------------------------------------------------

    async def check_sources(self, *, by: str = "job:check-knowledge-sources") -> list[CheckResult]:
        """Each switched-on source set to "check automatically" is read from its address
        into a release that waits for staff approval, as a staff fetch would. A source whose
        file has not changed, that needs authorized access, whose terms are not accepted or
        that has no loader is skipped and says why."""
        found: list[CheckResult] = []
        for view in await self.sources():
            code = view.info.code
            if not (view.source.active and view.source.auto_check):
                continue
            if not view.info.loader or view.info.access != "public":
                found.append(CheckResult(code, "skipped", "not read from an address"))
                continue
            try:
                release = await self.fetch(code, by=by, note="Read by the scheduled source check.")
            except ConflictError as error:
                same = "already release" in error.message
                found.append(CheckResult(code, "same" if same else "skipped", error.message))
                continue
            except Exception as error:  # One source must not stop the others.
                log.warning("knowledge.source_check_failed", source=code)
                found.append(CheckResult(code, "failed", type(error).__name__))
                continue
            found.append(CheckResult(code, "loaded", release.version, release.id))
        return found

    async def roll_back(self, code: str, *, by: str, reason: str) -> Release:
        """Go back to the release the published one replaced."""
        info = source_info(code)
        if not reason.strip():
            raise ValidationError("say why the release is rolled back")
        current = await self._store.published(info.code, lock=True)
        if current is None:
            raise ConflictError("this source has no published release")
        previous = (
            await self._store.release(current.previous_id, lock=True)
            if current.previous_id
            else None
        )
        undone, restored = roll_back(current, previous)
        now = self._now()
        await self._store.save_release(replace(undone, decided_note=clean_note(reason)))
        await self._store.remove_passages(undone.id)
        await self._store.save_release(restored)
        before = await self._store.fingerprints(undone.id)
        after = await self._store.fingerprints(restored.id)
        await self._store.add_change(
            Change(
                id=self._new_id(),
                source_code=info.code,
                release_id=restored.id,
                kind="rollback",
                diff=diff(before, after),
                state="published",
                created_at=now,
                created_by=by,
                previous_release_id=undone.id,
                decided_by=by,
                decided_at=now,
                note=clean_note(reason),
            )
        )
        await self._index(restored)
        return restored

    async def _index(self, release: Release) -> None:
        info = SOURCES.get(release.source_code)
        if info is None or not info.policy_text:
            return
        rows, _ = await self._store.items(release.id, query="", limit=10**6, offset=0)
        await self._store.replace_passages(
            release.id, await passages_of(release, info, rows, self._embedder)
        )
