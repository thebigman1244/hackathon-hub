import { useEffect, useRef } from "react";

export const views = [
  ["overview", "Overview", "M3 3h7v8H3zM14 3h7v4h-7zM3 15h7v6H3zM14 11h7v10h-7z"],
  ["event", "Event plan", "M3 5h18v16H3zM3 10h18M8 3v5m8-5v5M8 15h4"],
  ["capacity", "Team readiness", "M3 17v-4m6 4V8m6 9V4M3 21h18M16 12l2 2 4-5"],
  ["tasks", "Tasks", "M3 5l2 2 4-4M3 12l2 2 4-4M3 19l2 2 4-4M13 5h8M13 12h8M13 19h8"],
  ["distribution", "Distribute work", "M9 3h6v5H9zM3 16h6v5H3zM15 16h6v5h-6zM12 8v4M6 16v-4h12v4"],
  ["contracts", "Contracts & handoffs", "M3 7h16l-4-4m6 14H5l4 4M19 7l-4 4M5 17l4-4"],
  ["messages", "Messages", "M3 4h18v13H9l-6 4zM7 9h10M7 13h6"],
  ["reviews", "Reviews", "M3 5h11v16H3zM6 3h5v4H6zM8 13l3 3L21 6"],
  ["files", "Files", "M3 20V4h7l2 3h9v13zM3 10h18"],
  ["memory", "Memory", "M12 6Q9 3 2 4v15q7-1 10 2 3-3 10-2V4q-7-1-10 2v15"],
  ["repository", "Repository", "M3 4a2 2 0 1 0 4 0 2 2 0 1 0-4 0M3 18a2 2 0 1 0 4 0 2 2 0 1 0-4 0M17 4a2 2 0 1 0 4 0 2 2 0 1 0-4 0M5 6v10M19 6v1q0 5-7 5t-7 5"],
  ["project", "Project context", "M5 3h10l4 4v14H5zM14 3v5h5M9 12h6M9 16h4"],
  ["activity", "Activity & Usage", "M2 12h5l3-9 4 18 3-9h5"],
  ["tools", "Tools", "M21 5l-4 4-3-3 4-4a6 6 0 0 0-8 8l-8 8 4 4 8-8a6 6 0 0 0 7-9z"],
  ["saver", "Saver", "M20 4C10 3 4 6 4 13a7 7 0 0 0 7 7c7 0 10-6 9-16zM3 21l12-12"],
  ["diagnostics", "Diagnostics", "M2 16a10 10 0 1 1 20 0v3H2zM12 16l5-6M6 14h.5M9 9h.5"],
  ["setup", "Setup & readiness", "M3 4h18v13H3zM8 21h8M12 17v4M8 10l3 3 5-6"],
  ["settings", "Settings", "M3 6h5m4 0h9M3 12h11m4 0h3M3 18h3m4 0h11M8 4h4v4H8zM14 10h4v4h-4zM6 16h4v4H6z"],
] as const;

export type View = typeof views[number][0];

export function currentView() {
  return views.find(([view]) => view === location.hash.slice(1).split("?")[0])?.[0];
}

export function WorkspaceNav({ view }: { view: View }) {
  const navigation = useRef<HTMLElement>(null);
  useEffect(() => {
    const nav = navigation.current;
    const target = nav?.querySelector<HTMLElement>("[aria-current]");
    if (nav && target && nav.scrollWidth > nav.clientWidth) {
      nav.scrollLeft += target.getBoundingClientRect().left - nav.getBoundingClientRect().left - 16;
    }
  }, [view]);
  return <nav ref={navigation} className="rail-nav" aria-label="Workspace">
    {views.map(([id, name, geometry]) =>
      <a key={id} data-section={id} href={`#${id}`} aria-current={view === id ? "page" : undefined}>
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" strokeLinecap="round"><path d={geometry}/></svg>
        {name}
      </a>
    )}
  </nav>;
}
