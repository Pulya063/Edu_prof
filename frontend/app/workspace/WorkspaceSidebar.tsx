"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import WorkspaceNav from "./WorkspaceNav";
import { restoreRail, setRailCollapsed } from "@/lib/railState";
import "../styles/workspace-rail.css";

export default function WorkspaceSidebar() {
  const pathname = usePathname();
  const [open, setOpen] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const backdrop = useRef<HTMLButtonElement>(null);
  const rail = useRef<HTMLElement>(null);

  // Pages fold the rail too, so the button reads the actual state.
  useEffect(() => {
    restoreRail();
    const root = document.documentElement;
    const sync = () => setCollapsed(root.dataset.wsRail === "collapsed");
    sync();
    const observer = new MutationObserver(sync);
    observer.observe(root, { attributes: true, attributeFilter: ["data-ws-rail"] });
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    setOpen(false);
    // Desktop scrolls inside .workspace-main, so a new page must start at its top.
    document.querySelector(".workspace-main")?.scrollTo({ top: 0 });
  }, [pathname]);

  useEffect(() => {
    if (!open) return;
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    // Hold the page still without overflow:hidden: that removes the scrollbar, and the page widens and shifts.
    const holdPage = (event: WheelEvent | TouchEvent) => {
      const zooming = event.ctrlKey || ("touches" in event && event.touches.length > 1);
      if (!zooming && event.cancelable) event.preventDefault();
    };
    const layers = [backdrop.current, rail.current];
    layers.forEach((layer) => {
      layer?.addEventListener("wheel", holdPage, { passive: false });
      layer?.addEventListener("touchmove", holdPage, { passive: false });
    });
    window.addEventListener("keydown", closeOnEscape);
    return () => {
      layers.forEach((layer) => {
        layer?.removeEventListener("wheel", holdPage);
        layer?.removeEventListener("touchmove", holdPage);
      });
      window.removeEventListener("keydown", closeOnEscape);
    };
  }, [open]);

  return (
    <>
      <button
        className="workspace-menu-toggle"
        type="button"
        aria-label={open ? "Close workspace navigation" : "Open workspace navigation"}
        aria-controls="workspace-navigation"
        aria-expanded={open}
        onClick={() => setOpen((current) => !current)}
      >
        <span aria-hidden="true" />
        <span aria-hidden="true" />
        <span aria-hidden="true" />
      </button>
      <button
        ref={backdrop}
        className="workspace-sidebar-backdrop"
        type="button"
        aria-label="Close workspace navigation"
        data-open={open}
        onClick={() => setOpen(false)}
      />
      <aside ref={rail} id="workspace-navigation" className="workspace-rail" aria-label="Workspace navigation" data-open={open}>
        <div className="workspace-rail-head">
          {/* Logo and name as one block: centred under the close button on phones. */}
          <div className="workspace-rail-brand">
            <Link href="/workspace/overview" className="workspace-brand" aria-label="Dream Study workspace">
              <span aria-hidden="true">DS</span><b>Dream Study</b>
            </Link>
          </div>
          {/* Sits on the rail's edge next to the logo, so it is in the same place folded or not. */}
          <button type="button" className="workspace-rail-toggle" aria-pressed={collapsed}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"} title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            onClick={() => setRailCollapsed(!collapsed)}>
            <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><path d="m15 6-6 6 6 6" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" /></svg>
          </button>
        </div>
        <WorkspaceNav />
        <div className="workspace-rail-foot">
          <Link href="/contact" className="workspace-help-link" title="Help">
            <span className="workspace-help-icon" aria-hidden="true">?</span><span className="workspace-nav-label">Help</span>
          </Link>
          <p>Education today.<br />A brighter tomorrow.</p>
        </div>
      </aside>
    </>
  );
}
