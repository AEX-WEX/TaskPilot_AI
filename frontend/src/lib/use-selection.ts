"use client";

import * as React from "react";

/**
 * Multi-select state for a list. `ids` must be in display order so shift-click ranges match
 * what the user sees. Items that leave the list are dropped from the selection.
 */
export function useSelection(ids: string[]) {
  const [selected, setSelected] = React.useState<Set<string>>(new Set());
  const anchor = React.useRef<string | null>(null);
  const key = ids.join(",");

  React.useEffect(() => {
    const visible = new Set(key ? key.split(",") : []);
    setSelected((prev) => {
      const next = new Set([...prev].filter((id) => visible.has(id)));
      return next.size === prev.size ? prev : next;
    });
  }, [key]);

  const clear = React.useCallback(() => {
    anchor.current = null;
    setSelected(new Set());
  }, []);

  function toggle(id: string, range = false) {
    const from = range && anchor.current ? ids.indexOf(anchor.current) : -1;
    const to = ids.indexOf(id);
    setSelected((prev) => {
      const next = new Set(prev);
      const turnOn = !prev.has(id);
      const targets = from >= 0 && to >= 0 ? ids.slice(Math.min(from, to), Math.max(from, to) + 1) : [id];
      for (const target of targets) {
        if (turnOn) next.add(target);
        else next.delete(target);
      }
      return next;
    });
    anchor.current = id;
  }

  const all = ids.length > 0 && selected.size === ids.length;

  React.useEffect(() => {
    if (selected.size === 0) return;
    function onKeyDown(e: KeyboardEvent) {
      // Open dialogs and menus handle Escape first and mark the event as prevented.
      if (e.key === "Escape" && !e.defaultPrevented) clear();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [selected.size, clear]);

  return {
    selected,
    ids: Array.from(selected),
    count: selected.size,
    all,
    some: selected.size > 0 && !all,
    toggle,
    toggleAll: () => (all ? clear() : setSelected(new Set(ids))),
    clear,
  };
}

export type Selection = ReturnType<typeof useSelection>;
