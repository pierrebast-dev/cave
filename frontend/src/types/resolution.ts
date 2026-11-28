/** Entity resolution + full-text search shapes (docs/STEP6-SPEC.md). */

export interface MatchReason {
  /** same_value | same_email | same_phone | name_city | same_name | value_in_property | email_domain | shared_property */
  code: string;
  label: string;
  detail: string;
  weight: number;
}

export interface MatchEntity {
  id: string;
  type: string;
  value: string;
}

export interface Match {
  /** "<smaller uuid>:<larger uuid>" */
  pair_key: string;
  entity_ids: [string, string];
  entities: [MatchEntity, MatchEntity];
  /** 0..1, `1 - Π(1 - weight)` over the reasons */
  score: number;
  strong: boolean;
  kind: "duplicate" | "link";
  /** An edge already links the two entities. */
  connected: boolean;
  reasons: MatchReason[];
}

export interface MatchList {
  matches: Match[];
  total: number;
  entity_count: number;
  strong_threshold: number;
  dismissed_count: number;
}

export interface MergeResponse {
  entity: { id: string; value: string };
  merged_ids: string[];
  relationships_moved: number;
  relationships_removed: string[];
  notes_moved: number;
}

export type SearchKind = "entity" | "note" | "source" | "cluster";

export interface SearchHit {
  kind: SearchKind;
  id: string;
  project_id: string;
  project_name: string | null;
  title: string;
  snippet: string;
  /** `[start, end)` ranges in `snippet` */
  highlights: [number, number][];
  entity_id: string | null;
  entity_type: string | null;
  relationship_id: string | null;
  score: number;
}

export interface SearchResponse {
  query: string;
  hits: SearchHit[];
  engine: "fts5" | "like";
}
