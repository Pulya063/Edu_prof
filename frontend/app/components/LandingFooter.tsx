"use client";

import { HeadlineLine } from "../hooks/useScrollMotion";

import Link from "next/link";
const supportEmail = process.env.NEXT_PUBLIC_FENCE_SUPPORT_EMAIL;

// Only pages that exist are linked; nothing in the footer is a placeholder.
const footerColumns = [
  {
    title: "Product",
    links: [
      { label: "Calculation", href: "/calculation" },
      { label: "Pricing", href: "/pricing" },
      { label: "Create account", href: "/register" },
      { label: "Sign in", href: "/login" },
    ],
  },
  {
    title: "Company",
    links: [
      { label: "About Dream Study", href: "/about" },
      { label: "Contact", href: "/contact" },
      ...(supportEmail ? [{ label: "Email", href: `mailto:${supportEmail}` }] : []),
    ],
  },
];

const dataSources = [
  { label: "World Bank", href: "https://data.worldbank.org/indicator/FP.CPI.TOTL.ZG" },
  { label: "Eurostat", href: "https://ec.europa.eu/eurostat/databrowser/view/earn_ses22_48/default/table" },
  { label: "NBP", href: "https://nbp.pl/en/statistic-and-financial-reporting/rates/" },
  { label: "NBU", href: "https://bank.gov.ua/en/markets/exchangerates" },
  { label: "State Employment Service of Ukraine", href: "https://data.gov.ua/dataset/a95174b2-ff4b-43f8-bee2-a89d3a258215" },
  { label: "Pracuj.pl", href: "https://www.pracuj.pl/" },
  { label: "No Fluff Jobs", href: "https://nofluffjobs.com/" },
  { label: "DOU", href: "https://github.com/devua/csv" },
];

const legalLinks = [
  { label: "Privacy", href: "/legal/privacy" },
  { label: "Terms", href: "/legal/terms" },
  { label: "Cookies", href: "/legal/cookies" },
];

function Arrow({ up = false }: { up?: boolean }) {
  return (
    <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" focusable="false">
      <path d={up ? "M12 19V5m-6 6 6-6 6 6" : "M5 12h14m-6-6 6 6-6 6"} stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function FooterLink({ label, href }: { label: string; href: string }) {
  return href.startsWith("/") ? <Link className="footer-link" href={href}>{label}</Link> : <a className="footer-link" href={href}>{label}</a>;
}

export default function LandingFooter() {
  const backToTop = () => window.scrollTo({ top: 0, behavior: "smooth" });

  return (
    <footer className="fence-footer" id="footer" data-motion-section="true" data-header-theme="dark" aria-labelledby="footer-title">
      <span className="footer-texture" aria-hidden="true" />
      <div className="footer-boundary" aria-hidden="true" />
      <div className="footer-ready-wrap">
        <Link className="footer-ready-card" href="/pricing">
          <span><strong>See the plans.</strong><small>Simple pricing, billed securely through Stripe.</small></span>
          <i className="footer-ready-orb" aria-hidden="true" />
          <b aria-hidden="true"><Arrow /></b>
        </Link>
      </div>
      <div className="footer-shell">
        <section className="footer-brand" aria-labelledby="footer-title">
          <div className="footer-wordmark" aria-label="Dream Study"><i>DS</i><strong>Dream Study</strong></div>
          <h2 id="footer-title"><HeadlineLine>A <span className="footer-oval">clearer</span> path</HeadlineLine><HeadlineLine>from study to <span className="footer-lime">career.</span></HeadlineLine></h2>
          <p>Compare the cost. Test the outcome. Plan the next move.</p>
        </section>
        <div className="footer-navigation" aria-label="Footer navigation">
          {footerColumns.map((column) => <nav className="footer-column" aria-labelledby={`footer-${column.title.toLowerCase()}`} key={column.title}><h3 id={`footer-${column.title.toLowerCase()}`}>{column.title}</h3><ul>{column.links.map((link) => <li key={link.label}><FooterLink {...link} /></li>)}</ul></nav>)}
        </div>
      </div>
      <div className="footer-sources"><span>Data sources</span><ul>{dataSources.map((source) => <li key={source.label}><a href={source.href} target="_blank" rel="noopener noreferrer">{source.label}</a></li>)}</ul></div>
      <div className="footer-legal"><p>© 2026 Dream Study. Education-to-career decision planning.</p><div className="footer-legal-actions">{legalLinks.map((link) => <FooterLink key={link.href} {...link} />)}<button className="footer-back-to-top" type="button" aria-label="Back to top" onClick={backToTop}><Arrow up /></button></div></div>
    </footer>
  );
}
