import { useState } from "react";
import { Download, Keyboard } from "lucide-react";

import { ExportImportDialog } from "./ExportImportDialog";
import { KeyboardShortcutsDialog } from "./KeyboardShortcutsDialog";

export function RightToolbar() {
  const [showExportImport, setShowExportImport] = useState(false);
  const [showShortcuts, setShowShortcuts] = useState(false);

  return (
    <>
      <div className="flex h-full w-10 flex-col items-center gap-1 bg-surface px-1 py-2">
        <button
          onClick={() => setShowExportImport(true)}
          className="p-2 text-text-muted hover:text-text hover:bg-surface-hover rounded"
          title="Export / Import"
        >
          <Download size={14} />
        </button>

        <button
          onClick={() => setShowShortcuts(true)}
          className="p-2 text-text-muted hover:text-text hover:bg-surface-hover rounded"
          title="Keyboard shortcuts"
        >
          <Keyboard size={14} />
        </button>
      </div>

      <ExportImportDialog
        open={showExportImport}
        onClose={() => setShowExportImport(false)}
      />
      <KeyboardShortcutsDialog
        open={showShortcuts}
        onClose={() => setShowShortcuts(false)}
      />
    </>
  );
}
