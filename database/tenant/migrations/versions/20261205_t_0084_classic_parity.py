"""Classic compliance, resupply and calendar parity: a technician's truck, a therapy day's
event indexes, the record a chat channel is about, a resupply order's detail on its cycle,
and a note on a document.

`scheduling_resources.vehicle_id`: for a person, the vehicle resource (the truck) they
drive, shown on the old Calendar's Map tab. No foreign key, like the resource's branch;
the scheduling service checks it names a vehicle of the organization.

`compliance_therapy`: the central, obstructive and unknown apnoea indexes and the RERA
index of a day, as the maker's system gives them (null when it does not).

`chat_channels.record_type`, `record_id`, `audience`: a channel about one record (a
patient), for the team (`team`) or with outside people (`external`). Empty for an
ordinary channel.

`resupply_cycles.owner_id`, `assignee_id`, `order_detail`: the old resupply order screens
set an owner, an assignee and the order's detail (STAT, the billing date, the doctors,
facility, marketing, place of service, diagnoses, the patient's financial responsibility,
and a price line per product) before the order was made. The cycle keeps them (the detail
is a JSON object the resupply module validates) until its draft order is made, which then
carries the owner, the assignee, the ordering doctor and the prices.

`documents_files.note`: a person's short note on a document (plain business text, at most
500 characters).

Forward-only.

Revision ID: t_0084
Revises: t_0083
Create Date: 2026-12-05
"""

from collections.abc import Sequence

from alembic import op

revision: str = "t_0084"
down_revision: str | None = "t_0083"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TRUCK = """
ALTER TABLE public.scheduling_resources ADD COLUMN vehicle_id uuid;
"""

_THERAPY = """
ALTER TABLE public.compliance_therapy
    ADD COLUMN central_ai numeric(6,2),
    ADD COLUMN obstructive_ai numeric(6,2),
    ADD COLUMN unknown_ai numeric(6,2),
    ADD COLUMN rera_index numeric(6,2);
"""

_CHAT = """
ALTER TABLE public.chat_channels
    ADD COLUMN record_type text NOT NULL DEFAULT '',
    ADD COLUMN record_id uuid,
    ADD COLUMN audience text NOT NULL DEFAULT '';
CREATE INDEX chat_channels_record_idx
    ON public.chat_channels (tenant_id, record_type, record_id)
    WHERE record_id IS NOT NULL;
"""

_RESUPPLY = """
ALTER TABLE public.resupply_cycles
    ADD COLUMN owner_id uuid,
    ADD COLUMN assignee_id uuid,
    ADD COLUMN order_detail jsonb NOT NULL DEFAULT '{}'::jsonb
        CONSTRAINT resupply_cycles_order_detail CHECK (jsonb_typeof(order_detail) = 'object');
CREATE INDEX resupply_cycles_assignee_idx ON public.resupply_cycles (tenant_id, assignee_id)
    WHERE assignee_id IS NOT NULL;
"""

_DOCUMENTS = """
ALTER TABLE public.documents_files
    ADD COLUMN note text NOT NULL DEFAULT ''
        CONSTRAINT documents_files_note CHECK (length(note) <= 500);
"""


def upgrade() -> None:
    bind = op.get_bind()
    bind.exec_driver_sql(_TRUCK)
    bind.exec_driver_sql(_THERAPY)
    bind.exec_driver_sql(_CHAT)
    bind.exec_driver_sql(_RESUPPLY)
    bind.exec_driver_sql(_DOCUMENTS)


def downgrade() -> None:
    raise NotImplementedError("tenant migrations are forward-only")
