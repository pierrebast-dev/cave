import { useEffect } from "react";
import { useGraphStore } from "../stores/graphStore";
import { useProjectStore } from "../stores/projectStore";
import { useUIStore } from "../stores/uiStore";
import { getSigmaRef } from "../stores/sigmaRef";
import { viewForKey } from "../lib/views";
import { fitGraphToView } from "../lib/graphCamera";

/** True when the key event comes from a text field (shortcuts must not fire). */
function isTyping(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  if (!el) return false;
  return el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.isContentEditable;
}

/** True while a modal (dialog, sheet, palette) is open: global keys stay quiet. */
function modalOpen(): boolean {
  return Boolean(document.querySelector('[role="dialog"][data-state="open"], [role="alertdialog"][data-state="open"]'));
}

/**
 * Global shortcuts (PLAN.md › QUALITÉ UI):
 *   ⌘K / Ctrl+K  search palette          1–4  switch view
 *   Esc          deselect, then close panels
 *   Del          delete selection (with confirmation)
 *   Ctrl+Z / Y   undo / redo              + − 0  zoom (graph)
 *   ?            keyboard shortcuts
 */
export function useKeyboardShortcuts() {
  const { selectedNodeIds, selectedEdgeId, removeEdge, clearSelection, performUndo, performRedo, setCenterView } =
    useGraphStore();
  const { currentProject } = useProjectStore();

  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      const ctrl = e.ctrlKey || e.metaKey;
      const ui = useUIStore.getState();

      // ⌘K works everywhere, even inside inputs.
      if (ctrl && e.key.toLowerCase() === "k") {
        e.preventDefault();
        ui.setCommandOpen(!ui.commandOpen);
        return;
      }

      // defaultPrevented: a dialog/menu already consumed this key (e.g. Esc closing it).
      if (e.defaultPrevented || isTyping(e.target) || modalOpen()) return;

      const sigma = getSigmaRef();

      if (ctrl && e.key.toLowerCase() === "z" && !e.shiftKey) {
        e.preventDefault();
        if (currentProject) void performUndo(currentProject.id);
        return;
      }
      if ((ctrl && e.key.toLowerCase() === "y") || (ctrl && e.key.toLowerCase() === "z" && e.shiftKey)) {
        e.preventDefault();
        if (currentProject) void performRedo(currentProject.id);
        return;
      }
      if (ctrl || e.altKey) return;

      // 1–4: switch view
      const view = viewForKey(e.key);
      if (view) {
        e.preventDefault();
        setCenterView(view);
        return;
      }

      // Delete / Backspace: entities need confirmation; a single edge is undoable.
      if (e.key === "Delete" || e.key === "Backspace") {
        if (!currentProject) return;
        if (selectedNodeIds.size > 0) {
          e.preventDefault();
          ui.requestDelete([...selectedNodeIds]);
        } else if (selectedEdgeId) {
          e.preventDefault();
          void removeEdge(currentProject.id, selectedEdgeId);
        }
        return;
      }

      // Esc: first clear the selection, then close side panels.
      if (e.key === "Escape") {
        if (selectedNodeIds.size > 0 || selectedEdgeId) clearSelection();
        else if (ui.rightOpen) ui.setRightOpen(false);
        else if (ui.leftOpen) ui.setLeftOpen(false);
        return;
      }

      if (e.key === "+" || e.key === "=") {
        e.preventDefault();
        sigma?.getCamera().animatedZoom({ duration: 200 });
      } else if (e.key === "-") {
        e.preventDefault();
        sigma?.getCamera().animatedUnzoom({ duration: 200 });
      } else if (e.key === "0") {
        e.preventDefault();
        fitGraphToView(sigma, { duration: 200 });
      } else if (e.key === "?") {
        e.preventDefault();
        ui.setShortcutsOpen(true);
      }
    };

    document.addEventListener("keydown", handler);
    return () => document.removeEventListener("keydown", handler);
  }, [selectedNodeIds, selectedEdgeId, currentProject, removeEdge, clearSelection, performUndo, performRedo, setCenterView]);
}
