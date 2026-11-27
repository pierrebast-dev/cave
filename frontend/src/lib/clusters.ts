import type { Cluster } from "../types/cluster";

/**
 * Cluster colours: small, desaturated palette so halos stay quiet on the dark canvas
 * (colour = meaning; a cluster colour only says "these belong together").
 */
export const CLUSTER_COLORS = [
  "#8E8E93", // grey (backend default)
  "#7FA7D9", // blue
  "#82C3A1", // green
  "#D9B26F", // amber
  "#D98E8E", // red
  "#B39DDB", // violet
  "#7FC4C9", // teal
  "#D9A0C2", // pink
] as const;

export const DEFAULT_CLUSTER_COLOR = CLUSTER_COLORS[0];

/** Normalised colour (`#RRGGBB` upper-case, like the backend stores it). */
export function normalizeClusterColor(color: string): string {
  return /^#[0-9a-f]{6}$/i.test(color) ? color.toUpperCase() : DEFAULT_CLUSTER_COLOR;
}

/** Names are unique per investigation, case-insensitively (backend answers 409 otherwise). */
export function isClusterNameTaken(clusters: Cluster[], name: string, exceptId?: string): boolean {
  const wanted = name.trim().toLowerCase();
  return clusters.some((c) => c.id !== exceptId && c.name.trim().toLowerCase() === wanted);
}

/** First free "Cluster N" name. */
export function nextClusterName(clusters: Cluster[]): string {
  for (let n = clusters.length + 1; ; n++) {
    const name = `Cluster ${n}`;
    if (!isClusterNameTaken(clusters, name)) return name;
  }
}

/** First palette colour (after grey) not used yet; cycles once all are taken. */
export function nextClusterColor(clusters: Cluster[]): string {
  const used = new Set(clusters.map((c) => c.color.toUpperCase()));
  const palette = CLUSTER_COLORS.slice(1);
  return palette.find((color) => !used.has(color)) ?? palette[clusters.length % palette.length];
}

/** entity id → cluster (an entity belongs to at most one cluster). */
export function clusterIndex(clusters: Cluster[]): Map<string, Cluster> {
  const index = new Map<string, Cluster>();
  for (const cluster of clusters) {
    for (const id of cluster.entity_ids) index.set(id, cluster);
  }
  return index;
}

/**
 * Local mirror of `POST /clusters/{cid}/members`: append the ids (insertion order, no
 * duplicates) and remove them from every other cluster.
 */
export function applyAddMembers(clusters: Cluster[], clusterId: string, entityIds: string[]): Cluster[] {
  const moving = new Set(entityIds);
  return clusters.map((cluster) => {
    if (cluster.id === clusterId) {
      const merged = [...cluster.entity_ids];
      const present = new Set(merged);
      for (const id of entityIds) {
        if (!present.has(id)) {
          present.add(id);
          merged.push(id);
        }
      }
      return merged.length === cluster.entity_ids.length ? cluster : { ...cluster, entity_ids: merged };
    }
    if (!cluster.entity_ids.some((id) => moving.has(id))) return cluster;
    return { ...cluster, entity_ids: cluster.entity_ids.filter((id) => !moving.has(id)) };
  });
}

/** Local mirror of `DELETE /clusters/{cid}/members` (unknown ids ignored). */
export function applyRemoveMembers(clusters: Cluster[], clusterId: string, entityIds: string[]): Cluster[] {
  const removing = new Set(entityIds);
  return clusters.map((cluster) => {
    if (cluster.id !== clusterId || !cluster.entity_ids.some((id) => removing.has(id))) return cluster;
    return { ...cluster, entity_ids: cluster.entity_ids.filter((id) => !removing.has(id)) };
  });
}

/** Members that still exist in the loaded graph (deleted entities are dropped server-side too). */
export function liveMembers(cluster: Cluster, exists: (id: string) => boolean): string[] {
  return cluster.entity_ids.filter(exists);
}
