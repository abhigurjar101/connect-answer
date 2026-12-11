import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";

import { useToast } from "@connect/ui-web";

import { messageOf } from "../../lib/api";
import { saveBillingCard } from "../workspace/api";
import { CardEntry } from "../workspace/BillingPage";
import { Loading } from "../workspace/Loading";
import { useWorkspace } from "../../app/WorkspaceContext";
import { cancelEmployee, fetchTeam, hireEmployee, type Employee, type Team } from "./api";
import { EmployeeIcon } from "./EmployeeIcon";
import { GuideLink, employeeGuide } from "./guides";
import { ScreenNote } from "../records/kit";
import { employeesNotes } from "./notes";

/** Where each hired employee is set up and used. */
const workplace: Record<string, string> = {
  outbound_sales: "/app/sam",
};

const money = (cents: number) =>
  new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(cents / 100);

const day = (value: string) =>
  new Date(value).toLocaleDateString(undefined, { dateStyle: "medium" });

function Tick() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <path
        d="M3.5 8.5 6.5 11.5 12.5 5"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

interface CheckoutProps {
  team: Team;
  employee: Employee;
  onTeam: (team: Team) => void;
  onClose: () => void;
}

/** The pay-and-hire step: what is being bought, what it costs, the card, one button. */
function Checkout({ team, employee, onTeam, onClose }: CheckoutProps) {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [changingCard, setChangingCard] = useState(false);
  const toast = useToast();

  const price = employee.monthly_price_cents ?? 0;
  const trial = employee.trial_days;
  const needsCard = price > 0 && (team.card === null || changingCard);
  const dueToday = trial > 0 ? 0 : price;

  // Hiring can charge the card, so a failure offers no "Try again" in the toast: the person
  // reads what happened and presses the hire button again on purpose.
  const hire = async () => {
    setBusy(true);
    try {
      const outcome = await hireEmployee(tenant.id, employee.key);
      onTeam(outcome.team);
      if (outcome.hired) {
        toast.success(
          trial > 0
            ? `${employee.name} is hired. Your ${trial}-day free trial has started.`
            : `${employee.name} is hired.`,
        );
        void navigate(workplace[employee.key] ?? "/app/employees");
      } else {
        toast.error(`${employee.name} was not hired. ${outcome.message || "That didn't go through."}`);
      }
    } catch (caught) {
      toast.error(`${employee.name} was not hired. ${messageOf(caught)}`);
    } finally {
      setBusy(false);
    }
  };

  const refreshTeam = () => {
    fetchTeam(tenant.id)
      .then(onTeam)
      .catch((caught: unknown) =>
        toast.error(`Your AI employees didn't refresh. ${messageOf(caught)}`, {
          label: "Try again",
          run: refreshTeam,
        }),
      );
  };

  const saveCard = async (token: string) => {
    setBusy(true);
    try {
      await saveBillingCard(tenant.id, token);
    } catch (caught) {
      // No "Try again": the token from the secure card form works once, so sending it again
      // cannot succeed. The person enters the card again instead.
      toast.error(`Your card was not saved. ${messageOf(caught)}`);
      return;
    } finally {
      setBusy(false);
    }
    toast.success("Your card was saved.");
    setChangingCard(false);
    refreshTeam();
  };

  let button = `Hire ${employee.name}`;
  if (price > 0) {
    button =
      trial > 0 ? `Start ${trial}-day free trial` : `Pay ${money(price)} and hire ${employee.name}`;
  }

  return (
    <>
      <p className="ws-back">
        <button type="button" className="ws-link" onClick={onClose}>
          ← Back to AI employees
        </button>
      </p>
      <div className="ad-head">
        <div>
          <h1>Hire {employee.name}</h1>
          <p className="ad-sub">Review the price and confirm.</p>
        </div>
      </div>
      <ScreenNote book={employeesNotes} id="hire" />

      <div className="emp-checkout">
        <section className="ad-card" aria-labelledby="order-title">
          <div className="ad-card-head">
            <h2 id="order-title">Order summary</h2>
          </div>
          <div className="emp-item">
            <EmployeeIcon who={employee.key} />
            <div>
              <strong>{employee.name}</strong>
              <span>{employee.role} · AI employee</span>
            </div>
            <span className="emp-item-price">{price > 0 ? `${money(price)} / month` : "Free"}</span>
          </div>
          <dl className="emp-sums">
            {trial > 0 ? (
              <div>
                <dt>Free trial</dt>
                <dd>{trial} days</dd>
              </div>
            ) : null}
            {price > 0 ? (
              <div>
                <dt>{trial > 0 ? `After ${trial} days` : "Then every month"}</dt>
                <dd>{money(price)}</dd>
              </div>
            ) : null}
            <div className="emp-total">
              <dt>Due today</dt>
              <dd>{money(dueToday)}</dd>
            </div>
          </dl>
        </section>

        <section className="ad-card ad-card-pad" aria-labelledby="pay-title">
          <h2 id="pay-title">Payment</h2>
          {price === 0 ? (
            <p className="ad-muted">
              {team.complimentary
                ? "No payment is needed. This AI employee is free for your account."
                : "There is no charge for this AI employee right now."}
            </p>
          ) : team.card && !changingCard ? (
            <div className="emp-method">
              <p>
                {team.card.brand
                  ? team.card.brand.charAt(0).toUpperCase() + team.card.brand.slice(1)
                  : "Card"}{" "}
                ending in {team.card.last4}
                {team.card.expires ? <span> · expires {team.card.expires}</span> : null}
              </p>
              {team.card_form.enabled ? (
                <button type="button" className="ws-link" onClick={() => setChangingCard(true)}>
                  Change
                </button>
              ) : null}
            </div>
          ) : team.card_form.enabled ? (
            <CardEntry
              form={team.card_form}
              busy={busy}
              saveLabel="Use this card"
              onToken={(token) => void saveCard(token)}
              onProblem={(text) => toast.error(text)}
              onCancel={() => (team.card ? setChangingCard(false) : onClose())}
            />
          ) : (
            <p className="ad-muted">
              Card payments are not switched on yet, so {employee.name} can&apos;t be hired right
              now. Contact us at sales@connectanswer.com.
            </p>
          )}

          {needsCard ? null : (
            <>
              <button
                type="button"
                className="button emp-pay"
                disabled={busy}
                onClick={() => void hire()}
              >
                {busy ? "One moment..." : button}
              </button>
              {price > 0 ? (
                <p className="emp-terms">
                  Your card is charged {money(price)} each month until you cancel. You can cancel
                  at any time. A month already paid is not refunded.
                </p>
              ) : null}
            </>
          )}
        </section>
      </div>
    </>
  );
}

export function EmployeesPage() {
  const { tenant } = useWorkspace();
  const [team, setTeam] = useState<Team | null>(null);
  const [loadError, setLoadError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const toast = useToast();
  const [hiring, setHiring] = useState("");
  const [stopping, setStopping] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let current = true;
    setTeam(null);
    setLoadError("");
    setHiring("");
    fetchTeam(tenant.id)
      .then((found) => {
        if (current) setTeam(found);
      })
      .catch((caught: unknown) => {
        if (current) setLoadError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [tenant.id, attempt]);

  if (!team) {
    return (
      <section className="panel">
        <h1>AI employees</h1>
        <Loading
          what="Your AI employees"
          error={loadError}
          onRetry={() => setAttempt((count) => count + 1)}
        />
      </section>
    );
  }

  const stop = async (employee: Employee) => {
    setBusy(true);
    try {
      setTeam(await cancelEmployee(tenant.id, employee.key));
      setStopping("");
      toast.success(`${employee.name} is canceled.`);
    } catch (caught) {
      toast.error(`${employee.name} was not canceled. ${messageOf(caught)}`, {
        label: "Try again",
        run: () => void stop(employee),
      });
    } finally {
      setBusy(false);
    }
  };

  const chosen = team.employees.find((employee) => employee.key === hiring && employee.key in workplace);
  if (chosen) {
    return (
      <Checkout team={team} employee={chosen} onTeam={setTeam} onClose={() => setHiring("")} />
    );
  }

  return (
    <>
      <div className="ad-head">
        <div>
          <h1>AI employees</h1>
          <p className="ad-sub">
            Each AI employee does one job for your business. Hire one and it gets to work.
          </p>
        </div>
      </div>
      <ScreenNote book={employeesNotes} id="employees" />

      {team.setup_complete ? null : (
        <div className="emp-gate" role="status">
          <p>
            <strong>Finish your setup to hire.</strong> You can look around now. Hiring opens once
            your organization&apos;s setup steps are done.
          </p>
          <Link className="button" to="/app/setup">
            Finish setup
          </Link>
        </div>
      )}

      <ul className="emp-grid">
        {team.employees.filter((employee) => employee.key in workplace).map((employee) => {
          const place = workplace[employee.key];
          const price = employee.monthly_price_cents;
          return (
            <li key={employee.key} className="ad-card emp-card">
              <header className="emp-card-head">
                <EmployeeIcon who={employee.key} quiet={!employee.available} />
                <div>
                  <h2>{employee.name}</h2>
                  <p>{employee.role}</p>
                </div>
                {employee.hired ? (
                  <span className="ws-chip" data-tone="good">
                    {employee.by_admin ? "On" : employee.status === "trialing" ? "Free trial" : "Hired"}
                  </span>
                ) : null}
                {employee.available ? null : (
                  <span className="ws-chip" data-tone="quiet">
                    Coming soon
                  </span>
                )}
              </header>

              <div className="emp-card-body">
              <p className="emp-summary">{employee.summary}</p>

              {employee.available ? (
                <ul className="emp-points">
                  {employee.points.map((point) => (
                    <li key={point}>
                      <Tick />
                      <span>{point}</span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="emp-note">{employee.points[0]}</p>
              )}
              {employee.notice && !(employee.by_admin && employee.hired) ? (
                <p className="emp-note">{employee.notice}</p>
              ) : null}
              {/* Before hiring too: what the employee does, stage by stage. An employee
                  with no page yet shows no link. */}
              {employeeGuide[employee.key] ? (
                <p className="emp-guide">
                  <GuideLink who={employee.key} name={employee.name} />
                </p>
              ) : null}

              {employee.available ? (
                <div className="emp-card-foot">
                  <div className="emp-price">
                    {employee.by_admin || price === null ? null : price === 0 ? (
                      <strong>Free</strong>
                    ) : (
                      <>
                        <strong>{money(price)}</strong>
                        <span> / month</span>
                      </>
                    )}
                    <p>
                      {employee.by_admin
                        ? employee.hired
                          ? "Set up for your organization by Connect Answer."
                          : ""
                        : employee.hired && employee.next_charge_at && (price ?? 0) > 0
                        ? `${employee.status === "trialing" ? "First" : "Next"} payment on ${day(employee.next_charge_at)}`
                        : employee.trial_days > 0
                          ? `${employee.trial_days}-day free trial`
                          : (price ?? 0) > 0
                            ? "Billed monthly. Cancel any time."
                            : team.complimentary
                              ? "No charge for your account."
                              : ""}
                    </p>
                  </div>

                  {employee.status === "past_due" && employee.hired ? (
                    <p className="error" role="alert">
                      The last payment did not go through. Save a working card on the Subscription page
                      and we will try again.
                    </p>
                  ) : null}

                  {employee.hired ? (
                    stopping === employee.key ? (
                      <div className="emp-stop">
                        <p>
                          Cancel {employee.name}? You lose access now and nothing is refunded.
                        </p>
                        <div className="ws-actions">
                          <button
                            type="button"
                            className="button button-secondary"
                            disabled={busy}
                            onClick={() => void stop(employee)}
                          >
                            Yes, cancel
                          </button>
                          <button type="button" className="ws-link" onClick={() => setStopping("")}>
                            Keep {employee.name}
                          </button>
                        </div>
                      </div>
                    ) : (
                      <div className="ws-actions">
                        {place ? (
                          <Link className="button" to={place}>
                            Open {employee.name}
                          </Link>
                        ) : null}
                        {team.can_manage && !employee.by_admin ? (
                          <button
                            type="button"
                            className="ws-link"
                            onClick={() => setStopping(employee.key)}
                          >
                            Cancel
                            <span className="visually-hidden"> {employee.name}</span>
                          </button>
                        ) : null}
                      </div>
                    )
                  ) : employee.can_hire ? (
                    !team.setup_complete ? (
                      // A greyed-out Hire button gives no reason. Say what is missing
                      // and take the person there.
                      <div className="emp-blocked">
                        <p>Finish your organization&apos;s setup to hire {employee.name}.</p>
                        <Link className="button" to="/app/setup">
                          Finish setup
                        </Link>
                      </div>
                    ) : team.can_manage ? (
                      <button
                        type="button"
                        className="button"
                        onClick={() => setHiring(employee.key)}
                      >
                        Hire {employee.name}
                      </button>
                    ) : (
                      <p className="emp-note">
                        Ask an administrator of your organization to hire {employee.name}.
                      </p>
                    )
                  ) : null}
                </div>
              ) : null}
              </div>
            </li>
          );
        })}
      </ul>
    </>
  );
}
