/**
 * TypeScript domain & API contracts matching the 48 backend /api/v1 endpoints.
 */

export type ItemType =
  | "journal_article"
  | "thesis"
  | "book"
  | "conference"
  | "report"
  | "webpage"
  | "policy_doc"
  | "interview"
  | "case_archive"
  | "other";

export type ReadingStatus = "unread" | "skimming" | "deep_read" | "cited";

export type NoteType = "general" | "summary" | "review_matrix" | "excerpt";

export type BibFormat = "auto" | "ris" | "bibtex" | "endnote" | "noteexpress" | "csl_json";

export type ApiScope = "read" | "write" | "admin";

export interface SetupStatusResponse {
  initialized: boolean;
  setup_allowed: boolean;
}

export interface SetupRequest {
  username: string;
  display_name: string;
  password: string;
}

export interface LoginRequest {
  username: string;
  password: string;
}

export interface ChangePasswordRequest {
  current_password: string;
  new_password: string;
}

export interface ActorInfoResponse {
  user_id: string;
  username: string;
  display_name: string;
  actor: string;
  actor_type: string;
  auth_method: string;
  scopes: string[];
  csrf_token: string | null;
}

export interface CreateApiTokenRequest {
  name: string;
  actor_label: string;
  scopes: ApiScope[];
  expires_in_days: number | null;
}

export interface ApiTokenResponse {
  id: string;
  name: string;
  actor_label: string;
  token_prefix: string;
  scopes: string[];
  expires_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
  created_at: string;
}

export interface ApiTokenCreatedResponse extends ApiTokenResponse {
  raw_token: string;
}

export interface FileAssetResponse {
  id: string;
  original_filename: string;
  mime_type: string;
  detected_kind: string;
  size_bytes: number;
  sha256: string;
  width: number | null;
  height: number | null;
  dpi: number | null;
  exif_stripped: boolean;
  page_count: number | null;
  role: string;
  created_at: string;
}

export interface CollectionCreate {
  name: string;
  parent_id?: string | null;
  description?: string;
  sort_order?: number;
}

export interface CollectionUpdate {
  version: number;
  name?: string;
  parent_id?: string | null;
  description?: string;
  sort_order?: number;
}

export interface CollectionResponse {
  id: string;
  name: string;
  parent_id: string | null;
  description: string;
  sort_order: number;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface TagCreate {
  name: string;
  color: string;
}

export interface TagUpdate {
  version: number;
  name?: string;
  color?: string;
}

export interface TagResponse {
  id: string;
  name: string;
  color: string;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface LiteratureCreate {
  item_type: ItemType;
  title: string;
  authors?: string[];
  year?: number | null;
  journal_or_venue?: string;
  volume?: string;
  issue?: string;
  pages?: string;
  publisher?: string;
  doi?: string;
  isbn?: string;
  url?: string;
  accessed_date?: string;
  abstract?: string;
  keywords?: string[];
  language?: string;
  full_text?: string;
  custom_metadata?: Record<string, unknown>;
  reading_status?: ReadingStatus;
  importance?: number;
  collection_ids?: string[];
  tag_ids?: string[];
  on_duplicate?: "detect" | "keep_both";
}

export interface LiteratureUpdate {
  version: number;
  item_type?: ItemType;
  title?: string;
  authors?: string[];
  year?: number | null;
  journal_or_venue?: string;
  volume?: string;
  issue?: string;
  pages?: string;
  publisher?: string;
  doi?: string;
  isbn?: string;
  url?: string;
  accessed_date?: string;
  abstract?: string;
  keywords?: string[];
  language?: string;
  custom_metadata?: Record<string, unknown>;
  reading_status?: ReadingStatus;
  importance?: number;
  collection_ids?: string[];
  tag_ids?: string[];
}

export interface LiteratureResponse {
  id: string;
  item_type: ItemType;
  title: string;
  authors: string[];
  year: number | null;
  journal_or_venue: string;
  volume: string;
  issue: string;
  pages: string;
  publisher: string;
  doi: string;
  isbn: string;
  url: string;
  accessed_date: string;
  abstract: string;
  keywords: string[];
  language: string;
  custom_metadata: Record<string, unknown>;
  csl_json: Record<string, unknown>;
  reading_status: ReadingStatus;
  importance: number;
  primary_file_id: string | null;
  snapshot_html_file_id: string | null;
  snapshot_fetched_at: string | null;
  has_full_text: boolean;
  files: FileAssetResponse[];
  collection_ids: string[];
  tag_ids: string[];
  version: number;
  created_by: string;
  updated_by: string;
  created_at: string;
  updated_at: string;
}

export interface LiteratureListResponse {
  total: number;
  items: LiteratureResponse[];
}

export interface DuplicateCheckRequest {
  sha256?: string | null;
  doi?: string;
  title?: string;
  authors?: string[];
  year?: number | null;
}

export interface DuplicateItemResponse {
  literature_id: string;
  title: string;
  authors?: string[];
  year?: number | null;
  doi?: string;
  url?: string;
  accessed_date?: string;
  match_level: string;
  similarity: number;
}

export interface DuplicateCheckResponse {
  has_duplicates: boolean;
  candidates: DuplicateItemResponse[];
}

export interface BibliographyImportRequest {
  content: string;
  format: BibFormat;
  on_duplicate: "skip" | "keep_both" | "merge";
  collection_ids?: string[];
  tag_ids?: string[];
  async_mode?: boolean;
}

export interface BibliographyImportResult {
  detected_format: string;
  total_parsed: number;
  imported_count: number;
  merged_count: number;
  skipped_duplicates: number;
  imported_ids: string[];
  duplicate_matches: Array<{
    incoming_title: string;
    existing: DuplicateItemResponse[];
  }>;
}

export interface WebSnapshotRequest {
  url: string;
  title?: string | null;
  collection_ids?: string[];
  tag_ids?: string[];
  localize_images?: boolean;
  on_duplicate?: "keep_both" | "detect";
  async_mode?: boolean;
}

export interface WebSnapshotDetailResponse {
  literature_id: string;
  title: string;
  url: string;
  accessed_date: string;
  fetched_at: string | null;
  markdown: string;
  html_snapshot_url: string | null;
}

export interface NoteCreate {
  title: string;
  content: string;
  note_type: NoteType;
}

export interface NoteUpdate {
  version: number;
  title?: string;
  content?: string;
  note_type?: NoteType;
}

export interface NoteResponse {
  id: string;
  literature_id: string;
  title: string;
  content: string;
  note_type: NoteType;
  version: number;
  created_by: string;
  updated_by: string;
  created_at: string;
  updated_at: string;
}

export interface AnnotationRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface AnnotationCreate {
  file_asset_id?: string | null;
  page_number: number;
  rects: AnnotationRect[];
  quoted_text: string;
  comment: string;
  color: string;
}

export interface AnnotationUpdate {
  version: number;
  rects?: AnnotationRect[];
  quoted_text?: string;
  comment?: string;
  color?: string;
}

export interface AnnotationResponse {
  id: string;
  literature_id: string;
  file_asset_id: string | null;
  page_number: number;
  rects: AnnotationRect[];
  quoted_text: string;
  comment: string;
  color: string;
  version: number;
  created_by: string;
  updated_by: string;
  created_at: string;
  updated_at: string;
}

export interface SearchHitResponse {
  literature_id: string;
  item_type: ItemType;
  title: string;
  title_highlight: string;
  authors: string[];
  year: number | null;
  journal_or_venue: string;
  reading_status: ReadingStatus;
  score: number;
  matched_by: string;
  snippet: string;
  version: number;
}

export interface SearchResponse {
  query: string;
  total: number;
  items: SearchHitResponse[];
}

export interface AsyncTaskResponse {
  id: string;
  task_type: string;
  status: "pending" | "running" | "completed" | "failed" | "cancelled" | string;
  progress: number;
  message: string;
  result: Record<string, unknown> | null;
  error_message: string | null;
  created_by: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface AsyncTaskListResponse {
  total: number;
  items: AsyncTaskResponse[];
}

export interface HealthResponse {
  status: string;
  app_name: string;
  version: string;
  bind_host: string;
  bind_port: number;
  database: {
    ok: boolean;
    journal_mode?: string;
    integrity?: string;
    [key: string]: unknown;
  };
  storage: {
    data_dir_exists: boolean;
    disk_free_bytes: number;
    disk_total_bytes: number;
  };
  strict_offline_mode: boolean;
  async_tasks_pending: number;
  async_tasks_running: number;
}

export interface SystemSettingsResponse {
  strict_offline_mode: boolean;
  data_dir: string;
  max_document_bytes: number;
  max_video_bytes: number;
}

export interface SystemSettingsUpdate {
  strict_offline_mode?: boolean;
}

export interface AuditLogResponse {
  id: number;
  timestamp: string;
  actor: string;
  actor_type: string;
  client_ip: string;
  action: string;
  resource_type: string;
  resource_id: string;
  status: string;
  detail: Record<string, unknown>;
}

export interface AuditLogListResponse {
  total: number;
  items: AuditLogResponse[];
}

export interface VersionConflictDetails {
  resource_type?: string;
  resource_id?: string;
  expected_version?: number;
  current_version?: number;
  current_state?: Record<string, unknown>;
}

export interface DuplicateConflictDetails {
  match_level?: string;
  candidates?: DuplicateItemResponse[];
  suggested_actions?: string[];
}
