import { useId } from "react";

const LAYERS = [
  { z: -36, opacity: 0.22 },
  { z: -18, opacity: 0.38 },
  { z: 0, opacity: 0.58 },
  { z: 20, opacity: 0.8 },
  { z: 42, opacity: 1 },
];

function Mark({ gradientId }: { gradientId: string }) {
  return (
    <svg viewBox="0 0 120 120" className="imp-3d-glyph">
      <defs>
        <linearGradient id={gradientId} x1="18" y1="18" x2="102" y2="108">
          <stop offset="0" stopColor="#7dd3fc" />
          <stop offset="0.45" stopColor="#0f91c9" />
          <stop offset="1" stopColor="#15c39a" />
        </linearGradient>
      </defs>
      <circle cx="60" cy="60" r="46" fill="none" stroke={`url(#${gradientId})`} strokeWidth="10" />
      <path
        d="M78 34c14 8 22 22 22 38 0 24-18 42-42 42S16 96 16 72c0-16 8-30 22-38"
        fill="none"
        stroke="#e0f2fe"
        strokeWidth="7"
        strokeLinecap="round"
      />
      <circle cx="86" cy="38" r="6" fill="#15c39a" />
    </svg>
  );
}

/** The same slowly turning mark used behind the Run Payments screens. */
export function ImportBackdrop() {
  const raw = useId().replace(/:/g, "");

  return (
    <div className="imp-3d" aria-hidden="true">
      <div className="imp-3d-floor" />
      <div className="imp-3d-orbit">
        <div className="imp-3d-glow" />
        <div className="imp-3d-glow imp-3d-glow-inner" />
        <div className="imp-3d-ring imp-3d-ring-a">
          <span />
          <span />
        </div>
        <div className="imp-3d-ring imp-3d-ring-b">
          <span />
        </div>
        <svg className="imp-3d-ring imp-3d-ring-c" viewBox="0 0 400 400" fill="none">
          <circle
            cx="200"
            cy="200"
            r="176"
            stroke="#7dd3fc"
            strokeOpacity="0.75"
            strokeWidth="2"
            strokeDasharray="22 10 6 10"
          />
          <circle cx="200" cy="200" r="142" stroke="#7dd3fc" strokeOpacity="0.4" strokeWidth="1.4" />
        </svg>
        <div className="imp-3d-medallion" />
        <div className="imp-3d-mark">
          {LAYERS.map((layer) => (
            <span
              key={layer.z}
              className="imp-3d-slice"
              style={{
                transform: `translateZ(${layer.z}px)`,
                opacity: layer.opacity,
              }}
            >
              <Mark gradientId={`${raw}-${layer.z}`} />
            </span>
          ))}
        </div>
      </div>
    </div>
  );
}
