/** Named, coloured group of entities (docs/STEP4-SPEC.md §1). */
export interface Cluster {
  id: string;
  project_id: string;
  name: string;
  /** #RRGGBB */
  color: string;
  collapsed: boolean;
  entity_ids: string[];
  notes: string;
  created_at: string;
  updated_at: string;
}

export interface ClusterCreate {
  name: string;
  color?: string;
  entity_ids?: string[];
  collapsed?: boolean;
  notes?: string;
}

export type ClusterUpdate = Partial<Omit<ClusterCreate, never>>;
