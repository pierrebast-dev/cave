import { useEffect } from "react";
import { Routes, Route, Navigate, useParams } from "react-router";
import { Loader2 } from "lucide-react";
import { Toaster } from "@/components/ui/sonner";
import { Layout } from "./components/Layout";
import { MyProjectsPage } from "./components/MyProjectsPage";
import { useProjectStore } from "./stores/projectStore";
import { useGraphStore } from "./stores/graphStore";
import { useClusterStore } from "./stores/clusterStore";
import { useResolutionStore } from "./stores/resolutionStore";

function WorkspaceView() {
  const { projectId } = useParams<{ projectId: string }>();
  const { currentProject, loadProjectById, loading, error } = useProjectStore();
  const { loadGraph, loading: graphLoading } = useGraphStore();

  useEffect(() => {
    if (projectId && currentProject?.id !== projectId) {
      loadProjectById(projectId);
    }
  }, [projectId, currentProject?.id, loadProjectById]);

  useEffect(() => {
    if (currentProject) {
      loadGraph(currentProject.id);
    }
  }, [currentProject, loadGraph]);

  // Clusters are loaded with the investigation (sidebar list + canvas halos).
  const currentProjectId = currentProject?.id ?? null;
  useEffect(() => {
    if (currentProjectId) void useClusterStore.getState().load(currentProjectId);
    else useClusterStore.getState().reset();
    // Step 6: matches drive the thick "strong link" edges on the graph.
    if (currentProjectId) void useResolutionStore.getState().load(currentProjectId);
    else useResolutionStore.getState().reset();
  }, [currentProjectId]);

  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center h-screen w-screen bg-bg gap-3">
        <Loader2 size={24} className="animate-spin text-action" />
        <p className="text-sm text-text-muted">Loading project...</p>
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex flex-col items-center justify-center h-screen w-screen bg-bg gap-3">
        <p className="text-sm text-danger">Failed to load project</p>
        <p className="text-xs text-text-muted max-w-md text-center">{error}</p>
      </div>
    );
  }

  return (
    <>
      <Layout />
      {graphLoading && (
        <div className="fixed bottom-4 left-4 z-50 flex items-center gap-2 bg-surface border border-border rounded px-3 py-2 shadow-lg animate-fade-in">
          <Loader2 size={14} className="animate-spin text-action" />
          <span className="text-xs text-text-muted">Loading graph...</span>
        </div>
      )}
    </>
  );
}

function App() {
  return (
    <>
      <Routes>
        <Route path="/" element={<MyProjectsPage />} />
        <Route path="/projects/:projectId" element={<WorkspaceView />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
      <Toaster position="bottom-right" />
    </>
  );
}

export default App;
