"""The shared knowledge library: public reference datasets as versioned releases.

Public data only (CMS, OIG, FDA): the same for every organization and no patient data, so it
lives in the shared platform database, like the eligibility payer catalogue (pl_0005) and the
FDA drug list (pl_0006). Owned by `modules/knowledge`.

- `knowledge_sources`: the catalogue of datasets (seeded here): publisher, kind, access
  (public, or needs authorized access), address, licence note, cadence, switched on or off.
- `knowledge_releases`: each time a dataset is read: version, effective dates, licence note,
  the checksum of its rows, the key of its raw snapshot in blob storage, and its state
  (pending, approved, published, superseded, rejected, rolled back). At most one release of a
  source is published.
- `knowledge_items`: a release's rows in a normal form, kept to compare releases and to look
  them up. LEIE rows keep no date of birth or street address.
- `knowledge_changes`: each release compared with the published one (added, removed and
  changed keys, with whole counts), its impact on organizations' rules and open orders (ids
  and counts only), and the staff decision. A rollback is a change too.
- `knowledge_passages`: the policy text of published releases in passages, with the payer,
  HCPCS codes, jurisdiction and dates policy search filters on, and an embedding as `real[]`.
  The pgvector adapter casts it to `vector` when the extension is installed; without it,
  search ranks in memory. No extension is created here.

Revision ID: pl_0009
Revises: pl_0008
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op

revision: str = "pl_0009"
down_revision: str | None = "pl_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SQL = """
CREATE TABLE public.knowledge_sources (
    code varchar(40) PRIMARY KEY CHECK (code ~ '^[a-z][a-z0-9_]{1,39}$'),
    name varchar(200) NOT NULL,
    publisher varchar(200) NOT NULL,
    kind varchar(40) NOT NULL CHECK (kind IN ('code_set', 'coverage_policy', 'required_list',
        'exclusion_list', 'competitive_bidding', 'device', 'recall', 'product_classification')),
    access varchar(30) NOT NULL CHECK (access IN ('public', 'needs_authorized_access')),
    url text NOT NULL DEFAULT '' CHECK (url = '' OR left(url, 8) = 'https://'),
    licence_note text NOT NULL DEFAULT '',
    cadence varchar(40) NOT NULL DEFAULT '',
    active boolean NOT NULL DEFAULT true,
    auto_check boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL DEFAULT now(),
    updated_by varchar(200) NOT NULL DEFAULT 'pl_0009'
);

CREATE TABLE public.knowledge_releases (
    id uuid PRIMARY KEY,
    source_code varchar(40) NOT NULL REFERENCES public.knowledge_sources (code),
    version varchar(100) NOT NULL,
    effective_from date,
    effective_to date,
    retrieved_at timestamptz NOT NULL,
    file_name varchar(300) NOT NULL DEFAULT '',
    sha256 varchar(64) NOT NULL,
    snapshot_key text NOT NULL DEFAULT '',
    licence_note text NOT NULL DEFAULT '',
    item_count integer NOT NULL DEFAULT 0 CHECK (item_count >= 0),
    state varchar(20) NOT NULL CHECK (state IN ('pending', 'approved', 'published',
        'superseded', 'rejected', 'rolled_back')),
    recorded_by varchar(200) NOT NULL,
    previous_id uuid REFERENCES public.knowledge_releases (id),
    approved_by varchar(200) NOT NULL DEFAULT '',
    approved_at timestamptz,
    published_by varchar(200) NOT NULL DEFAULT '',
    published_at timestamptz,
    decided_note varchar(1000) NOT NULL DEFAULT '',
    note varchar(1000) NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX knowledge_releases_one_published
    ON public.knowledge_releases (source_code) WHERE state = 'published';
CREATE INDEX knowledge_releases_source_idx
    ON public.knowledge_releases (source_code, retrieved_at DESC);
CREATE INDEX knowledge_releases_checksum_idx
    ON public.knowledge_releases (source_code, sha256);

CREATE TABLE public.knowledge_items (
    release_id uuid NOT NULL REFERENCES public.knowledge_releases (id),
    item_key varchar(200) NOT NULL,
    title varchar(1000) NOT NULL DEFAULT '',
    body jsonb NOT NULL DEFAULT '{}'::jsonb,
    text text NOT NULL DEFAULT '',
    hcpcs text[] NOT NULL DEFAULT '{}',
    payer varchar(100) NOT NULL DEFAULT '',
    jurisdiction varchar(1000) NOT NULL DEFAULT '',
    effective_from date,
    effective_to date,
    fingerprint varchar(64) NOT NULL,
    PRIMARY KEY (release_id, item_key)
);
CREATE INDEX knowledge_items_hcpcs_idx ON public.knowledge_items USING gin (hcpcs);

CREATE TABLE public.knowledge_changes (
    id uuid PRIMARY KEY,
    source_code varchar(40) NOT NULL REFERENCES public.knowledge_sources (code),
    release_id uuid NOT NULL REFERENCES public.knowledge_releases (id),
    previous_release_id uuid REFERENCES public.knowledge_releases (id),
    kind varchar(10) NOT NULL CHECK (kind IN ('release', 'rollback')),
    added jsonb NOT NULL DEFAULT '[]'::jsonb,
    removed jsonb NOT NULL DEFAULT '[]'::jsonb,
    changed jsonb NOT NULL DEFAULT '[]'::jsonb,
    added_count integer NOT NULL DEFAULT 0,
    removed_count integer NOT NULL DEFAULT 0,
    changed_count integer NOT NULL DEFAULT 0,
    impact jsonb,
    state varchar(20) NOT NULL CHECK (state IN ('pending', 'approved', 'published', 'rejected',
        'rolled_back', 'recorded')),
    created_at timestamptz NOT NULL,
    created_by varchar(200) NOT NULL,
    decided_by varchar(200) NOT NULL DEFAULT '',
    decided_at timestamptz,
    note varchar(1000) NOT NULL DEFAULT ''
);
CREATE INDEX knowledge_changes_release_idx ON public.knowledge_changes (release_id);
CREATE INDEX knowledge_changes_created_idx ON public.knowledge_changes (created_at DESC);

CREATE TABLE public.knowledge_passages (
    key varchar(300) PRIMARY KEY,
    release_id uuid NOT NULL REFERENCES public.knowledge_releases (id),
    item_key varchar(200) NOT NULL,
    ordinal integer NOT NULL,
    title varchar(1000) NOT NULL DEFAULT '',
    text text NOT NULL,
    citation varchar(500) NOT NULL DEFAULT '',
    hcpcs text[] NOT NULL DEFAULT '{}',
    payer varchar(100) NOT NULL DEFAULT '',
    jurisdiction varchar(1000) NOT NULL DEFAULT '',
    effective_from date,
    effective_to date,
    embedding real[] NOT NULL DEFAULT '{}'
);
CREATE INDEX knowledge_passages_release_idx ON public.knowledge_passages (release_id);
CREATE INDEX knowledge_passages_hcpcs_idx ON public.knowledge_passages USING gin (hcpcs);

GRANT SELECT, INSERT, UPDATE ON public.knowledge_sources, public.knowledge_releases,
    public.knowledge_changes TO connect_app;
GRANT SELECT, INSERT ON public.knowledge_items TO connect_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.knowledge_passages TO connect_app;
"""

_CMS = (
    "US government work, public domain. CPT codes and descriptions that appear in some CMS"
    " files are AMA copyright and need an AMA licence before use in a product."
)
_PA = (
    "https://www.cms.gov/research-statistics-data-and-systems/monitoring-programs/"
    "medicare-ffs-compliance-programs/dmepos/prior-authorization-process-for-certain-"
    "durable-medical-equipment-prosthetic-orthotics-supplies-items"
)
_MCD = "https://downloads.cms.gov/medicare-coverage-database/downloads/exports/"

_SOURCES: tuple[tuple[str, str, str, str, str, str, str, str], ...] = (
    (
        "cms_hcpcs",
        "HCPCS Level II codes",
        "CMS",
        "code_set",
        "public",
        "https://www.cms.gov/medicare/coding-billing/healthcare-common-procedure-system/quarterly-update",
        "US government work, public domain.",
        "quarterly",
    ),
    (
        "cms_lcd",
        "Local Coverage Determinations (LCDs)",
        "CMS Medicare Coverage Database",
        "coverage_policy",
        "public",
        f"{_MCD}current_lcd.zip",
        _CMS,
        "weekly",
    ),
    (
        "cms_ncd",
        "National Coverage Determinations (NCDs)",
        "CMS Medicare Coverage Database",
        "coverage_policy",
        "public",
        f"{_MCD}ncd.zip",
        _CMS,
        "weekly",
    ),
    (
        "cms_articles",
        "LCD policy articles (billing and coding)",
        "CMS Medicare Coverage Database",
        "coverage_policy",
        "public",
        f"{_MCD}current_article.zip",
        _CMS,
        "weekly",
    ),
    (
        "cms_pa_list",
        "DMEPOS Required Prior Authorization List",
        "CMS",
        "required_list",
        "public",
        _PA,
        "US government work, public domain.",
        "as released",
    ),
    (
        "cms_wopd_list",
        "Written Order Prior to Delivery (WOPD) list",
        "CMS",
        "required_list",
        "public",
        _PA,
        "US government work, public domain.",
        "as released",
    ),
    (
        "oig_leie",
        "List of Excluded Individuals and Entities (LEIE)",
        "HHS Office of Inspector General",
        "exclusion_list",
        "public",
        "https://oig.hhs.gov/exclusions/downloadables/UPDATED.csv",
        "US government work, public domain. Dates of birth and street addresses in the file"
        " are not kept.",
        "monthly",
    ),
    (
        "dmepos_cbp",
        "DMEPOS Competitive Bidding Program (product categories and areas)",
        "CMS / Palmetto GBA (CBIC)",
        "competitive_bidding",
        "public",
        "https://www.dmecompetitivebid.com/",
        "US government work, public domain.",
        "per round",
    ),
    (
        "fda_gudid",
        "AccessGUDID device identifiers",
        "FDA / National Library of Medicine",
        "device",
        "public",
        "https://accessgudid.nlm.nih.gov/download",
        "Public domain (FDA). Filter the full release to the product codes needed.",
        "monthly",
    ),
    (
        "fda_recalls",
        "FDA medical device recalls",
        "FDA (openFDA)",
        "recall",
        "public",
        "https://api.fda.gov/device/recall.json?limit=1000",
        "Public domain (openFDA). Not for clinical decisions on its own.",
        "weekly",
    ),
    (
        "pdac_dmecs",
        "PDAC DMECS product classification and code history",
        "PDAC (Palmetto GBA)",
        "product_classification",
        "needs_authorized_access",
        "https://www4.palmettogba.com/pdac_dmecs/",
        "Needs authorized access and agreement to the PDAC/DMECS terms. Agreement screens are"
        " never bypassed and nothing is copied in bulk without that authorization.",
        "as released",
    ),
)


def upgrade() -> None:
    bind = op.get_bind()
    bind.exec_driver_sql(_SQL)
    for code, name, publisher, kind, access, url, licence, cadence in _SOURCES:
        bind.exec_driver_sql(
            "INSERT INTO public.knowledge_sources (code, name, publisher, kind, access, url,"
            " licence_note, cadence) VALUES (%(code)s, %(name)s, %(publisher)s, %(kind)s,"
            " %(access)s, %(url)s, %(licence)s, %(cadence)s)",
            {
                "code": code,
                "name": name,
                "publisher": publisher,
                "kind": kind,
                "access": access,
                "url": url,
                "licence": licence,
                "cadence": cadence,
            },
        )


def downgrade() -> None:
    raise NotImplementedError("forward-only (ADR-007)")
