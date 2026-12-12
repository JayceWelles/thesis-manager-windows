/**
 * Complete typed API layer covering all 48 backend /api/v1 endpoints.
 */

import { apiFetch, buildQuery, setInMemoryCsrfToken } from "./client";
import type {
  ActorInfoResponse,
  AnnotationCreate,
  AnnotationResponse,
  AnnotationUpdate,
  ApiTokenCreatedResponse,
  ApiTokenResponse,
  AsyncTaskListResponse,
  AsyncTaskResponse,
  AuditLogListResponse,
  BibFormat,
  BibliographyImportRequest,
  BibliographyImportResult,
  ChangePasswordRequest,
  CollectionCreate,
  CollectionResponse,
  CollectionUpdate,
  CreateApiTokenRequest,
  DuplicateCheckRequest,
  DuplicateCheckResponse,
  HealthResponse,
  ItemType,
  LiteratureCreate,
  LiteratureListResponse,
  LiteratureResponse,
  LiteratureUpdate,
  LoginRequest,
  NoteCreate,
  NoteResponse,
  NoteUpdate,
  SearchResponse,
  SetupRequest,
  SetupStatusResponse,
  SystemSettingsResponse,
  SystemSettingsUpdate,
  TagCreate,
  TagResponse,
  TagUpdate,
  WebSnapshotDetailResponse,
  WebSnapshotRequest,
} from "../types/api";

// ==================== Auth (10 routes) ====================

export const authApi = {
  setupStatus: () =>
    apiFetch<SetupStatusResponse>("/auth/setup-status", { skipAuthRedirect: true }),

  setup: async (payload: SetupRequest) => {
    const actor = await apiFetch<ActorInfoResponse>("/auth/setup", {
      method: "POST",
      body: JSON.stringify(payload),
      skipAuthRedirect: true,
    });
    setInMemoryCsrfToken(actor.csrf_token);
    return actor;
  },

  login: async (payload: LoginRequest) => {
    const actor = await apiFetch<ActorInfoResponse>("/auth/login", {
      method: "POST",
      body: JSON.stringify(payload),
      skipAuthRedirect: true,
    });
    setInMemoryCsrfToken(actor.csrf_token);
    return actor;
  },

  logout: async () => {
    const res = await apiFetch<{ status: string }>("/auth/logout", { method: "POST" });
    setInMemoryCsrfToken(null);
    return res;
  },

  logoutAll: async () => {
    const res = await apiFetch<{ status: string; revoked_count: number }>("/auth/logout-all", {
      method: "POST",
    });
    setInMemoryCsrfToken(null);
    return res;
  },

  me: async () => {
    const actor = await apiFetch<ActorInfoResponse>("/auth/me", { skipAuthRedirect: true });
    setInMemoryCsrfToken(actor.csrf_token);
    return actor;
  },

  changePassword: (payload: ChangePasswordRequest) =>
    apiFetch<{ status: string }>("/auth/change-password", {
      method: "POST",
      body: JSON.stringify(payload),
      skipAuthRedirect: true,
    }),

  listTokens: () => apiFetch<ApiTokenResponse[]>("/auth/tokens"),

  createToken: (payload: CreateApiTokenRequest) =>
    apiFetch<ApiTokenCreatedResponse>("/auth/tokens", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  revokeToken: (tokenId: string) =>
    apiFetch<{ status: string; id: string }>(`/auth/tokens/${encodeURIComponent(tokenId)}`, {
      method: "DELETE",
    }),
};

// ==================== Literature (13 routes) ====================

export interface LiteratureFilterParams {
  item_type?: string | null;
  collection_id?: string | null;
  tag_id?: string | null;
  reading_status?: string | null;
  year?: number | null;
  limit?: number;
  offset?: number;
}

export interface UploadFileParams {
  file: File;
  title?: string;
  item_type?: ItemType | "";
  collection_ids?: string[];
  tag_ids?: string[];
  on_duplicate?: "detect" | "keep_both" | "merge" | "replace";
  target_literature_id?: string;
  target_version?: number;
}

export const literatureApi = {
  list: (params: LiteratureFilterParams = {}) =>
    apiFetch<LiteratureListResponse>(
      `/literature${buildQuery({
        item_type: params.item_type,
        collection_id: params.collection_id,
        tag_id: params.tag_id,
        reading_status: params.reading_status,
        year: params.year,
        limit: params.limit ?? 30,
        offset: params.offset ?? 0,
      })}`,
    ),

  get: (id: string) =>
    apiFetch<LiteratureResponse>(`/literature/${encodeURIComponent(id)}`),

  create: (payload: LiteratureCreate) =>
    apiFetch<LiteratureResponse>("/literature", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  update: (id: string, payload: LiteratureUpdate) =>
    apiFetch<LiteratureResponse>(`/literature/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
      ifMatchVersion: payload.version,
    }),

  delete: (id: string, version?: number) =>
    apiFetch<{ status: string; id: string }>(`/literature/${encodeURIComponent(id)}`, {
      method: "DELETE",
      ifMatchVersion: version ?? null,
    }),

  checkDuplicate: (payload: DuplicateCheckRequest) =>
    apiFetch<DuplicateCheckResponse>("/literature/check-duplicate", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  upload: (params: UploadFileParams) => {
    const fd = new FormData();
    fd.append("file", params.file);
    if (params.title && params.title.trim()) fd.append("title", params.title.trim());
    if (params.item_type) fd.append("item_type", params.item_type);
    if (params.collection_ids && params.collection_ids.length > 0) {
      fd.append("collection_ids", params.collection_ids.join(","));
    }
    if (params.tag_ids && params.tag_ids.length > 0) {
      fd.append("tag_ids", params.tag_ids.join(","));
    }
    fd.append("on_duplicate", params.on_duplicate ?? "detect");
    if (params.target_literature_id) {
      fd.append("target_literature_id", params.target_literature_id);
    }
    if (params.target_version != null) {
      fd.append("target_version", String(params.target_version));
    }
    return apiFetch<LiteratureResponse>("/literature/upload", {
      method: "POST",
      body: fd,
      ifMatchVersion: params.target_version ?? null,
    });
  },

  uploadBatch: (files: File[], onDuplicate: "skip" | "keep_both" = "skip") => {
    const fd = new FormData();
    for (const f of files) {
      fd.append("files", f);
    }
    fd.append("on_duplicate", onDuplicate);
    return apiFetch<AsyncTaskResponse>("/literature/upload/batch", {
      method: "POST",
      body: fd,
    });
  },

  importBibliographyText: (payload: BibliographyImportRequest) =>
    apiFetch<BibliographyImportResult | AsyncTaskResponse>("/literature/import/bibliography", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  importBibliographyFile: (params: {
    file: File;
    format: BibFormat;
    on_duplicate: "skip" | "keep_both" | "merge";
    collection_ids?: string[];
    tag_ids?: string[];
  }) => {
    const fd = new FormData();
    fd.append("file", params.file);
    fd.append("format", params.format);
    fd.append("on_duplicate", params.on_duplicate);
    if (params.collection_ids && params.collection_ids.length > 0) {
      fd.append("collection_ids", params.collection_ids.join(","));
    }
    if (params.tag_ids && params.tag_ids.length > 0) {
      fd.append("tag_ids", params.tag_ids.join(","));
    }
    return apiFetch<BibliographyImportResult>("/literature/import/bibliography/file", {
      method: "POST",
      body: fd,
    });
  },

  createWebSnapshot: (payload: WebSnapshotRequest) =>
    apiFetch<LiteratureResponse | AsyncTaskResponse>("/literature/web-snapshot", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getSnapshot: (literatureId: string) =>
    apiFetch<WebSnapshotDetailResponse>(
      `/literature/${encodeURIComponent(literatureId)}/snapshot?format=json`,
    ),

  fileUrl: (literatureId: string, fileId: string) =>
    `/api/v1/literature/${encodeURIComponent(literatureId)}/files/${encodeURIComponent(fileId)}`,

  snapshotHtmlUrl: (literatureId: string) =>
    `/api/v1/literature/${encodeURIComponent(literatureId)}/snapshot?format=html`,
};

// ==================== Collections (4 routes) ====================

export const collectionsApi = {
  list: () => apiFetch<CollectionResponse[]>("/collections"),

  create: (payload: CollectionCreate) =>
    apiFetch<CollectionResponse>("/collections", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  update: (id: string, payload: CollectionUpdate) =>
    apiFetch<CollectionResponse>(`/collections/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
      ifMatchVersion: payload.version,
    }),

  delete: (id: string, version?: number) =>
    apiFetch<{ status: string; id: string }>(`/collections/${encodeURIComponent(id)}`, {
      method: "DELETE",
      ifMatchVersion: version ?? null,
    }),
};

// ==================== Tags (4 routes) ====================

export const tagsApi = {
  list: () => apiFetch<TagResponse[]>("/tags"),

  create: (payload: TagCreate) =>
    apiFetch<TagResponse>("/tags", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  update: (id: string, payload: TagUpdate) =>
    apiFetch<TagResponse>(`/tags/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
      ifMatchVersion: payload.version,
    }),

  delete: (id: string, version?: number) =>
    apiFetch<{ status: string; id: string }>(`/tags/${encodeURIComponent(id)}`, {
      method: "DELETE",
      ifMatchVersion: version ?? null,
    }),
};

// ==================== Notes (4 routes) ====================

export const notesApi = {
  list: (literatureId: string) =>
    apiFetch<NoteResponse[]>(`/literature/${encodeURIComponent(literatureId)}/notes`),

  create: (literatureId: string, payload: NoteCreate) =>
    apiFetch<NoteResponse>(`/literature/${encodeURIComponent(literatureId)}/notes`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  update: (noteId: string, payload: NoteUpdate) =>
    apiFetch<NoteResponse>(`/notes/${encodeURIComponent(noteId)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
      ifMatchVersion: payload.version,
    }),

  delete: (noteId: string, version?: number) =>
    apiFetch<{ status: string; id: string }>(`/notes/${encodeURIComponent(noteId)}`, {
      method: "DELETE",
      ifMatchVersion: version ?? null,
    }),
};

// ==================== PDF Annotations (4 routes) ====================

export const annotationsApi = {
  list: (literatureId: string) =>
    apiFetch<AnnotationResponse[]>(`/literature/${encodeURIComponent(literatureId)}/annotations`),

  create: (literatureId: string, payload: AnnotationCreate) =>
    apiFetch<AnnotationResponse>(
      `/literature/${encodeURIComponent(literatureId)}/annotations`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    ),

  update: (annotationId: string, payload: AnnotationUpdate) =>
    apiFetch<AnnotationResponse>(`/annotations/${encodeURIComponent(annotationId)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
      ifMatchVersion: payload.version,
    }),

  delete: (annotationId: string, version?: number) =>
    apiFetch<{ status: string; id: string }>(`/annotations/${encodeURIComponent(annotationId)}`, {
      method: "DELETE",
      ifMatchVersion: version ?? null,
    }),
};

// ==================== Search (2 routes) ====================

export const searchApi = {
  search: (params: LiteratureFilterParams & { q: string }) =>
    apiFetch<SearchResponse>(
      `/search${buildQuery({
        q: params.q,
        item_type: params.item_type,
        collection_id: params.collection_id,
        tag_id: params.tag_id,
        reading_status: params.reading_status,
        year: params.year,
        limit: params.limit ?? 30,
        offset: params.offset ?? 0,
      })}`,
    ),

  reindexAll: () =>
    apiFetch<AsyncTaskResponse>("/search/reindex-all", { method: "POST" }),
};

// ==================== Tasks (3 routes) ====================

export const tasksApi = {
  list: (params: { status?: string | null; limit?: number; offset?: number } = {}) =>
    apiFetch<AsyncTaskListResponse>(
      `/tasks${buildQuery({
        status: params.status,
        limit: params.limit ?? 50,
        offset: params.offset ?? 0,
      })}`,
    ),

  get: (taskId: string) =>
    apiFetch<AsyncTaskResponse>(`/tasks/${encodeURIComponent(taskId)}`),

  cancel: (taskId: string) =>
    apiFetch<AsyncTaskResponse>(`/tasks/${encodeURIComponent(taskId)}/cancel`, {
      method: "POST",
    }),
};

// ==================== System & Audit Logs (4 routes) ====================

export const systemApi = {
  health: () => apiFetch<HealthResponse>("/system/health"),

  getSettings: () => apiFetch<SystemSettingsResponse>("/system/settings"),

  updateSettings: (payload: SystemSettingsUpdate) =>
    apiFetch<SystemSettingsResponse>("/system/settings", {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  listAuditLogs: (
    params: {
      actor?: string | null;
      action?: string | null;
      status?: string | null;
      limit?: number;
      offset?: number;
    } = {},
  ) =>
    apiFetch<AuditLogListResponse>(
      `/audit-logs${buildQuery({
        actor: params.actor,
        action: params.action,
        status: params.status,
        limit: params.limit ?? 50,
        offset: params.offset ?? 0,
      })}`,
    ),
};
