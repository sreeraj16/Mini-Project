import React, { useEffect, useState } from "react";
import {
  Camera,
  Clipboard,
  Columns,
  Globe,
  Lock,
  Maximize2,
  Minimize2,
  Play,
  RefreshCw,
  Settings,
  Volume2,
  VolumeX,
  X,
} from "lucide-react";
import { apiFetch, fetchAuthenticatedImageUrl } from "../api";
import { LiveControlView, OverlaySettingsView, ScreenObservationView } from "./OperatorViews";

type DesktopTab = "live" | "observe" | "overlays" | "windows";

function RadialGauge({ pct, label, color }: { pct: number; label: string; color: string }) {
  const clamped = Math.max(0, Math.min(100, pct || 0));
  const r = 24;
  const c = 2 * Math.PI * r;
  return (
    <div className="gauge-box">
      <svg width={62} height={62} viewBox="0 0 62 62">
        <circle cx={31} cy={31} r={r} fill="none" stroke="rgba(148,163,184,0.18)" strokeWidth={6} />
        <circle
          cx={31}
          cy={31}
          r={r}
          fill="none"
          stroke={color}
          strokeWidth={6}
          strokeLinecap="round"
          strokeDasharray={`${(clamped / 100) * c} ${c}`}
          transform="rotate(-90 31 31)"
        />
        <text x={31} y={35} textAnchor="middle" fill="var(--text)" fontSize={12} fontWeight={700}>
          {Math.round(clamped)}%
        </text>
      </svg>
      <span className="small muted" style={{ fontWeight: 600 }}>
        {label}
      </span>
    </div>
  );
}

export function DesktopView({
  desktopStatus,
  onNotify,
  onRefreshAll,
}: {
  desktopStatus: any;
  onNotify: (msg: string) => void;
  onRefreshAll: () => Promise<void>;
}) {
  const [tab, setTab] = useState<DesktopTab>("live");
  const [windowsData, setWindowsData] = useState<any>(null);
  const [actions, setActions] = useState<any[]>([]);
  const [shotUrl, setShotUrl] = useState<string | null>(null);
  const [appInput, setAppInput] = useState("notepad");
  const [tileLeft, setTileLeft] = useState("chrome");
  const [tileRight, setTileRight] = useState("notepad");
  const [clipText, setClipText] = useState("");
  const [urlInput, setUrlInput] = useState("https://github.com");

  const loadWindowsAndActions = async () => {
    try {
      const [w, a] = await Promise.all([
        apiFetch("/api/v1/desktop/windows"),
        apiFetch<any[]>("/api/v1/desktop/actions"),
      ]);
      setWindowsData(w);
      setActions(Array.isArray(a) ? a : []);
    } catch (e: any) {
      onNotify(e.message);
    }
  };

  useEffect(() => {
    if (tab === "windows") void loadWindowsAndActions();
  }, [tab]);

  const tel = desktopStatus?.telemetry;

  const doWindowAction = async (action: string, hwnd?: number, title_query?: string) => {
    try {
      const r = await apiFetch("/api/v1/desktop/window-action", {
        method: "POST",
        body: JSON.stringify({ action, hwnd, title_query }),
      });
      onNotify(r.verified ? `${action} done.` : r.error_message || `${action} failed.`);
      await loadWindowsAndActions();
    } catch (e: any) {
      onNotify(e.message);
    }
  };

  const handleCapture = async () => {
    try {
      const res = await apiFetch<any>("/api/v1/desktop/capture", { method: "POST" });
      if (res.url) {
        const u = await fetchAuthenticatedImageUrl(res.url);
        setShotUrl(u);
      }
      onNotify(res.verified ? "Screenshot captured." : res.error_message || "Capture failed.");
    } catch (e: any) {
      onNotify(e.message);
    }
  };

  const handleLaunch = async () => {
    if (!appInput.trim()) return;
    try {
      const r = await apiFetch<any>("/api/v1/desktop/launch", {
        method: "POST",
        body: JSON.stringify({ app: appInput.trim() }),
      });
      onNotify(r.verified ? `Opened ${r.target_app}` : r.error_message || "Launch failed");
      await loadWindowsAndActions();
    } catch (e: any) {
      onNotify(e.message);
    }
  };

  const handleTile = async () => {
    try {
      await apiFetch("/api/v1/desktop/tile", {
        method: "POST",
        body: JSON.stringify({ app_left: tileLeft.trim(), app_right: tileRight.trim() }),
      });
      onNotify(`Tiled ${tileLeft} and ${tileRight} side by side.`);
      await loadWindowsAndActions();
    } catch (e: any) {
      onNotify(e.message);
    }
  };

  return (
    <div className="jiwa-page">
      <div className="jiwa-page-inner full">
        <div className="jiwa-row-between">
          <div>
            <h1 className="jiwa-page-title">Desktop</h1>
            <p className="jiwa-page-sub" style={{ marginTop: 4 }}>
              Live screen control, visual overlays, Freefall line runner, and Win32 window management.
            </p>
          </div>
          <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={() => void onRefreshAll()}>
            <RefreshCw size={13} /> Refresh
          </button>
        </div>

        <div className="jiwa-tabs">
          <button type="button" className={`jiwa-tab ${tab === "live" ? "active" : ""}`} onClick={() => setTab("live")}>
            Live Control
          </button>
          <button type="button" className={`jiwa-tab ${tab === "observe" ? "active" : ""}`} onClick={() => setTab("observe")}>
            Screen Observation
          </button>
          <button type="button" className={`jiwa-tab ${tab === "overlays" ? "active" : ""}`} onClick={() => setTab("overlays")}>
            Visual Overlays
          </button>
          <button type="button" className={`jiwa-tab ${tab === "windows" ? "active" : ""}`} onClick={() => setTab("windows")}>
            Windows & Apps
          </button>
        </div>

        {tab === "live" && <LiveControlView toast={onNotify} />}
        {tab === "observe" && <ScreenObservationView toast={onNotify} />}
        {tab === "overlays" && <OverlaySettingsView toast={onNotify} />}

        {tab === "windows" && (
          <>
            {tel && (
              <div className="grid-4">
                <RadialGauge pct={tel.cpu_percent ?? 0} label="CPU Usage" color="#60a5fa" />
                <RadialGauge pct={tel.memory_percent ?? 0} label="Memory (RAM)" color="#34d399" />
                <RadialGauge pct={tel.disk_percent ?? 0} label="Disk Usage" color="#f59e0b" />
                <div className="kpi-card" style={{ justifyContent: "center" }}>
                  <div className="kpi-lbl">Platform</div>
                  <div style={{ fontWeight: 600, fontSize: 14 }}>{desktopStatus?.platform || "Windows"}</div>
                  <div className="kpi-lbl" style={{ marginTop: 4 }}>
                    {windowsData?.windows?.length ?? 0} visible window(s)
                  </div>
                </div>
              </div>
            )}

            <div className="grid-2">
              <section className="jiwa-card filled">
                <h3 className="jiwa-card-title">Launch app & quick actions</h3>
                <div className="jiwa-row">
                  <input
                    className="jiwa-input"
                    style={{ flex: 1 }}
                    value={appInput}
                    onChange={(e) => setAppInput(e.target.value)}
                    placeholder="notepad, calc, chrome, explorer..."
                  />
                  <button type="button" className="jiwa-btn jiwa-btn-primary jiwa-btn-sm" onClick={handleLaunch}>
                    <Play size={13} /> Launch
                  </button>
                </div>
                <div className="jiwa-row">
                  <input className="jiwa-input" style={{ flex: 1 }} value={tileLeft} onChange={(e) => setTileLeft(e.target.value)} placeholder="Left app" />
                  <input className="jiwa-input" style={{ flex: 1 }} value={tileRight} onChange={(e) => setTileRight(e.target.value)} placeholder="Right app" />
                  <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={handleTile}>
                    <Columns size={13} /> Tile
                  </button>
                </div>
                <div className="jiwa-row">
                  <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={handleCapture}>
                    <Camera size={13} /> Screenshot
                  </button>
                  <button
                    type="button"
                    className="jiwa-btn jiwa-btn-sm"
                    onClick={() =>
                      apiFetch("/api/v1/desktop/media", { method: "POST", body: JSON.stringify({ action: "volume_up" }) })
                        .then(() => onNotify("Volume up"))
                        .catch((e) => onNotify(e.message))
                    }
                  >
                    <Volume2 size={13} /> Vol +
                  </button>
                  <button
                    type="button"
                    className="jiwa-btn jiwa-btn-sm"
                    onClick={() =>
                      apiFetch("/api/v1/desktop/media", { method: "POST", body: JSON.stringify({ action: "mute" }) })
                        .then(() => onNotify("Toggled mute"))
                        .catch((e) => onNotify(e.message))
                    }
                  >
                    <VolumeX size={13} /> Mute
                  </button>
                  <button
                    type="button"
                    className="jiwa-btn jiwa-btn-sm"
                    onClick={() =>
                      apiFetch("/api/v1/desktop/open-settings", { method: "POST", body: JSON.stringify({ page: "settings" }) })
                        .then(() => onNotify("Opened Windows Settings"))
                        .catch((e) => onNotify(e.message))
                    }
                  >
                    <Settings size={13} /> Settings
                  </button>
                  <button
                    type="button"
                    className="jiwa-btn jiwa-btn-danger jiwa-btn-sm"
                    onClick={() =>
                      apiFetch("/api/v1/desktop/lock", { method: "POST" })
                        .then(() => onNotify("Workstation locked."))
                        .catch((e) => onNotify(e.message))
                    }
                  >
                    <Lock size={13} /> Lock
                  </button>
                </div>
              </section>

              <section className="jiwa-card filled">
                <h3 className="jiwa-card-title">Clipboard & URL</h3>
                <div className="jiwa-row">
                  <input
                    className="jiwa-input"
                    style={{ flex: 1 }}
                    value={clipText}
                    onChange={(e) => setClipText(e.target.value)}
                    placeholder="Text to copy to clipboard..."
                  />
                  <button
                    type="button"
                    className="jiwa-btn jiwa-btn-sm"
                    onClick={() =>
                      apiFetch("/api/v1/desktop/clipboard", { method: "POST", body: JSON.stringify({ text: clipText }) })
                        .then(() => onNotify("Copied to clipboard."))
                        .catch((e) => onNotify(e.message))
                    }
                  >
                    <Clipboard size={13} /> Set
                  </button>
                  <button
                    type="button"
                    className="jiwa-btn jiwa-btn-sm"
                    onClick={() =>
                      apiFetch<{ text: string }>("/api/v1/desktop/clipboard")
                        .then((r) => setClipText(r.text || ""))
                        .catch((e) => onNotify(e.message))
                    }
                  >
                    Read
                  </button>
                </div>
                <div className="jiwa-row">
                  <input
                    className="jiwa-input"
                    style={{ flex: 1 }}
                    value={urlInput}
                    onChange={(e) => setUrlInput(e.target.value)}
                    placeholder="https://..."
                  />
                  <button
                    type="button"
                    className="jiwa-btn jiwa-btn-sm"
                    onClick={() =>
                      apiFetch("/api/v1/desktop/open-url", { method: "POST", body: JSON.stringify({ url: urlInput }) })
                        .then(() => onNotify(`Opened ${urlInput}`))
                        .catch((e) => onNotify(e.message))
                    }
                  >
                    <Globe size={13} /> Open URL
                  </button>
                </div>
                {shotUrl && (
                  <img
                    src={shotUrl}
                    alt="Desktop screenshot"
                    style={{ width: "100%", maxHeight: 160, objectFit: "contain", borderRadius: 10, border: "1px solid var(--border)" }}
                  />
                )}
              </section>
            </div>

            <section className="jiwa-card filled">
              <div className="jiwa-row-between">
                <h3 className="jiwa-card-title">Open Windows ({windowsData?.windows?.length ?? 0})</h3>
                <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={loadWindowsAndActions}>
                  <RefreshCw size={12} /> Reload
                </button>
              </div>
              <div className="jiwa-table-wrap">
                <table className="jiwa-table">
                  <thead>
                    <tr>
                      <th>Title</th>
                      <th>HWND</th>
                      <th>Controls</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(windowsData?.windows || []).slice(0, 25).map((w: any) => (
                      <tr key={w.hwnd}>
                        <td style={{ color: "var(--text)", fontWeight: 500 }}>{w.title || "(Untitled)"}</td>
                        <td className="mono">{w.hwnd}</td>
                        <td>
                          <div className="jiwa-row" style={{ gap: 6 }}>
                            <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={() => doWindowAction("focus", w.hwnd, w.title)}>
                              Focus
                            </button>
                            <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={() => doWindowAction("minimize", w.hwnd, w.title)}>
                              <Minimize2 size={12} />
                            </button>
                            <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={() => doWindowAction("maximize", w.hwnd, w.title)}>
                              <Maximize2 size={12} />
                            </button>
                            <button type="button" className="jiwa-btn jiwa-btn-danger jiwa-btn-sm" onClick={() => doWindowAction("close", w.hwnd, w.title)}>
                              <X size={12} />
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>

            <section className="jiwa-card filled">
              <h3 className="jiwa-card-title">Recent Desktop Actions ({actions.length})</h3>
              <div className="jiwa-table-wrap">
                <table className="jiwa-table">
                  <thead>
                    <tr>
                      <th>Action</th>
                      <th>Target</th>
                      <th>Status</th>
                      <th>Time</th>
                    </tr>
                  </thead>
                  <tbody>
                    {actions.slice(0, 15).map((a) => (
                      <tr key={a.id}>
                        <td className="mono">{a.action_type}</td>
                        <td>{a.target_element || a.target_app || "—"}</td>
                        <td>
                          <span className={`jiwa-tag ${a.verified ? "ok" : "warn"}`}>{a.status}</span>
                        </td>
                        <td className="mono">{a.duration_ms}ms</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          </>
        )}
      </div>
    </div>
  );
}
