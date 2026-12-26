import type { ViolationItem } from "./types";

const API_PREFIX = ""; // Proxied via next.config.ts rewrites -> preserves SameSite HttpOnly cookies!

export class ApiError extends Error {
  status: number;
  violations: ViolationItem[];
  takenSeats: string[];
  takenSeatIds: number[];

  constructor(
    status: number,
    message: string,
    extra?: { violations?: ViolationItem[]; taken_seats?: string[]; taken_seat_ids?: number[] }
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.violations = extra?.violations ?? [];
    this.takenSeats = extra?.taken_seats ?? [];
    this.takenSeatIds = extra?.taken_seat_ids ?? [];
  }
}

function getCookie(name: string): string | null {
  if (typeof document === "undefined") return null;
  const match = document.cookie.match(new RegExp(`(?:^|; )${name}=([^;]*)`));
  return match && match[1] ? decodeURIComponent(match[1]) : null;
}

let csrfPrimed = false;

async function ensureCsrfToken(): Promise<string | null> {
  let token = getCookie("csrftoken");
  if (!token && !csrfPrimed) {
    csrfPrimed = true;
    try {
      const res = await fetch(`${API_PREFIX}/api/auth/csrf/`, { credentials: "include" });
      if (res.ok) {
        const data = (await res.json()) as { csrf_token?: string };
        token = data.csrf_token ?? getCookie("csrftoken");
      }
    } catch {
      csrfPrimed = false;
    }
  }
  return token ?? getCookie("csrftoken");
}

export async function apiFetch<T>(
  path: string,
  init: Omit<RequestInit, "headers"> & { headers?: Record<string, string> } = {}
): Promise<T> {
  const method = (init.method || "GET").toUpperCase();
  const headers: Record<string, string> = {
    Accept: "application/json",
    ...(init.headers || {}),
  };
  if (init.body && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
    const csrf = await ensureCsrfToken();
    if (csrf) {
      headers["X-CSRFToken"] = csrf;
    }
  }

  const res = await fetch(`${API_PREFIX}${path}`, {
    ...init,
    method,
    headers,
    credentials: "include",
    cache: "no-store",
  });

  const text = await res.text();
  let json: Record<string, unknown> = {};
  if (text) {
    try {
      json = JSON.parse(text) as Record<string, unknown>;
    } catch {
      json = { error: text };
    }
  }

  if (!res.ok) {
    throw new ApiError(res.status, String(json.error || json.detail || `Request failed (${res.status})`), {
      violations: Array.isArray(json.violations) ? (json.violations as ViolationItem[]) : [],
      taken_seats: Array.isArray(json.taken_seats) ? (json.taken_seats as string[]) : [],
      taken_seat_ids: Array.isArray(json.taken_seat_ids) ? (json.taken_seat_ids as number[]) : [],
    });
  }

  return json as T;
}

export function getWsBaseUrl(): string {
  if (process.env.NEXT_PUBLIC_WS_URL) {
    return process.env.NEXT_PUBLIC_WS_URL.replace(/\/$/, "");
  }
  if (typeof window !== "undefined") {
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    return `${proto}//${window.location.hostname}:8000`;
  }
  return "ws://localhost:8000";
}
