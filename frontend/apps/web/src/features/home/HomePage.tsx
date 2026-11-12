import { Link } from "react-router-dom";

export function HomePage() {
  return (
    <main className="home">
      <p className="eyebrow">Connect Answer</p>
      <h1>AI employees for the business that hired them.</h1>
      <p className="lede">
        One workspace for clients and staff. Tenant setup is the first working piece. Sales,
        Service, Billing, and Intake arrive with their modules.
      </p>
      <div className="home-actions">
        <Link className="button" to="/app">
          Client workspace
        </Link>
        <Link className="button button-secondary" to="/admin">
          Staff admin
        </Link>
      </div>
    </main>
  );
}
