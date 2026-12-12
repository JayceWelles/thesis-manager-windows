/**
 * Shared REST API client (Cookie session + Double-Submit CSRF header).
 * Security invariant: long-lived tokens and credentials are NEVER persisted in localStorage/sessionStorage.
 */

let inMemoryCsrfToken: string | null = null;
let onUnauthorizedCallback: (() => void) | null = null;

export function setInMemoryCsrfToken(token: string | null): void {
  inMemoryCsrfToken = token;
}

export function setOnUnauthorized(handler: (() => void) | null): void {
  onUnauthorizedCallback = handler;
}

export function readCookie(name: string): string | null {
  const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = document.cookie.match(new RegExp(`(?:^|; )${escaped}=([^;]*)`));
  return match ? decodeURIComponent(match[1]) : null;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: Record<string, unknown>;
  readonly retryAfter: number | null;

  constructor(
    status: number,
    code: string,
    message: string,
    details: Record<string, unknown> = {},
    retryAfter: number | null = null,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
    this.retryAfter = retryAfter;
  }
}

export interface ApiFetchOptions extends RequestInit {
  /** Skip triggering global unauthorized redirect (e.g. login / change-password / initial probe). */
  skipAuthRedirect?: boolean;
  /** Optional optimistic lock version header (`If-Match: "v{n}"`). */
  ifMatchVersion?: number | null;
}

function formatValidationErrors(detail: unknown): string {
  if (!Array.isArray(detail) || detail.length === 0) {
    return "请求参数校验失败";
  }
  const messages = detail
    .slice(0, 3)
    .map((item) => {
      if (typeof item === "object" && item !== null) {
        const rec = item as Record<string, unknown>;
        const loc = Array.isArray(rec.loc)
          ? rec.loc.filter((seg) => seg !== "body").join(".")
          : "";
        const msg = typeof rec.msg === "string" ? rec.msg : "参数格式错误";
        return loc ? `${loc}: ${msg}` : msg;
      }
      return String(item);
    });
  return messages.join("；");
}

export async function apiFetch<T>(
  path: string,
  options: ApiFetchOptions = {},
): Promise<T> {
  const { skipAuthRedirect, ifMatchVersion, ...fetchInit } = options;
  const method = (fetchInit.method || "GET").toUpperCase();
  const headers = new Headers(fetchInit.headers);

  if (!headers.has("Accept")) {
    headers.set("Accept", "application/json");
  }

  const isFormData = typeof FormData !== "undefined" && fetchInit.body instanceof FormData;
  if (fetchInit.body !== undefined && !isFormData && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  if (ifMatchVersion != null && !headers.has("If-Match")) {
    headers.set("If-Match", `"v${ifMatchVersion}"`);
  }

  if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
    const csrf = readCookie("thesis_csrf") || inMemoryCsrfToken;
    if (csrf && !headers.has("X-CSRF-Token")) {
      headers.set("X-CSRF-Token", csrf);
    }
  }

  const resp = await fetch(`/api/v1${path}`, {
    ...fetchInit,
    credentials: "same-origin",
    headers,
  });

  if (!resp.ok) {
    const errBody = await resp.json().catch(() => ({}));
    const retryAfterHeader = resp.headers.get("Retry-After");
    const retryAfter = retryAfterHeader ? Number.parseInt(retryAfterHeader, 10) : null;

    let code = `HTTP_${resp.status}`;
    let message = `请求失败 (HTTP ${resp.status})`;
    let details: Record<string, unknown> = {};

    if (errBody && typeof errBody === "object") {
      if (errBody.error && typeof errBody.error === "object") {
        code = typeof errBody.error.code === "string" ? errBody.error.code : code;
        message = typeof errBody.error.message === "string" ? errBody.error.message : message;
        if (errBody.error.details && typeof errBody.error.details === "object") {
          details = errBody.error.details as Record<string, unknown>;
        }
      } else if (errBody.detail !== undefined) {
        code = "VALIDATION_ERROR";
        message =
          typeof errBody.detail === "string"
            ? errBody.detail
            : formatValidationErrors(errBody.detail);
        details = { detail: errBody.detail };
      }
    }

    if (resp.status === 401 && !skipAuthRedirect && onUnauthorizedCallback) {
      inMemoryCsrfToken = null;
      onUnauthorizedCallback();
    }

    throw new ApiError(
      resp.status,
      code,
      message,
      details,
      Number.isFinite(retryAfter) ? retryAfter : null,
    );
  }

  if (resp.status === 204) {
    return undefined as T;
  }

  return (await resp.json()) as T;
}

export function buildQuery(params: Record<string, string | number | boolean | null | undefined>): string {
  const qs = new URLSearchParams();
  for (const [key, val] of Object.entries(params)) {
    if (val !== undefined && val !== null && val !== "") {
      qs.set(key, String(val));
    }
  }
  const str = qs.toString();
  return str ? `?${str}` : "";
}
