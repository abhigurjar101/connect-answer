import type { Meta, StoryObj } from "@storybook/react-vite";
import { useMemo, useState } from "react";

import { EnterpriseDataGrid, useLocalPaging, type SortState } from "./EnterpriseDataGrid";

const meta = { title: "Kit/Data grid" } satisfies Meta;
export default meta;
type Story = StoryObj<typeof meta>;

/* Synthetic rows only. */
interface Row {
  id: string;
  stage: string;
  received: string;
}
const all: Row[] = Array.from({ length: 64 }, (_, index) => ({
  id: `F-${1000 + index}`,
  stage: ["Received", "Read", "Matched", "Eligibility", "Ready"][index % 5]!,
  received: `2026-12-${String((index % 14) + 1).padStart(2, "0")}`,
}));

function Grid({ rows }: { rows: Row[] | null }) {
  const [sort, setSort] = useState<SortState>({ key: "received", direction: "desc" });
  const sorted = useMemo(() => {
    if (!rows) return null;
    const copy = [...rows].sort((a, b) => (a[sort.key as keyof Row] < b[sort.key as keyof Row] ? -1 : 1));
    return sort.direction === "desc" ? copy.reverse() : copy;
  }, [rows, sort]);
  const { visible, total, paging, setPaging } = useLocalPaging(sorted, 10);
  return (
    <EnterpriseDataGrid<Row>
      caption="Faxes"
      columns={[
        { key: "id", header: "Fax", render: (row) => row.id, sortKey: "id" },
        { key: "stage", header: "Stage", render: (row) => row.stage, sortKey: "stage" },
        { key: "received", header: "Received", render: (row) => row.received, sortKey: "received", align: "end" },
      ]}
      rows={visible}
      rowKey={(row) => row.id}
      total={total}
      paging={paging}
      onPaging={setPaging}
      sort={sort}
      onSort={setSort}
      empty="No faxes"
    />
  );
}

export const Paged: Story = { render: () => <Grid rows={all} /> };
export const Empty: Story = { render: () => <Grid rows={[]} /> };
export const Loading: Story = { render: () => <Grid rows={null} /> };
