"use client";

import * as React from "react";

/**
 * Multi-select state for a list. Used by the task lists, the jobs board and the trash page for bulk actions.
 * `ids` must be in display order so shift-click ranges match what the user sees.
 * Items that leave the list are dropped from the selection.
 */
export function useSelection(ids: string[]) {
  const [selected, setSelected] = React.useState<Set<string>>(new Set());
  // The item clicked last: a shift-click selects from here.
  const anchor = React.useRef<string | null>(null);
  // A string, because callers build a new array on every render and an effect on the array would always run.
  const key = ids.join(",");

  React.useEffect(() => {
    const visible = new Set(key ? key.split(",") : []);
    setSelected((prev) => {
      const next = new Set([...prev].filter((id) => visible.has(id)));
      // Returning the same Set avoids a needless render.
      return next.size === prev.size ? prev : next;
    });
  }, [key]);

  const clear = React.useCallback(() => {
    anchor.current = null;
    setSelected(new Set());
  }, []);

  /** Switches one item, or with `range` everything between the last clicked item and this one. */
  function toggle(id: string, range = false) {
    const from = range && anchor.current ? ids.indexOf(anchor.current) : -1;
    const to = ids.indexOf(id);
    setSelected((prev) => {
      const next = new Set(prev);
      // The clicked item decides for the whole range: all on or all off.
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

  // Escape clears the selection. The listener exists only while something is selected.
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
