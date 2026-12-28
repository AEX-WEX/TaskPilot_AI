"use client";

import { create } from "zustand";

export type ViewMode = "list" | "board" | "calendar";
export type QuickAddMode = "capture" | "task";

interface UIState {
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

  sidebarOpen: boolean;
  setSidebarOpen: (open: boolean) => void;

  viewModes: Record<string, ViewMode>;
  setViewMode: (key: string, mode: ViewMode) => void;

  focusSearchTick: number;
  requestSearchFocus: () => void;
}

export const useUI = create<UIState>((set) => ({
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

  viewModes: {},
  setViewMode: (key, mode) => set((state) => ({ viewModes: { ...state.viewModes, [key]: mode } })),

  focusSearchTick: 0,
  requestSearchFocus: () => set((state) => ({ focusSearchTick: state.focusSearchTick + 1 })),
}));
