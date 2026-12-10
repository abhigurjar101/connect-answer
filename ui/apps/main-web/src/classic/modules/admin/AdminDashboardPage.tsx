import { Link } from "react-router";

import { useClassicAccess } from "../../components";
import "./admin.css";
import { ADMIN_CARDS } from "./dashboard";

/**
 * The old Admin dashboard: a row of setup cards (Super Admin Function, Tenant Setup,
 * Billing Setup, General Setup, Other Setup, Business Intelligence, Power BI Config), each
 * a list of the setup pages it opens. An item the person is known to lack the permission
 * for is hidden, and a card with nothing left is hidden, as the old page did.
 */
export function AdminDashboardPage() {
  const access = useClassicAccess();
  const cards = ADMIN_CARDS.map((card) => ({
    ...card,
    links: card.links.filter((link) => !link.permission || access.can(link.permission)),
  })).filter((card) => card.links.length > 0);

  return (
    <div className="ca-admin-dashboard">
      {cards.map((card) => {
        const CardIcon = card.icon;
        return (
          <section key={card.id} className="cc-card ca-admin-setup" aria-label={card.title} id={card.id}>
            <div className="ca-admin-setup-head">
              <span className="ca-admin-avatar" style={{ color: card.color }}>
                <CardIcon size={22} aria-hidden />
              </span>
              <h2>{card.title}</h2>
            </div>
            <ul>
              {card.links.map((link) => {
                const LinkIcon = link.icon;
                return (
                  <li key={link.to}>
                    <Link to={link.to} title={link.name}>
                      <LinkIcon size={16} aria-hidden style={{ color: card.color }} />
                      <span>{link.name}</span>
                    </Link>
                  </li>
                );
              })}
            </ul>
          </section>
        );
      })}
    </div>
  );
}
