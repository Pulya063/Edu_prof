"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { Icon, Topography, WorkspacePageHeader } from "../WorkspaceUI";
import { WorkspaceUniversity, WorkspaceUniversityDetails, workspaceFetch } from "@/lib/api/workspace";
import type { UniversityLookupResponse } from "@/lib/api/generated";
import UniversityDetails from "../universities/UniversityDetails";
import Dropdown, { type DropdownOption } from "./Dropdown";
import SuggestField from "./SuggestField";
import { formatMoney } from "@/lib/api/decimal";
import { foldRail } from "@/lib/railState";
import "../../styles/compare-split.css";

const SELECTED_PARAM = "university";

function readSelectedFromUrl(): string {
  return new URLSearchParams(window.location.search).get(SELECTED_PARAM) || "";
}

function urlWithSelected(id: string): string {
  const url = new URL(window.location.href);
  if (id) url.searchParams.set(SELECTED_PARAM, id); else url.searchParams.delete(SELECTED_PARAM);
  return `${url.pathname}${url.search}${url.hash}`;
}

const SORTS: DropdownOption[] = [
  { value: "relevance", label: "Most relevant" },
  { value: "fee_low", label: "Lowest tuition" },
  { value: "fee_high", label: "Highest tuition" },
  { value: "programmes", label: "Most programmes" },
  { value: "name", label: "Name A–Z" },
];
const COUNTRIES: DropdownOption[] = [{ value: "Poland", label: "Poland" }, { value: "Ukraine", label: "Ukraine" }];
const QUICK_PROGRAMMES = ["Informatyka", "Medycyna", "Prawo", "Ekonomia", "Psychologia", "Zarządzanie"];

// `programme` is what is typed in the bar; `fields` are the quick chips, several at once. A university matches any of them.
type Search = { q: string; programme: string; fields: string[]; city: string };
const EMPTY_SEARCH: Search = { q: "", programme: "", fields: [], city: "" };

// Fees are published in PLN or UAH; they are shown in the currency chosen in Settings.
function money(value: number, currency: string) {
  return formatMoney(value, currency);
}

export default function CompareClient() {
  const [country, setCountry] = useState("Poland");
  // What is typed in the bar; the list only changes when Search is pressed (or Enter).
  const [draft, setDraft] = useState<Search>(EMPTY_SEARCH);
  const [search, setSearch] = useState<Search>(EMPTY_SEARCH);
  const [hasFees, setHasFees] = useState(false);
  const [sort, setSort] = useState("relevance");
  const [universities, setUniversities] = useState<WorkspaceUniversity[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [details, setDetails] = useState<WorkspaceUniversityDetails | null>(null);
  const [detailsError, setDetailsError] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  // True while the open panel owns a history entry, so closing can pop it instead of stacking entries.
  const pushedEntry = useRef(false);
  const panelHeading = useRef<HTMLHeadingElement>(null);
  const returnFocusId = useRef("");

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setError("");
    const params = new URLSearchParams({ country, q: search.q, city: search.city, sort, limit: "60", ...(hasFees ? { has_fees: "1" } : {}) });
    for (const programme of [search.programme, ...search.fields]) if (programme) params.append("programme", programme);
    workspaceFetch<WorkspaceUniversity[]>(`/api/workspace/universities?${params}`, { signal: controller.signal })
      .then(setUniversities)
      .catch((reason) => { if (reason.name !== "AbortError") setError(reason.message); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [country, search, hasFees, sort]);

  // A name the catalogue does not know is looked up in the official register (RAD-on / EDEBO) by a Celery job.
  const [lookup, setLookup] = useState<{ key: string; status: UniversityLookupResponse["status"] | "timeout"; found: number } | null>(null);
  const lookupKey = `${country}|${search.q.trim().toLowerCase()}`;
  const lookupsStarted = useRef(new Set<string>());
  useEffect(() => {
    if (loading || error || universities.length || search.q.trim().length < 3 || lookupsStarted.current.has(lookupKey)) return;
    if (!["Poland", "Ukraine"].includes(country)) return;
    lookupsStarted.current.add(lookupKey);
    let cancelled = false;
    let finished = false;
    const key = lookupKey;
    setLookup({ key, status: "queued", found: 0 });
    const finish = (status: UniversityLookupResponse["status"] | "timeout", found = 0) => {
      if (cancelled) return;
      finished = true;
      setLookup({ key, status, found });
      if (status === "done" && found) setSearch((current) => ({ ...current }));  // run the same search again
    };
    (async () => {
      try {
        let result = await workspaceFetch<UniversityLookupResponse>("/api/workspace/universities/lookup", { method: "POST", body: JSON.stringify({ q: search.q.trim(), country }) });
        for (let attempt = 0; result.task_id && (result.status === "queued" || result.status === "running"); attempt += 1) {
          if (attempt >= 45) { finish("timeout"); return; }
          if (!cancelled) setLookup({ key, status: result.status, found: 0 });
          await new Promise((resolve) => window.setTimeout(resolve, 2000));
          if (cancelled) return;
          result = await workspaceFetch<UniversityLookupResponse>(`/api/workspace/universities/lookup/${encodeURIComponent(result.task_id)}`);
        }
        finish(result.status, result.found.length);
      } catch { finish("unavailable"); }
    })();
    // An interrupted lookup (e.g. React's dev double-run) may start again; a finished one is not repeated.
    return () => { cancelled = true; if (!finished) lookupsStarted.current.delete(key); };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loading, error, universities.length, lookupKey]);
  const lookupHere = lookup && lookup.key === lookupKey ? lookup : null;

  function runSearch(next: Search = draft) {
    setDraft(next);
    setSearch({ q: next.q.trim(), programme: next.programme.trim(), fields: next.fields, city: next.city.trim() });
  }

  function toggleField(name: string) {
    const fields = search.fields.includes(name) ? search.fields.filter((field) => field !== name) : [...search.fields, name];
    runSearch({ ...draft, fields });
  }

  const activeFilters = [
    search.q && { key: "q", label: `Name: ${search.q}` },
    search.programme && { key: "programme", label: `Programme: ${search.programme}` },
    ...search.fields.map((name) => ({ key: `field:${name}`, label: name })),
    search.city && { key: "city", label: `City: ${search.city}` },
    hasFees && { key: "fees", label: "Published fees" },
  ].filter(Boolean) as { key: string; label: string }[];

  function clearFilter(key: string) {
    if (key === "fees") { setHasFees(false); return; }
    if (key.startsWith("field:")) { toggleField(key.slice("field:".length)); return; }
    runSearch({ ...draft, [key]: "" });
  }

  // A shared or reloaded link (?university=…) opens the panel; browser Back closes it.
  useEffect(() => {
    setSelectedId(readSelectedFromUrl());
    const syncFromUrl = () => { pushedEntry.current = false; setSelectedId(readSelectedFromUrl()); };
    window.addEventListener("popstate", syncFromUrl);
    return () => window.removeEventListener("popstate", syncFromUrl);
  }, []);

  useEffect(() => {
    if (!selectedId) { setDetails(null); return; }
    const controller = new AbortController();
    setDetails(null); setDetailsError("");
    workspaceFetch<WorkspaceUniversityDetails>(`/api/workspace/universities/${encodeURIComponent(selectedId)}`, { signal: controller.signal })
      .then(setDetails)
      .catch((reason) => { if (reason.name !== "AbortError") setDetailsError(reason.message); });
    return () => controller.abort();
  }, [selectedId]);

  const open = useCallback((id: string) => {
    returnFocusId.current = id;
    if (id === readSelectedFromUrl()) return;
    if (readSelectedFromUrl()) window.history.replaceState(window.history.state, "", urlWithSelected(id));
    else { window.history.pushState(window.history.state, "", urlWithSelected(id)); pushedEntry.current = true; }
    setSelectedId(id);
  }, []);

  const close = useCallback(() => {
    if (pushedEntry.current) { pushedEntry.current = false; window.history.back(); }
    else window.history.replaceState(window.history.state, "", urlWithSelected(""));
    setSelectedId("");
  }, []);

  // Esc closes; the sidebar folds to icons while the panel is open; mobile locks the page behind the full-screen panel.
  useEffect(() => {
    if (!selectedId) return;
    const root = document.documentElement;
    const unfoldRail = foldRail();
    root.dataset.wsDetailOpen = "true";
    const closeOnEscape = (event: KeyboardEvent) => { if (event.key === "Escape") close(); };
    window.addEventListener("keydown", closeOnEscape);
    return () => {
      unfoldRail();
      delete root.dataset.wsDetailOpen;
      window.removeEventListener("keydown", closeOnEscape);
    };
  }, [selectedId, close]);

  useEffect(() => {
    if (selectedId) { panelHeading.current?.focus({ preventScroll: true }); return; }
    if (returnFocusId.current) {
      document.querySelector<HTMLElement>(`[data-university-id="${CSS.escape(returnFocusId.current)}"]`)?.focus({ preventScroll: true });
    }
  }, [selectedId]);

  const selected = universities.find((item) => item.id === selectedId);
  const title = details?.name || selected?.name || "University";

  return (
    <main className="sketch-page compare-page">
      <WorkspacePageHeader section="Compare Universities" title="Compare your education options" highlight="education options" description="Explore universities, compare key details and find the best fit for your goals." >
        <form className="compare-search" role="search" onSubmit={(event) => { event.preventDefault(); runSearch(); }}>
          <SuggestField field="name" country={country} className="is-main" icon={<Icon name="search" />} label="University name" placeholder="University name"
            value={draft.q} onChange={(q) => setDraft({ ...draft, q })} onPick={(q) => runSearch({ ...draft, q })} />
          <SuggestField field="programme" country={country} icon={<Icon name="graduation" />} label="Programme" placeholder="Programme, e.g. Informatyka"
            value={draft.programme} onChange={(programme) => setDraft({ ...draft, programme })} onPick={(programme) => runSearch({ ...draft, programme })} />
          <SuggestField field="city" country={country} icon={<Icon name="pin" />} label="City" placeholder="City"
            value={draft.city} onChange={(city) => setDraft({ ...draft, city })} onPick={(city) => runSearch({ ...draft, city })} />
          <button type="submit" className="compare-search-button">Search</button>
        </form>
        <div className="compare-filters">
          <Dropdown label="Country" value={country} options={COUNTRIES} onChange={setCountry} icon={<Icon name="globe" size={17} />} />
          <button type="button" className={`compare-chip ${hasFees ? "is-on" : ""}`} aria-pressed={hasFees} onClick={() => setHasFees(!hasFees)}>Published fees</button>
          {QUICK_PROGRAMMES.map((name) => (
            <button key={name} type="button" className={`compare-chip ${search.fields.includes(name) ? "is-on" : ""}`} aria-pressed={search.fields.includes(name)}
              onClick={() => toggleField(name)}>{name}</button>
          ))}
          <div className="compare-sort"><Dropdown label="Sort by" value={sort} options={SORTS} onChange={setSort} /></div>
        </div>
      </WorkspacePageHeader>
      {error && <div className="workspace-status is-error">{error}</div>}
      <div className="compare-found">
        <p>{loading ? "Loading universities…" : `${universities.length} universities found`}</p>
        {activeFilters.length ? <ul className="compare-active">{activeFilters.map((filter) => (
          <li key={filter.key}><button type="button" onClick={() => clearFilter(filter.key)} aria-label={`Remove filter ${filter.label}`}>{filter.label} <span aria-hidden="true">×</span></button></li>
        ))}<li><button type="button" className="is-reset" onClick={() => { setHasFees(false); runSearch(EMPTY_SEARCH); }}>Clear all</button></li></ul> : null}
      </div>
      <div className={`compare-layout ${selectedId ? "has-detail" : ""}`}>
        <section className="university-grid" aria-label="University results">
          {universities.map((university, index) => (
            <button
              type="button"
              className={`sketch-card university-card ${index === 0 && !selectedId ? "is-featured" : ""} ${selectedId === university.id ? "is-selected" : ""}`}
              key={university.id}
              data-university-id={university.id}
              aria-pressed={selectedId === university.id}
              aria-controls={selectedId ? "university-panel" : undefined}
              onClick={() => open(university.id)}
            >
              {index === 0 && !selectedId && <Topography />}
              <div className="university-brand"><span className="university-mark">{university.name.split(/\s+/).map((part) => part[0]).join("").slice(0, 3)}</span><div><h2>{university.name}</h2><div className="location"><Icon name="pin" size={15} /> {university.city || university.country}, {university.country}</div></div></div>
              <div className="university-stats">
                <div><strong>{university.fee_min != null && university.fee_currency
                  ? `${university.fee_max != null && university.fee_max !== university.fee_min ? "from " : ""}${money(university.fee_min, university.fee_currency)}`
                  : university.annual_tuition != null && university.currency ? money(university.annual_tuition, university.currency) : "—"}</strong><span>Tuition a year</span></div>
                <div><strong>{university.programme_count ?? "—"}</strong><span>Programmes</span></div>
                <div><strong>{university.website ? university.website.replace(/^https?:\/\/(www\.)?/, "").replace(/\/$/, "") : "—"}</strong><span>Website</span></div>
              </div>
              {university.verified_facts ? <span className="university-verified">Verified data</span> : null}
            </button>
          ))}
          {!loading && !universities.length && (lookupHere && lookupHere.status !== "known" ? (
            <div className="workspace-status compare-lookup" role="status" aria-live="polite">
              {lookupHere.status === "queued" || lookupHere.status === "running" ? <><span className="compare-lookup-spinner" aria-hidden="true" />Dream Study does not know “{search.q}” yet. Searching the official register ({country === "Poland" ? "RAD-on" : "EDEBO"})…</>
                : lookupHere.status === "done" && lookupHere.found ? "Found in the official register and added. Loading…"
                : lookupHere.status === "done" ? `“${search.q}” is not in the official register of ${country}. Check the spelling or try part of the name.`
                : lookupHere.status === "timeout" ? "The register search is still running in the background. Search again in a minute."
                : "The official register could not be reached right now. Try again later."}
            </div>
          ) : <div className="workspace-status">No universities match these filters.</div>)}
        </section>
        {selectedId && (
          <aside id="university-panel" className="university-panel" aria-labelledby="university-panel-title">
            <header className="university-panel-bar">
              <button type="button" className="university-panel-back" onClick={close}><span aria-hidden="true">←</span> Universities</button>
              <h2 id="university-panel-title" ref={panelHeading} tabIndex={-1}>{title}</h2>
              <Link href={`/workspace/universities/${encodeURIComponent(selectedId)}`} className="university-panel-full">Full page</Link>
              <button type="button" className="university-panel-close" aria-label="Close university details" onClick={close}>×</button>
            </header>
            <div className="university-panel-body">
              {detailsError ? <div className="workspace-status is-error">{detailsError}</div>
                : details ? <UniversityDetails university={details} compact />
                : <div className="workspace-status" role="status">Loading university details…</div>}
            </div>
          </aside>
        )}
      </div>
    </main>
  );
}
