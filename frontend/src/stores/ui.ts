"use client";

/**
 * UI state shared across the app: which overlay is open, how the menu looks, list or board view.
 * Only the menu state is remembered (in localStorage); the rest starts fresh on every page load.
 */
import { create } from "zustand";

export type ViewMode = "list" | "board" | "calendar";
/** "capture" = free text that the AI turns into tasks; "task" = the normal form. */
export type QuickAddMode = "capture" | "task";

interface UIState {
  /** The task shown in the detail sheet; null = sheet closed. */
  selectedTaskId: string | null;
  openTask: (id: string) => void;
  closeTask: () => void;

  quickAddOpen: boolean;
  quickAddMode: QuickAddMode;
  setQuickAddOpen: (open: boolean, mode?: QuickAddMode) => void;

  commandOpen: boolean;
  setCommandOpen: (open: boolean) => void;

  shortcutsOpen: boolean;
  setShortcutsOpen: (open: boolean) => void;

  /** The menu as a drawer on small screens. */
  sidebarOpen: boolean;
  setSidebarOpen: (open: boolean) => void;

  /** Desktop menu folded down to icons. Remembered, like the folded groups. */
  navFolded: boolean;
  setNavFolded: (folded: boolean) => void;
  /** Ids of menu sections the user has folded. */
  closedGroups: string[];
  toggleGroup: (id: string) => void;
  /** Reads the saved menu state. Called by AppShell after mounting, because the server has no localStorage. */
  loadNav: () => void;

  /** Chosen view per task page, by its `viewKey`. A page without an entry uses its own default. */
  viewModes: Record<string, ViewMode>;
  setViewMode: (key: string, mode: ViewMode) => void;

  /** Goes up by one with each request to focus the search box. */
  focusSearchTick: number;
  requestSearchFocus: () => void;
}

const NAV_KEY = "taskpilot.nav";

function saveNav(nav: { navFolded: boolean; closedGroups: string[] }) {
  try {
    window.localStorage.setItem(NAV_KEY, JSON.stringify(nav));
  } catch {
    // Storage can be blocked; the menu then just opens in its default state.
  }
}

export const useUI = create<UIState>((set, get) => ({
  selectedTaskId: null,
  openTask: (id) => set({ selectedTaskId: id }),
  closeTask: () => set({ selectedTaskId: null }),

  quickAddOpen: false,
  quickAddMode: "capture",
  setQuickAddOpen: (open, mode) => set((s) => ({ quickAddOpen: open, quickAddMode: mode ?? s.quickAddMode })),

  commandOpen: false,
  setCommandOpen: (open) => set({ commandOpen: open }),

  shortcutsOpen: false,
  setShortcutsOpen: (open) => set({ shortcutsOpen: open }),

  sidebarOpen: false,
  setSidebarOpen: (open) => set({ sidebarOpen: open }),

  navFolded: false,
  setNavFolded: (folded) => {
    set({ navFolded: folded });
    saveNav({ navFolded: folded, closedGroups: get().closedGroups });
  },
  closedGroups: [],
  toggleGroup: (id) => {
    const closed = get().closedGroups;
    const closedGroups = closed.includes(id) ? closed.filter((g) => g !== id) : [...closed, id];
    set({ closedGroups });
    saveNav({ navFolded: get().navFolded, closedGroups });
  },
  loadNav: () => {
    try {
      const nav = JSON.parse(window.localStorage.getItem(NAV_KEY) ?? "{}");
      // Check the types: the saved text may be old or edited by hand.
      set({ navFolded: nav.navFolded === true, closedGroups: Array.isArray(nav.closedGroups) ? nav.closedGroups : [] });
    } catch {
      // Nothing usable saved.
    }
  },

  viewModes: {},
  setViewMode: (key, mode) => set((state) => ({ viewModes: { ...state.viewModes, [key]: mode } })),

  focusSearchTick: 0,
  requestSearchFocus: () => set((state) => ({ focusSearchTick: state.focusSearchTick + 1 })),
}));
