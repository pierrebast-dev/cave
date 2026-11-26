import { useRef, useState } from "react";
import { Download, Upload, X } from "lucide-react";
import { toast } from "sonner";
import { useProjectStore } from "../stores/projectStore";
import { useGraphStore } from "../stores/graphStore";
import { exportGraphImage } from "../stores/graphExport";
import { api } from "../api/client";

interface ExportImportDialogProps {
  open: boolean;
  onClose: () => void;
}

export function ExportImportDialog({ open, onClose }: ExportImportDialogProps) {
  const [tab, setTab] = useState<"export" | "import">("export");
  const [importing, setImporting] = useState(false);
  const [graphExporting, setGraphExporting] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const { currentProject } = useProjectStore();
  const { loadGraph } = useGraphStore();

  if (!open || !currentProject) return null;

  const handleExport = async (format: "json" | "csv" | "graphml") => {
    toast.success(`Exporting as ${format.toUpperCase()}...`);
    try {
      // Fetch through the API client so the optional API token header is sent.
      const blob = await api.export.download(currentProject.id, format);
      const ext = format === "csv" ? "zip" : format === "json" ? "ogi.json" : "graphml";
      const objectUrl = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = objectUrl;
      a.download = `${currentProject.name || "project"}.${ext}`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      toast.error(`Export failed: ${msg}`);
    }
  };

  const handleGraphExport = async () => {
    setGraphExporting(true);
    try {
      await exportGraphImage();
      toast.success("Graph image exported");
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      toast.error(`Graph export failed: ${msg}`);
    } finally {
      setGraphExporting(false);
    }
  };

  const handleImport = async (file: File) => {
    setImporting(true);
    try {
      const ext = file.name.split(".").pop()?.toLowerCase();
      let summary;
      if (ext === "json" || file.name.endsWith(".ogi.json")) {
        summary = await api.import.json(currentProject.id, file);
      } else if (ext === "csv") {
        summary = await api.import.csv(currentProject.id, file);
      } else if (ext === "graphml") {
        summary = await api.import.graphml(currentProject.id, file);
      } else if (ext === "mtgx") {
        summary = await api.import.maltego(currentProject.id, file);
      } else {
        toast.error("Unsupported file format. Use .json, .csv, .graphml, or .mtgx");
        setImporting(false);
        return;
      }

      toast.success(
        `Imported: ${summary.entities_added} added, ${summary.entities_merged} merged, ${summary.edges_added} edges`
      );
      // Reload graph to show imported data
      await loadGraph(currentProject.id);
      onClose();
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      toast.error(`Import failed: ${msg}`);
    } finally {
      setImporting(false);
    }
  };

  const tabClass = (t: string) =>
    `px-3 py-1.5 text-xs rounded-t ${
      tab === t
        ? "bg-surface text-text border-t border-x border-border"
        : "text-text-muted hover:text-text"
    }`;

  const btnClass =
    "w-full flex items-center gap-2 px-3 py-2 rounded text-xs text-text hover:bg-surface-hover border border-border";

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50">
      <div className="bg-bg border border-border rounded-lg shadow-xl w-[400px]">
        {/* Header */}
        <div className="flex items-center justify-between px-4 py-3 border-b border-border">
          <h2 className="text-sm font-semibold text-text">Export / Import</h2>
          <button
            onClick={onClose}
            className="p-1 rounded hover:bg-surface-hover text-text-muted"
          >
            <X size={14} />
          </button>
        </div>

        {/* Tabs */}
        <div className="flex gap-1 px-4 pt-3">
          <button onClick={() => setTab("export")} className={tabClass("export")}>
            <Download size={12} className="inline mr-1" />
            Export
          </button>
          <button onClick={() => setTab("import")} className={tabClass("import")}>
            <Upload size={12} className="inline mr-1" />
            Import
          </button>
        </div>

        {/* Content */}
        <div className="p-4">
          {tab === "export" ? (
            <div className="space-y-2">
              <p className="text-[10px] text-text-muted mb-3">
                Export all entities and edges from "{currentProject.name}"
              </p>
              <button onClick={() => void handleExport("json")} className={btnClass}>
                <Download size={14} className="text-action" />
                <div className="text-left">
                  <p className="font-medium">OpenGraph Intel JSON</p>
                  <p className="text-[10px] text-text-muted">Full project data, re-importable</p>
                </div>
              </button>
              <button onClick={() => void handleExport("csv")} className={btnClass}>
                <Download size={14} className="text-action" />
                <div className="text-left">
                  <p className="font-medium">CSV (ZIP)</p>
                  <p className="text-[10px] text-text-muted">Entities + edges as CSV files</p>
                </div>
              </button>
              <button onClick={() => void handleExport("graphml")} className={btnClass}>
                <Download size={14} className="text-action" />
                <div className="text-left">
                  <p className="font-medium">GraphML</p>
                  <p className="text-[10px] text-text-muted">Compatible with Gephi, yEd</p>
                </div>
              </button>
              <button
                onClick={handleGraphExport}
                disabled={graphExporting}
                className={`${btnClass} disabled:opacity-50 disabled:cursor-not-allowed`}
              >
                <Download size={14} className="text-action" />
                <div className="text-left">
                  <p className="font-medium">Graph PNG</p>
                  <p className="text-[10px] text-text-muted">
                    {graphExporting
                      ? "Rendering full graph image..."
                      : "High-resolution image of the full graph canvas"}
                  </p>
                </div>
              </button>
            </div>
          ) : (
            <div className="space-y-3">
              <p className="text-[10px] text-text-muted">
                Import entities and edges into "{currentProject.name}".
                Duplicates are automatically merged.
              </p>
              <div
                onClick={() => fileInputRef.current?.click()}
                className="flex flex-col items-center justify-center gap-2 p-6 border-2 border-dashed border-border rounded-lg cursor-pointer hover:border-action transition-colors"
              >
                <Upload size={24} className="text-text-muted" />
                <p className="text-xs text-text-muted">
                  {importing ? "Importing..." : "Click to select a file (.json, .csv, .graphml, .mtgx)"}
                </p>
              </div>
              <input
                ref={fileInputRef}
                type="file"
                accept=".json,.csv,.graphml,.mtgx"
                className="hidden"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (file) handleImport(file);
                  e.target.value = "";
                }}
              />
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
