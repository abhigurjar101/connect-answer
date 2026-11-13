import type { WorkflowPreview as Preview } from "../workforce";
import { Chip, ToneDot } from "./primitives";

function PreviewBody({ preview }: { preview: Preview }) {
  if (preview.kind === "board") {
    return (
      <div className="preview-board">
        {preview.columns.map((column) => (
          <div className="preview-column" key={column.name}>
            <p className="preview-column-name">
              {column.name} <span>{column.cards.length}</span>
            </p>
            {column.cards.map((card) => (
              <div className="preview-card" key={card.label} data-tone={card.tone}>
                <p className="preview-card-label">
                  <ToneDot tone={card.tone} />
                  {card.label}
                </p>
                <p className="preview-card-note">{card.note}</p>
                <span className="preview-progress" aria-hidden="true">
                  <span style={{ width: `${card.progress}%` }} />
                </span>
              </div>
            ))}
          </div>
        ))}
      </div>
    );
  }

  if (preview.kind === "tracker") {
    return (
      <div className="preview-tracker">
        <div className="preview-card">
          <p className="preview-card-label">{preview.subject}</p>
          <ul className="preview-checklist" aria-label="Required documents">
            {preview.documents.map((document) => (
              <li key={document.label}>
                <ToneDot tone={document.tone} />
                {document.label}
              </li>
            ))}
          </ul>
        </div>
        <ol className="preview-stages" aria-label="Authorization status">
          {preview.stages.map((stage, index) => (
            <li
              key={stage}
              data-state={
                index < preview.activeStage ? "done" : index === preview.activeStage ? "active" : "todo"
              }
              aria-current={index === preview.activeStage ? "step" : undefined}
            >
              {stage}
            </li>
          ))}
        </ol>
      </div>
    );
  }

  return (
    <ul className="preview-rows">
      {preview.rows.map((row) => (
        <li key={row.label}>
          <strong>{row.label}</strong>
          <span>{row.detail}</span>
          <Chip tone={row.tone}>{row.status}</Chip>
        </li>
      ))}
    </ul>
  );
}

/** What staff see in Connect Answer while a workflow runs. Sample data only. */
export function WorkflowPreview({ preview }: { preview: Preview }) {
  return (
    <figure className="preview">
      <figcaption>
        <span className="preview-title">{preview.title}</span>
        <span className="preview-tag">What your staff see · sample data</span>
      </figcaption>
      <PreviewBody preview={preview} />
    </figure>
  );
}
