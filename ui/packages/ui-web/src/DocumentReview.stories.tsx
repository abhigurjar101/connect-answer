import type { Meta, StoryObj } from "@storybook/react-vite";
import { useMemo, useState } from "react";

import { Button } from "./Button";
import { PdfViewer, sampleHighlights, samplePdf } from "./PdfViewer";
import { SplitPane } from "./SplitPane";

const meta = { title: "Kit/Document review" } satisfies Meta;
export default meta;
type Story = StoryObj<typeof meta>;

/** Split pane with the PDF viewer: pick a field to mark where it was read on the fax. */
function Review() {
  const [active, setActive] = useState("member");
  const source = useMemo(() => ({ data: samplePdf() }), []);
  return (
    <div style={{ height: 600, border: "1px solid var(--az-rule)" }}>
      <SplitPane
        label="Resize document and fields"
        start={<PdfViewer source={source} highlights={sampleHighlights} activeId={active} label="Synthetic referral, 1 page" />}
        end={
          <div style={{ display: "grid", gap: 8, padding: 16, alignContent: "start" }}>
            {sampleHighlights.map((item) => (
              <Button key={item.id} tone={item.id === active ? "primary" : "secondary"} onClick={() => setActive(item.id)}>
                {item.label}
              </Button>
            ))}
          </div>
        }
      />
    </div>
  );
}
export const SplitWithPdf: Story = { render: () => <Review /> };
