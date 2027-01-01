import type { components } from "@/api/generated/schema";

export type ApiErrorDetail = components["schemas"]["ErrorDetail"];

export interface UploadProgress {
  loaded: number;
  total: number | null;
}

export interface ApiDownload {
  blob: Blob;
  filename: string;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId?: string;
  readonly details?: ApiErrorDetail[];
  /** How long the server asked to wait before another attempt. */
  readonly retryAfterSeconds?: number;

  constructor(
    status: number,
    code: string,
    message: string,
    requestId?: string,
    details?: ApiErrorDetail[],
    retryAfterSeconds?: number,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
    this.details = details;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

const configuredBasePath = import.meta.env.VITE_API_BASE_PATH ?? "/api";
if (!configuredBasePath.startsWith("/") || configuredBasePath.startsWith("//")) {
  throw new Error("VITE_API_BASE_PATH must be a same-origin path such as /api.");
}
const apiBasePath = configuredBasePath.replace(/\/$/, "");

let accessToken: string | null = null;
let accessTokenGeneration = 0;
let unauthorizedHandler: (() => void) | null = null;

export function setAccessToken(token: string | null): void {
  accessToken = token;
  accessTokenGeneration += 1;
}

export function getAccessToken(): string | null {
  return accessToken;
}

export function registerUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

function parseRetryAfter(header: string | null): number | undefined {
  return header !== null && /^\d+$/.test(header) ? Number(header) : undefined;
}

function parseApiError(status: number, payload: unknown, retryAfter: string | null): ApiError {
  const retryAfterSeconds = parseRetryAfter(retryAfter);
  if (typeof payload === "object" && payload !== null && "error" in payload) {
    const body = payload.error;
    if (typeof body === "object" && body !== null) {
      const error = (body as components["schemas"]["ErrorResponse"]["error"]);
      return new ApiError(
        status,
        typeof error.code === "string" ? error.code : "http_error",
        typeof error.message === "string" ? error.message : "The request could not be completed.",
        typeof error.request_id === "string" ? error.request_id : undefined,
        Array.isArray(error.details) ? error.details : undefined,
        retryAfterSeconds,
      );
    }
  }

  return new ApiError(
    status,
    "http_error",
    "The request could not be completed.",
    undefined,
    undefined,
    retryAfterSeconds,
  );
}

function apiUrl(path: string): string {
  return `${apiBasePath}${path.startsWith("/") ? path : `/${path}`}`;
}

function notifyUnauthorized(
  status: number,
  requestToken: string | null,
  requestGeneration: number,
): void {
  if (
    status === 401 &&
    requestToken !== null &&
    accessToken === requestToken &&
    accessTokenGeneration === requestGeneration
  ) {
    setAccessToken(null);
    unauthorizedHandler?.();
  }
}

function fetchOptions(init: RequestInit = {}, requestToken: string | null = accessToken): RequestInit {
  const headers = new Headers(init.headers);
  if (!headers.has("Accept")) {
    headers.set("Accept", "application/json");
  }
  headers.delete("Authorization");
  if (requestToken) {
    headers.set("Authorization", `Bearer ${requestToken}`);
  }
  if (
    init.body !== undefined &&
    !(typeof FormData !== "undefined" && init.body instanceof FormData) &&
    !headers.has("Content-Type")
  ) {
    headers.set("Content-Type", "application/json");
  }
  return {
    ...init,
    credentials: init.credentials ?? "omit",
    headers,
  };
}

function filenameFromContentDisposition(header: string | null): string | null {
  if (!header) {
    return null;
  }
  const encoded = header.match(/filename\*\s*=\s*UTF-8''([^;]+)/i)?.[1];
  const plain = header.match(/filename\s*=\s*(?:"([^"]+)"|([^;]+))/i);
  let filename: string | undefined;
  try {
    filename = encoded ? decodeURIComponent(encoded.trim()) : plain?.[1] ?? plain?.[2]?.trim();
  } catch {
    filename = plain?.[1] ?? plain?.[2]?.trim();
  }
  if (!filename) {
    return null;
  }
  filename = filename.replace(/[\r\n\0]/g, "").split(/[\\/]/).at(-1) ?? "";
  return filename || null;
}

export async function apiRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  const requestToken = accessToken;
  const requestGeneration = accessTokenGeneration;
  const response = await fetch(apiUrl(path), fetchOptions(init, requestToken));

  if (!response.ok) {
    let payload: unknown;
    try {
      payload = await response.json();
    } catch {
      payload = undefined;
    }
    const error = parseApiError(response.status, payload, response.headers.get("Retry-After"));
    notifyUnauthorized(response.status, requestToken, requestGeneration);
    throw error;
  }

  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

export async function apiDownload(path: string, accept = "text/csv"): Promise<ApiDownload> {
  const requestToken = accessToken;
  const requestGeneration = accessTokenGeneration;
  const headers = new Headers({ Accept: accept });
  const response = await fetch(apiUrl(path), fetchOptions({ headers }, requestToken));
  if (!response.ok) {
    let payload: unknown;
    try {
      payload = await response.json();
    } catch {
      payload = undefined;
    }
    const error = parseApiError(response.status, payload, response.headers.get("Retry-After"));
    notifyUnauthorized(response.status, requestToken, requestGeneration);
    throw error;
  }

  return {
    blob: await response.blob(),
    filename: filenameFromContentDisposition(response.headers.get("Content-Disposition")) ?? "download.csv",
  };
}

export function apiUpload<T>(
  path: string,
  body: FormData,
  headersInit: HeadersInit,
  onProgress?: (progress: UploadProgress) => void,
): Promise<T> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const requestToken = accessToken;
    const requestGeneration = accessTokenGeneration;
    const headers = new Headers(headersInit);
    headers.set("Accept", "application/json");
    headers.delete("Authorization");
    headers.delete("Content-Type");
    if (requestToken) {
      headers.set("Authorization", `Bearer ${requestToken}`);
    }

    xhr.open("POST", apiUrl(path));
    xhr.withCredentials = false;
    headers.forEach((value, name) => xhr.setRequestHeader(name, value));
    xhr.upload.onprogress = (event) => {
      onProgress?.({
        loaded: event.loaded,
        total: event.lengthComputable ? event.total : null,
      });
    };
    xhr.onload = () => {
      if (xhr.status < 200 || xhr.status >= 300) {
        let payload: unknown;
        try {
          payload = JSON.parse(xhr.responseText);
        } catch {
          payload = undefined;
        }
        const error = parseApiError(xhr.status, payload, xhr.getResponseHeader("Retry-After"));
        notifyUnauthorized(xhr.status, requestToken, requestGeneration);
        reject(error);
        return;
      }

      if (xhr.status === 204) {
        resolve(undefined as T);
        return;
      }

      try {
        resolve(JSON.parse(xhr.responseText) as T);
      } catch {
        reject(new ApiError(xhr.status, "invalid_response", "The server returned an invalid response."));
      }
    };
    xhr.onerror = () => {
      reject(new ApiError(0, "network_error", "The upload could not be completed. Check your connection and retry."));
    };
    xhr.onabort = () => {
      reject(new ApiError(0, "upload_aborted", "The upload was canceled."));
    };
    xhr.send(body);
  });
}

export function apiGet<T>(path: string, init?: RequestInit): Promise<T> {
  return apiRequest<T>(path, { ...init, method: "GET" });
}

export function apiPost<T>(path: string, body?: unknown, init?: RequestInit): Promise<T> {
  return apiRequest<T>(path, {
    ...init,
    method: "POST",
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
}