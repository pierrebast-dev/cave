import { create } from "zustand";
import { persist } from "zustand/middleware";

/**
 * Shell UI state (panels, dialogs, palette). Kept apart from graphStore so
 * layout changes never re-render the graph logic.
 *
 * Only the panel open/closed flags are persisted; dialogs always start closed.
 */
export type RightPanelMode = "inspector" | "agent";

interface UIState {
  leftOpen: boolean;
  rightOpen: boolean;
  rightMode: RightPanelMode;
  commandOpen: boolean;
  shortcutsOpen: boolean;
  exportImportOpen: boolean;
  apiKeysOpen: boolean;
  /** Entity ids waiting for delete confirmation (null = dialog closed). */
  pendingDeleteIds: string[] | null;

  setLeftOpen: (open: boolean) => void;
  toggleLeft: () => void;
  setRightOpen: (open: boolean) => void;
  /** Open the right panel in a mode; if it already shows that mode, close it. */
  toggleRight: (mode: RightPanelMode) => void;
  setCommandOpen: (open: boolean) => void;
  setShortcutsOpen: (open: boolean) => void;
  setExportImportOpen: (open: boolean) => void;
  setApiKeysOpen: (open: boolean) => void;
  requestDelete: (ids: string[]) => void;
  cancelDelete: () => void;
}

export const useUIStore = create<UIState>()(
  persist(
    (set, get) => ({
      leftOpen: true,
      rightOpen: true,
      rightMode: "inspector",
      commandOpen: false,
      shortcutsOpen: false,
      exportImportOpen: false,
      apiKeysOpen: false,
      pendingDeleteIds: null,

      setLeftOpen: (leftOpen) => set({ leftOpen }),
      toggleLeft: () => set({ leftOpen: !get().leftOpen }),
      setRightOpen: (rightOpen) => set({ rightOpen }),
      toggleRight: (mode) => {
        const { rightOpen, rightMode } = get();
        if (rightOpen && rightMode === mode) set({ rightOpen: false });
        else set({ rightOpen: true, rightMode: mode });
      },
      setCommandOpen: (commandOpen) => set({ commandOpen }),
      setShortcutsOpen: (shortcutsOpen) => set({ shortcutsOpen }),
      setExportImportOpen: (exportImportOpen) => set({ exportImportOpen }),
      setApiKeysOpen: (apiKeysOpen) => set({ apiKeysOpen }),
      requestDelete: (ids) => set({ pendingDeleteIds: ids.length ? ids : null }),
      cancelDelete: () => set({ pendingDeleteIds: null }),
    }),
    {
      name: "cave-ui",
      partialize: (s) => ({
        leftOpen: s.leftOpen,
        rightOpen: s.rightOpen,
        rightMode: s.rightMode,
      }),
    },
  ),
);
