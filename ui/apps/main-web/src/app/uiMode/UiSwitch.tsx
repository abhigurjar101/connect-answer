import { useLocation, useNavigate } from "react-router";

import type { UiMode } from "./preference";
import { equivalentPath, useUiMode } from "./useUiMode";

/**
 * "New look" on or off, in the header of both shells. On is the current screens, off the
 * classic ones. Switching saves the choice for the person and opens the same page in the
 * other look when there is one, else that look's home page.
 */
export function UiSwitch({ shell }: { shell: UiMode }) {
  const { choose, choosing } = useUiMode();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const on = shell === "new";

  const flip = async () => {
    const target: UiMode = on ? "classic" : "new";
    const to = equivalentPath(target, pathname);
    try {
      await choose(target);
    } catch {
      // Not saved (the server refused): still show the other look for now.
    }
    void navigate(to);
  };

  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      className="ui-switch"
      disabled={choosing}
      title={on ? "Switch to the classic look" : "Switch to the new look"}
      onClick={() => void flip()}
    >
      <span className="ui-switch-track" aria-hidden="true" />
      <span>New look</span>
    </button>
  );
}
