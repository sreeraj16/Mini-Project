export interface User {
  id: string;
  email: string;
  display_name: string;
  role: string;
}

export interface TokenPair {
  access_token: string;
  refresh_token: string;
  expires_in_seconds: number;
}

const TOKEN_KEY = "orchestra_access_token";
const REFRESH_KEY = "orchestra_refresh_token";
const API_BASE_KEY = "orchestra_api_base_url";

export function getApiBase(): string {
  const saved = (localStorage.getItem(API_BASE_KEY) || "").trim();
  const envBase = (import.meta.env?.VITE_API_BASE_URL || "").trim();
  return (saved || envBase).replace(/\/+$/, "");
}

export function setApiBase(url: string): void {
  const cleaned = (url || "").trim().replace(/\/+$/, "");
  if (!cleaned) localStorage.removeItem(API_BASE_KEY);
  else localStorage.setItem(API_BASE_KEY, cleaned);
}

export function apiUrl(path: string): string {
  if (/^https?:\/\//i.test(path)) return path;
  const base = getApiBase();
  return base ? `${base}${path.startsWith("/") ? path : `/${path}`}` : path;
}

function wsBaseUrl(): string {
  const base = getApiBase();
  if (base) {
    return base.replace(/^http:\/\//i, "ws://").replace(/^https:\/\//i, "wss://");
  }
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${window.location.host}`;
}

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function getRefreshToken(): string | null {
  return localStorage.getItem(REFRESH_KEY);
}

export function setTokens(tokens: TokenPair | null): void {
  if (!tokens) {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(REFRESH_KEY);
    return;
  }
  localStorage.setItem(TOKEN_KEY, tokens.access_token);
  localStorage.setItem(REFRESH_KEY, tokens.refresh_token);
}

let _refreshInFlight: Promise<boolean> | null = null;
let _onAuthExpired: (() => void) | null = null;

export function registerAuthExpiredHandler(fn: () => void): void {
  _onAuthExpired = fn;
}

async function tryRefreshTokens(): Promise<boolean> {
  if (_refreshInFlight) return _refreshInFlight;
  const rt = getRefreshToken();
  if (!rt) return false;
  _refreshInFlight = (async () => {
    try {
      const resp = await fetch(apiUrl("/api/v1/auth/refresh"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: rt }),
      });
      if (!resp.ok) return false;
      const tokens: TokenPair = await resp.json();
      setTokens(tokens);
      return true;
    } catch {
      return false;
    } finally {
      _refreshInFlight = null;
    }
  })();
  return _refreshInFlight;
}

export async function apiFetch<T = any>(path: string, init: RequestInit = {}, _retried = false): Promise<T> {
  const token = getToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  const resp = await fetch(apiUrl(path), { ...init, headers });

  // Automatic silent refresh on 401; if still invalid, clear session & return to login cleanly
  if (resp.status === 401 && !path.startsWith("/api/v1/auth/login") && !path.startsWith("/api/v1/auth/register") && !path.startsWith("/api/v1/auth/refresh")) {
    if (!_retried) {
      const ok = await tryRefreshTokens();
      if (ok) return apiFetch<T>(path, init, true);
    }
    setTokens(null);
    _onAuthExpired?.();
    throw new Error("Session expired — please sign in again.");
  }

  if (!resp.ok) {
    let msg = `HTTP ${resp.status}`;
    try {
      const err = await resp.json();
      msg = err?.error?.message || err?.detail || msg;
    } catch {
      /* ignore parse error */
    }
    throw new Error(msg);
  }
  return resp.json();
}

export async function downloadAuthenticatedFile(path: string, filename: string): Promise<void> {
  const token = getToken();
  let resp = await fetch(apiUrl(path), {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (resp.status === 401 && (await tryRefreshTokens())) {
    resp = await fetch(apiUrl(path), {
      headers: { Authorization: `Bearer ${getToken()}` },
    });
  }
  if (!resp.ok) {
    throw new Error(`Download failed (HTTP ${resp.status})`);
  }
  const blob = await resp.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export async function fetchAuthenticatedImageUrl(path: string): Promise<string> {
  const token = getToken();
  let resp = await fetch(apiUrl(path), {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (resp.status === 401 && (await tryRefreshTokens())) {
    resp = await fetch(apiUrl(path), {
      headers: { Authorization: `Bearer ${getToken()}` },
    });
  }
  if (!resp.ok) throw new Error(`Image fetch failed (HTTP ${resp.status})`);
  const blob = await resp.blob();
  return URL.createObjectURL(blob);
}

export function connectEventStream(onEvent: (evt: any) => void): WebSocket | null {
  const token = getToken();
  if (!token) return null;
  const ws = new WebSocket(`${wsBaseUrl()}/api/v1/ws?token=${encodeURIComponent(token)}`);
  ws.onmessage = (msg) => {
    try {
      onEvent(JSON.parse(msg.data));
    } catch {
      /* ignore */
    }
  };
  return ws;
}

export function connectDesktopStream(
  opts: { fps?: number; quality?: number; displayIndex?: number; mode?: "active_app" | "display" },
  onMessage: (msg: any) => void,
  onStatus?: (connected: boolean) => void
): WebSocket | null {
  const token = getToken();
  if (!token) return null;
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const fps = opts.fps ?? 1.5;
  const quality = opts.quality ?? 68;
  const disp = opts.displayIndex ?? 0;
  const mode = opts.mode ?? "active_app";
  const ws = new WebSocket(
    `${wsBaseUrl()}/api/v1/desktop/stream?token=${encodeURIComponent(token)}&fps=${fps}&quality=${quality}&display_index=${disp}&mode=${encodeURIComponent(mode)}`
  );
  ws.onopen = () => onStatus?.(true);
  ws.onclose = () => onStatus?.(false);
  ws.onerror = () => onStatus?.(false);
  ws.onmessage = (msg) => {
    try {
      onMessage(JSON.parse(msg.data));
    } catch {
      /* ignore */
    }
  };
  return ws;
}

declare global {
  interface Window {
    orchestraDesktop?: {
      isElectron: boolean;
      platform: string;
      selectFolder: () => Promise<string | null>;
      toggleFloating?: (expand?: boolean) => Promise<{ open: boolean }>;
      hideFloating?: () => Promise<{ open: boolean }>;
      pushOverlays?: (items: any[]) => Promise<{ pushed: number }>;
      updateShortcuts?: (s: { toggleFloating?: string; emergencyStop?: string }) => Promise<any>;
      setLoginItem?: (openAtLogin: boolean) => Promise<any>;
      onEstopHotkey?: (cb: () => void) => void;
      onRenderOverlays?: (cb: (items: any[]) => void) => void;
    };
    SpeechRecognition?: any;
    webkitSpeechRecognition?: any;
  }
}
