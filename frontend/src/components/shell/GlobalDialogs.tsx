import { toast } from "sonner";
import { Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { ApiKeySettings } from "@/components/ApiKeySettings";
import { ExportImportDialog } from "@/components/ExportImportDialog";
import { KeyboardShortcutsDialog } from "@/components/KeyboardShortcutsDialog";
import { ClusterDialogs } from "@/components/shell/ClusterPanel";
import { useGraphStore } from "@/stores/graphStore";
import { useProjectStore } from "@/stores/projectStore";
import { useUIStore } from "@/stores/uiStore";

/** Confirmation before deleting entities (Del key, dock bulk action). */
function DeleteConfirmDialog() {
  const ids = useUIStore((s) => s.pendingDeleteIds);
  const cancelDelete = useUIStore((s) => s.cancelDelete);
  const currentProject = useProjectStore((s) => s.currentProject);
  const entities = useGraphStore((s) => s.entities);
  const removeEntities = useGraphStore((s) => s.removeEntities);

  const count = ids?.length ?? 0;
  const first = ids?.[0] ? entities.get(ids[0]) : undefined;
  const label = count === 1 && first ? `“${first.value}”` : `${count} entities`;

  const confirm = async () => {
    if (!currentProject || !ids) return;
    cancelDelete();
    await removeEntities(currentProject.id, ids);
    toast.success(`Deleted ${count === 1 ? "1 entity" : `${count} entities`}`, {
      description: "Undo with Ctrl+Z.",
    });
  };

  return (
    <Dialog open={count > 0} onOpenChange={(open) => !open && cancelDelete()}>
      <DialogContent className="sm:max-w-md" showCloseButton={false}>
        <DialogHeader>
          <DialogTitle className="text-[15px]">Delete {label}?</DialogTitle>
          <DialogDescription>
            Their relationships are deleted too. You can undo this with Ctrl+Z.
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="ghost" onClick={cancelDelete}>
            Cancel
          </Button>
          <Button variant="destructive" onClick={() => void confirm()} autoFocus>
            <Trash2 className="size-4" /> Delete
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** All app-level dialogs, driven by uiStore. */
export function GlobalDialogs() {
  const { shortcutsOpen, setShortcutsOpen, exportImportOpen, setExportImportOpen, apiKeysOpen, setApiKeysOpen } =
    useUIStore();
  return (
    <>
      <DeleteConfirmDialog />
      <ClusterDialogs />
      <KeyboardShortcutsDialog open={shortcutsOpen} onClose={() => setShortcutsOpen(false)} />
      <ExportImportDialog open={exportImportOpen} onClose={() => setExportImportOpen(false)} />
      <ApiKeySettings open={apiKeysOpen} onClose={() => setApiKeysOpen(false)} />
    </>
  );
}
