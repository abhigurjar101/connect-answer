import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";

import { contactHref, navLinks } from "../content";
import { env } from "../../../lib/env";
import { ContactForm } from "./Concierge";
import { BrandLogo } from "./primitives";

/**
 * The header carries only the logo, one call to action, and a menu button.
 * Section links live in a panel that slides in from the right.
 */
export function SiteHeader() {
  const [scrolled, setScrolled] = useState(false);
  const [open, setOpen] = useState(false);
  // The panel shows either the page links or the contact form.
  const [view, setView] = useState<"links" | "contact">("links");
  const closeButton = useRef<HTMLButtonElement>(null);
  const menuButton = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 24);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  useEffect(() => {
    if (!open) return;
    closeButton.current?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        setView("links");
        menuButton.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  const close = () => {
    setOpen(false);
    setView("links");
  };

  return (
    <>
      <header className="site-header" data-scrolled={scrolled}>
        <div className="wrap site-header-row">
          <Link className="site-brand" to="/" aria-label="Connect Answer home">
            <BrandLogo />
          </Link>
          <a className="button button-bright site-header-cta" href={contactHref}>
            Book an intro call
          </a>
          <button
            type="button"
            className="site-menu"
            ref={menuButton}
            aria-expanded={open}
            aria-controls="site-nav"
            onClick={() => setOpen(true)}
          >
            <span className="visually-hidden">Menu</span>
            <span className="site-menu-bars" aria-hidden="true" />
          </button>
        </div>
      </header>
      <div className="site-nav-backdrop" data-open={open} onClick={close} aria-hidden="true" />
      <nav className="site-nav" aria-label="Sections" data-open={open} id="site-nav">
        <button type="button" className="site-nav-close" ref={closeButton} onClick={close}>
          <span className="visually-hidden">Close menu</span>
          <span aria-hidden="true">×</span>
        </button>
        {view === "links" ? (
          <>
            <Link to="/" onClick={close}>
              Home
            </Link>
            {navLinks.map((link) => (
              <Link key={link.href} to={link.href} onClick={close}>
                {link.label}
              </Link>
            ))}
            <button type="button" className="site-nav-link" onClick={() => setView("contact")}>
              Contact
            </button>
            <div className="site-nav-account">
              <a className="site-nav-signin" href={`${env.mainUrl}/login`} onClick={close}>
                Sign in
              </a>
              <a href={`${env.mainUrl}/register`} onClick={close}>
                Create account
              </a>
            </div>
          </>
        ) : (
          <>
            <button type="button" className="site-nav-back" onClick={() => setView("links")}>
              <span aria-hidden="true">←</span> Menu
            </button>
            <ContactForm />
          </>
        )}
      </nav>
    </>
  );
}
