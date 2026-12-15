import type { ReactNode } from "react";
import { Group, Panel, Separator } from "react-resizable-panels";

/**
 * Two panes with a draggable divider (fax on the left, fields on the right). The divider
 * also moves with the arrow keys. Sizes are percentages.
 */
export function SplitPane({
  start,
  end,
  label,
  orientation = "horizontal",
  defaultStart = 55,
  minSize = 25,
}: {
  start: ReactNode;
  end: ReactNode;
  /** Names the divider for screen readers, e.g. "Resize document and fields". */
  label: string;
  orientation?: "horizontal" | "vertical";
  defaultStart?: number;
  minSize?: number;
}) {
  return (
    <Group orientation={orientation} className="kit-split">
      <Panel defaultSize={`${defaultStart}`} minSize={`${minSize}`}>
        {/* Our own scroller: the panel scrolls an inner box we cannot make focusable. A
            scrolling region must take keyboard focus so it can be scrolled without a mouse. */}
        <div className="kit-split-pane" tabIndex={0}>
          {start}
        </div>
      </Panel>
      <Separator className="kit-split-handle" aria-label={label} />
      <Panel defaultSize={`${100 - defaultStart}`} minSize={`${minSize}`}>
        <div className="kit-split-pane" tabIndex={0}>
          {end}
        </div>
      </Panel>
    </Group>
  );
}
