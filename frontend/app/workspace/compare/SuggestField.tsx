"use client";

import { KeyboardEvent, ReactNode, useEffect, useId, useRef, useState } from "react";
import { workspaceFetch } from "@/lib/api/workspace";
import type { UniversitySuggestionsResponse } from "@/lib/api/generated";

type Props = {
  field: "name" | "city" | "programme";
  country: string;
  value: string;
  onChange: (value: string) => void;
  /** Called when a suggestion is picked: the search runs with it. */
  onPick: (value: string) => void;
  icon: ReactNode;
  label: string;
  placeholder: string;
  className?: string;
};

/** A search-bar input with type-ahead suggestions from the catalogue (combobox pattern). */
export default function SuggestField({ field, country, value, onChange, onPick, icon, label, placeholder, className = "" }: Props) {
  const [items, setItems] = useState<UniversitySuggestionsResponse["items"]>([]);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const typed = useRef(false);
  const listId = useId();

  useEffect(() => {
    // Only what the person types asks for suggestions; a picked or cleared value does not reopen the list.
    if (!typed.current || value.trim().length < 2) { setItems([]); return; }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      const params = new URLSearchParams({ field, q: value.trim(), country });
      workspaceFetch<UniversitySuggestionsResponse>(`/api/workspace/universities/suggest?${params}`, { signal: controller.signal })
        .then((result) => { setItems(result.items); setActive(-1); setOpen(true); })
        .catch(() => { /* suggestions are optional; typing and Search still work */ });
    }, 200);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [field, country, value]);

  function pick(next: string) {
    typed.current = false;
    setOpen(false); setItems([]);
    onPick(next);
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    const shown = open && items.length > 0;
    if (event.key === "ArrowDown" && shown) { event.preventDefault(); setActive((index) => (index + 1) % items.length); }
    else if (event.key === "ArrowUp" && shown) { event.preventDefault(); setActive((index) => (index <= 0 ? items.length - 1 : index - 1)); }
    else if (event.key === "Enter" && shown && active >= 0) { event.preventDefault(); pick(items[active].value); }
    else if (event.key === "Escape" && shown) { event.preventDefault(); event.stopPropagation(); setOpen(false); }
    else if (event.key === "Enter") { typed.current = false; setOpen(false); }
  }

  const shown = open && items.length > 0;
  return (
    <div className={`compare-search-field ${className}`}>
      {icon}
      <input value={value} autoComplete="off" aria-label={label} placeholder={placeholder}
        role="combobox" aria-expanded={shown} aria-controls={listId} aria-autocomplete="list"
        aria-activedescendant={shown && active >= 0 ? `${listId}-${active}` : undefined}
        onChange={(event) => { typed.current = true; onChange(event.target.value); }}
        onKeyDown={onKeyDown}
        onFocus={() => { if (items.length) setOpen(true); }}
        onBlur={() => window.setTimeout(() => setOpen(false), 120)} />
      {shown && <ul className="compare-suggest" role="listbox" id={listId} aria-label={`${label} suggestions`}>
        {items.map((item, index) => (
          <li key={item.value} id={`${listId}-${index}`} role="option" aria-selected={index === active}
            className={index === active ? "is-active" : ""}
            onMouseDown={(event) => { event.preventDefault(); pick(item.value); }} onMouseEnter={() => setActive(index)}>
            <span>{item.value}</span>
            {item.count ? <small>{field === "city" ? `${item.count} ${item.count === 1 ? "university" : "universities"}` : `${item.count} ${item.count === 1 ? "offer" : "offers"}`}</small> : null}
          </li>
        ))}
      </ul>}
    </div>
  );
}
