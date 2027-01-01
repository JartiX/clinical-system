// Низкоуровневые запросы к API: разбор ошибок FastAPI в читаемый текст

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function parse<T>(response: Response): Promise<T> {
  if (response.status === 204) return undefined as T;
  if (response.ok) return response.json();
  let message = `${response.status} ${response.statusText}`;
  try {
    const body = await response.json();
    if (typeof body.detail === "string") message = body.detail;
    else if (Array.isArray(body.detail)) message = body.detail.map((d: { msg: string }) => d.msg).join("; ");
  } catch {
    // тело не JSON — оставляем статус
  }
  throw new ApiError(response.status, message);
}

// После входа вкладка работает с одним пользователем до полной перезагрузки.
let session: { id: string; expired: () => void } | undefined;

export function bindSession(id: string, expired: () => void) {
  session = { id, expired };
}

async function fetchResponse(url: string, method: string, data?: unknown): Promise<Response> {
  const headers = new Headers({ "X-Requested-With": "XMLHttpRequest" });
  if (session) headers.set("X-User-Id", session.id);
  if (data !== undefined && !(data instanceof FormData)) headers.set("Content-Type", "application/json");
  const body = data instanceof FormData ? data : JSON.stringify(data);
  const response = await fetch(url, { method, headers, body, cache: "no-store" }).catch(() => {
    throw new Error("Сервер недоступен. Проверьте соединение и повторите попытку.");
  });
  if (response.status === 401) session?.expired();
  return response;
}

async function request<T>(url: string, method: string, data?: unknown): Promise<T> {
  return parse<T>(await fetchResponse(url, method, data));
}

async function getBlob(url: string): Promise<Blob> {
  const response = await fetchResponse(url, "GET");
  return response.ok ? response.blob() : parse<never>(response);
}

export const http = {
  get: <T>(url: string) => request<T>(url, "GET"),
  post: <T>(url: string, body?: unknown) => request<T>(url, "POST", body),
  put: <T>(url: string, body: unknown) => request<T>(url, "PUT", body),
  patch: <T>(url: string, body: unknown) => request<T>(url, "PATCH", body),
  postForm: <T>(url: string, form: FormData) => request<T>(url, "POST", form),
  getBlob,
};

export const enc = encodeURIComponent;
