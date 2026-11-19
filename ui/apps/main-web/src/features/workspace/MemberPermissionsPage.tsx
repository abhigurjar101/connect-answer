import { useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import { useWorkspace } from "../../app/WorkspaceContext";
import { messageOf } from "../../lib/api";
import {
  fetchPersonAccess,
  setPersonLevel,
  type FunctionalityAccess,
  type PermissionLevel,
  type PersonAccess,
} from "./api";

const levelText: Record<PermissionLevel, string> = {
  deny: "No access",
  read: "Can see",
  write: "Can change",
};

/** What the select shows. "" means nothing is set on the person: they follow their role. */
const choices: { value: "" | PermissionLevel; label: string }[] = [
  { value: "", label: "Same as role" },
  { value: "read", label: "Allow: can see" },
  { value: "write", label: "Allow: can change" },
  { value: "deny", label: "Deny" },
];

function Level({ level }: { level: PermissionLevel }) {
  return <span className={`ws-level ws-level-${level}`}>{levelText[level]}</span>;
}

/**
 * One person's permissions, area by area: what their role gives, anything set on them, and
 * the result. A deny anywhere wins, so an allow cannot undo what the role denies.
 */
export function MemberPermissionsPage() {
  const { userId = "" } = useParams();
  const { tenant, canManage } = useWorkspace();
  const [access, setAccess] = useState<PersonAccess | null>(null);
  const [saving, setSaving] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    if (!canManage || !userId) return undefined;
    let current = true;
    setAccess(null);
    setError("");
    fetchPersonAccess(tenant.id, userId)
      .then((found) => {
        if (current) setAccess(found);
      })
      .catch((caught: unknown) => {
        if (current) setError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [tenant.id, userId, canManage]);

  const change = async (item: FunctionalityAccess, value: string) => {
    const level = value === "" ? null : (value as PermissionLevel);
    setSaving(item.code);
    setError("");
    setNotice("");
    try {
      setAccess(await setPersonLevel(tenant.id, userId, item.code, level));
      setNotice(
        level === null
          ? `${item.name}: back to what the role gives.`
          : `${item.name}: saved.`,
      );
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setSaving("");
    }
  };

  const back = (
    <p className="ws-back">
      <Link to="/app/users">← Back to users</Link>
    </p>
  );

  if (!canManage) {
    return (
      <section className="panel">
        {back}
        <h1>Permissions</h1>
        <p className="lede">Only a tenant administrator can see and change permissions.</p>
      </section>
    );
  }

  const who = access ? access.full_name || access.email : "";

  return (
    <section className="panel">
      {back}
      <h1>{who ? `Permissions for ${who}` : "Permissions"}</h1>
      {access ? (
        <p className="lede">
          {access.email} · {access.role_label}. Each area starts with what the role gives. Set an
          area here to give this person more, or to deny it. A deny always wins.
        </p>
      ) : null}

      {error ? (
        <p className="error" role="alert">
          {error}
        </p>
      ) : null}
      <p className="ws-notice" role="status">
        {notice}
      </p>

      {access === null ? (
        error ? null : <p role="status">Loading permissions...</p>
      ) : (
        <>
          {access.locked ? <p className="ws-callout">{access.locked}</p> : null}
          {access.features.map((feature) => (
            <div key={feature.code} className="ws-permission-group">
              <h2>{feature.name}</h2>
              <div className="ws-table-wrap">
                <table className="ws-table ws-permissions">
                  <thead>
                    <tr>
                      <th scope="col">Area</th>
                      <th scope="col">Role gives</th>
                      <th scope="col">This person</th>
                      <th scope="col">Result</th>
                    </tr>
                  </thead>
                  <tbody>
                    {feature.functionalities.map((item) => {
                      const id = `level-${item.code}`;
                      const roleDenies = item.from_role === "deny";
                      return (
                        <tr key={item.code} data-set={item.on_person !== null}>
                          <th scope="row">
                            <label htmlFor={id}>{item.name}</label>
                          </th>
                          <td data-label="Role gives">
                            <Level level={item.from_role} />
                          </td>
                          <td data-label="This person">
                            <select
                              id={id}
                              className="ws-select"
                              value={item.on_person ?? ""}
                              disabled={Boolean(access.locked) || saving !== ""}
                              aria-describedby={roleDenies ? `${id}-hint` : undefined}
                              onChange={(event) => void change(item, event.target.value)}
                            >
                              {choices.map((choice) => (
                                <option
                                  key={choice.value}
                                  value={choice.value}
                                  disabled={
                                    roleDenies &&
                                    (choice.value === "read" || choice.value === "write")
                                  }
                                >
                                  {choice.label}
                                </option>
                              ))}
                            </select>
                            {roleDenies ? (
                              <span id={`${id}-hint`} className="ws-muted ws-hint">
                                The role denies this. Change the role to give it.
                              </span>
                            ) : null}
                          </td>
                          <td data-label="Result">
                            {saving === item.code ? (
                              <span className="ws-muted">Saving...</span>
                            ) : (
                              <Level level={item.effective} />
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          ))}
        </>
      )}
    </section>
  );
}
