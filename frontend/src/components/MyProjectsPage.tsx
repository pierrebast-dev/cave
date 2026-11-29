import { useState, useEffect, useCallback } from "react";
import { useNavigate } from "react-router";
import { Loader2, Plus, Trash2, FolderOpen, KeyRound } from "lucide-react";
import { api } from "../api/client";
import type { Project } from "../types/project";
import { useProjectStore } from "../stores/projectStore";
import { ApiKeySettings } from "./ApiKeySettings";
import { GithubMark } from "./GithubMark";

export function MyProjectsPage() {
  const navigate = useNavigate();
  const { deleteProject } = useProjectStore();
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [showCreate, setShowCreate] = useState(false);
  const [newName, setNewName] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [creating, setCreating] = useState(false);

  const [showApiKeys, setShowApiKeys] = useState(false);

  const fetchProjects = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await api.projects.list();
      setProjects(data);
    } catch (e) {
      setError(String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    api.projects
      .list()
      .then((data) => {
        if (!cancelled) setProjects(data);
      })
      .catch((e) => {
        if (!cancelled) setError(String(e));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newName.trim()) return;
    setCreating(true);
    try {
      const project = await api.projects.create({
        name: newName.trim(),
        description: newDesc.trim(),
      });
      navigate(`/projects/${project.id}`);
    } catch (err) {
      setError(String(err));
      setCreating(false);
    }
  };

  const handleDelete = async (id: string) => {
    if (!window.confirm("Are you sure you want to delete this project? This action cannot be undone.")) return;
    try {
      await deleteProject(id);
      setProjects((prev) => prev.filter((p) => p.id !== id));
    } catch (err) {
      setError(String(err));
    }
  };

  return (
    <div className="min-h-screen bg-bg">
      <header className="flex items-center h-12 px-4 bg-surface border-b border-border">
        <span className="text-sm font-semibold text-text mr-6">Cave</span>
        <div className="flex-1" />
        <a
          href="https://github.com/pierrebast-dev/cave"
          target="_blank"
          rel="noopener noreferrer"
          className="flex items-center gap-1.5 px-2 py-1 text-xs text-text-muted hover:text-text rounded"
          title="Source code (AGPL-3.0)"
        >
          <GithubMark size={14} />
          Source
        </a>
        <button
          onClick={() => setShowApiKeys(true)}
          className="flex items-center gap-1.5 px-2 py-1 text-xs text-text-muted hover:text-text rounded"
          title="API keys for transforms"
        >
          <KeyRound size={14} />
          API Keys
        </button>
      </header>

      <div className="max-w-5xl mx-auto px-4 py-8">
        <div className="flex items-center justify-between mb-8">
          <h1 className="text-xl font-semibold text-text">Projects</h1>
          <button
            onClick={() => setShowCreate(!showCreate)}
            className="flex items-center gap-1.5 px-3 py-1.5 text-sm bg-action text-bg rounded hover:bg-action-hover"
          >
            <Plus size={14} />
            New Project
          </button>
        </div>

        {showCreate && (
          <form
            onSubmit={handleCreate}
            className="mb-8 p-4 bg-surface border border-border rounded-lg"
          >
            <div className="flex flex-col gap-3">
              <input
                type="text"
                placeholder="Project name"
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                required
                autoFocus
                className="px-3 py-2 text-sm bg-bg border border-border rounded text-text focus:outline-none focus:border-action"
              />
              <textarea
                placeholder="Description (optional)"
                value={newDesc}
                onChange={(e) => setNewDesc(e.target.value)}
                rows={2}
                className="px-3 py-2 text-sm bg-bg border border-border rounded text-text focus:outline-none focus:border-action resize-none"
              />
              <div className="flex items-center gap-2">
                <button
                  type="submit"
                  disabled={creating || !newName.trim()}
                  className="flex items-center gap-1.5 px-3 py-1.5 text-sm bg-action text-bg rounded hover:bg-action-hover disabled:opacity-50"
                >
                  {creating && <Loader2 size={14} className="animate-spin" />}
                  Create
                </button>
                <button
                  type="button"
                  onClick={() => setShowCreate(false)}
                  className="px-3 py-1.5 text-sm text-text-muted hover:text-text"
                >
                  Cancel
                </button>
              </div>
            </div>
          </form>
        )}

        {loading ? (
          <div className="flex items-center justify-center py-16">
            <Loader2 size={24} className="animate-spin text-action" />
          </div>
        ) : error ? (
          <div className="flex flex-col items-center py-16 gap-3">
            <p className="text-sm text-danger">{error}</p>
            <button
              onClick={() => void fetchProjects()}
              className="px-3 py-1.5 text-xs bg-action text-bg rounded hover:bg-action-hover"
            >
              Retry
            </button>
          </div>
        ) : projects.length === 0 ? (
          <p className="text-xs text-text-muted py-8 text-center border border-dashed border-border rounded">
            No projects yet. Create one to get started.
          </p>
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
            {projects.map((p) => (
              <div
                key={p.id}
                className="group flex flex-col p-4 bg-surface border border-border rounded-lg hover:border-action/50 cursor-pointer transition-colors"
                onClick={() => navigate(`/projects/${p.id}`)}
              >
                <div className="flex items-start justify-between mb-2">
                  <div className="flex items-center gap-2 min-w-0">
                    <FolderOpen size={14} className="text-text-muted shrink-0" />
                    <span className="text-sm font-medium text-text truncate">{p.name}</span>
                  </div>
                  <button
                    onClick={(e) => {
                      e.stopPropagation();
                      void handleDelete(p.id);
                    }}
                    className="p-1 text-text-muted hover:text-danger opacity-0 group-hover:opacity-100 transition-opacity"
                    title="Delete project"
                  >
                    <Trash2 size={12} />
                  </button>
                </div>
                {p.description && (
                  <p className="text-xs text-text-muted mb-2 line-clamp-2">{p.description}</p>
                )}
                <div className="flex items-center gap-2 mt-auto">
                  <span className="text-[10px] text-text-muted ml-auto">
                    {new Date(p.updated_at).toLocaleDateString()}
                  </span>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <ApiKeySettings open={showApiKeys} onClose={() => setShowApiKeys(false)} />
    </div>
  );
}
