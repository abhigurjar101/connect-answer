import logoOnDark from "./connect-answer-on-dark.svg";
import logoOnLight from "./connect-answer-on-light.svg";

/**
 * The Connect Answer logo. Both versions are rendered and CSS (site.css) shows the one
 * that suits the background behind it.
 */
export function BrandLogo() {
  return (
    <span className="brand-logo">
      <img className="brand-logo-dark" src={logoOnDark} alt="Connect Answer" width="199" height="46" />
      <img
        className="brand-logo-light"
        src={logoOnLight}
        alt="Connect Answer"
        width="199"
        height="46"
      />
    </span>
  );
}

export { logoOnDark, logoOnLight };

/** The small arrow used on call-to-action buttons. */
export function ArrowIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <path
        d="M3 8h9M8.5 4.5 12 8l-3.5 3.5"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}
