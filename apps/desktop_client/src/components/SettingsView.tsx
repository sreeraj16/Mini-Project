import React, { useState } from "react";
import { FolderOpen, LogOut, Monitor, Plus, Trash2 } from "lucide-react";
import { apiFetch, User } from "../api";
import { JiwaAccess, JiwaPrefs, ShowInPref, ThemePref } from "../types";
import { ToggleSwitch } from "./JiwaIcons";
import { LiveDesktopPreview, NotificationsView, PrivacyPanel } from "./OperatorViews";

type SettingsTab = "general" | "privacy" | "apps" | "notifications" | "raw";

export function SettingsView({
  user,
  prefs,
  desktopStatus,
  scopes,
  appPerms,
  notifications,
  settingsList,
  onUpdatePrefs,
  onToggleEstop,
  onRefreshAll,
  onLogout,
  onNotify,
}: {
  user: User;
  prefs: JiwaPrefs;
  desktopStatus: any;
  scopes: any[];
  appPerms: any[];
  notifications: any[];
  settingsList: any[];
  onUpdatePrefs: (patch: Partial<JiwaPrefs> & { access?: Partial<JiwaAccess> }) => void;
  onToggleEstop: () => void;
  onRefreshAll: () => Promise<void>;
  onLogout: () => void;
  onNotify: (msg: string) => void;
}) {
  const [tab, setTab] = useState<SettingsTab>("general");
  const [showPreview, setShowPreview] = useState(false);
  const [newScopePath, setNewScopePath] = useState("");
  const [newAppName, setNewAppName] = useState("");
  const [newAppExe, setNewAppExe] = useState("");
  const [newSettingKey, setNewSettingKey] = useState("");
  const [newSettingVal, setNewSettingVal] = useState("{}");

  const estopActive = Boolean(desktopStatus?.estop?.active);

  const handleAddScope = async () => {
    if (!newScopePath.trim()) return;
    try {
      await apiFetch("/api/v1/security/folder-scopes", {
        method: "POST",
        body: JSON.stringify({
          path: newScopePath.trim(),
          label: newScopePath.trim().split(/[\\/]/).pop() || "Folder",
          allow_read: true,
          allow_write: true,
          allow_move: true,
          allow_delete: false,
        }),
      });
      setNewScopePath("");
      onNotify("Folder access granted.");
      await onRefreshAll();
    } catch (e: any) {
      onNotify(e.message);
    }
  };

  const handleAddApp = async () => {
    if (!newAppName.trim() || !newAppExe.trim()) return;
    try {
      await apiFetch("/api/v1/security/app-permissions", {
        method: "POST",
        body: JSON.stringify({
          app_name: newAppName.trim(),
          executable_path: newAppExe.trim(),
          allow_launch: true,
          allow_focus: true,
          allow_input: true,
          allow_capture: true,
        }),
      });
      setNewAppName("");
      setNewAppExe("");
      onNotify("App permission added.");
      await onRefreshAll();
    } catch (e: any) {
      onNotify(e.message);
    }
  };

  return (
    <div className="jiwa-page">
      <div className={`jiwa-page-inner ${tab !== "general" ? "wide" : ""}`}>
        <h1 className="jiwa-page-title">Settings</h1>

        <div className="jiwa-tabs">
          <button type="button" className={`jiwa-tab ${tab === "general" ? "active" : ""}`} onClick={() => setTab("general")}>General</button>
          <button type="button" className={`jiwa-tab ${tab === "privacy" ? "active" : ""}`} onClick={() => setTab("privacy")}>Access & Privacy</button>
          <button type="button" className={`jiwa-tab ${tab === "apps" ? "active" : ""}`} onClick={() => setTab("apps")}>App Permissions ({appPerms.length})</button>
          <button type="button" className={`jiwa-tab ${tab === "notifications" ? "active" : ""}`} onClick={() => setTab("notifications")}>Notifications ({notifications.length})</button>
          <button type="button" className={`jiwa-tab ${tab === "raw" ? "active" : ""}`} onClick={() => setTab("raw")}>Raw Settings</button>
        </div>

        {tab === "general" && (
          <>
            <section className="jiwa-card">
              <h2 className="jiwa-card-title">General</h2>
              <div className="jiwa-row-between">
                <div>
                  <div className="jiwa-pop-title">Floating bar</div>
                  <div className="jiwa-pop-sub">Show the quick Ask Orchestra pill ({prefs.shortcut})</div>
                </div>
                <ToggleSwitch
                  checked={prefs.floating_bar_enabled}
                  label="Floating bar"
                  onChange={(next) => onUpdatePrefs({ floating_bar_enabled: next })}
                />
              </div>

              <div className="jiwa-row-between">
                <span className="jiwa-pop-title">Appearance</span>
                <div className="jiwa-pop-seg">
                  {(["light", "dark", "auto"] as ThemePref[]).map((t) => (
                    <button key={t} type="button" className={prefs.theme === t ? "active" : ""} onClick={() => onUpdatePrefs({ theme: t })}>
                      {t.charAt(0).toUpperCase() + t.slice(1)}
                    </button>
                  ))}
                </div>
              </div>

              <div className="jiwa-row-between">
                <span className="jiwa-pop-title">Show Orchestra in</span>
                <div className="jiwa-pop-seg">
                  {(["tray", "taskbar", "both"] as ShowInPref[]).map((opt) => (
                    <button key={opt} type="button" className={prefs.show_in === opt ? "active" : ""} onClick={() => onUpdatePrefs({ show_in: opt })}>
                      {opt.charAt(0).toUpperCase() + opt.slice(1)}
                    </button>
                  ))}
                </div>
              </div>

              <div className="jiwa-row-between">
                <span className="jiwa-pop-title">Open at login</span>
                <ToggleSwitch checked={prefs.open_at_login} label="Open at login" onChange={(next) => onUpdatePrefs({ open_at_login: next })} />
              </div>

              <div className="jiwa-row-between">
                <span className="jiwa-pop-title">Global shortcut</span>
                <select className="jiwa-select" style={{ minWidth: 165 }} value={prefs.shortcut} onChange={(e) => onUpdatePrefs({ shortcut: e.target.value })}>
                  <option value="Ctrl Space">Ctrl Space</option>
                  <option value="Ctrl Shift Space">Ctrl Shift Space</option>
                  <option value="Alt Space">Alt Space</option>
                </select>
              </div>
            </section>

            <section className="jiwa-card">
              <div className="jiwa-row-between">
                <div>
                  <h2 className="jiwa-card-title">Desktop controls & safety</h2>
                  <p className="jiwa-card-hint">
                    {estopActive ? "Emergency stop is ACTIVE — desktop actions are paused." : "Desktop automation is ready."}
                  </p>
                </div>
                <div className="jiwa-row">
                  <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={() => setShowPreview((v) => !v)}>
                    <Monitor size={14} /> {showPreview ? "Hide live preview" : "Live preview"}
                  </button>
                  <button type="button" className={`jiwa-btn jiwa-btn-sm ${estopActive ? "jiwa-btn-primary" : "jiwa-btn-danger"}`} onClick={onToggleEstop}>
                    {estopActive ? "Resume controls" : "Emergency stop"}
                  </button>
                </div>
              </div>
              {showPreview && <LiveDesktopPreview compact />}
            </section>

            <section className="jiwa-card">
              <div className="jiwa-row-between">
                <div>
                  <div className="jiwa-pop-title">{user.display_name}</div>
                  <div className="jiwa-pop-sub">{user.email} · Orchestra v0.9.3</div>
                </div>
                <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={onLogout}>
                  <LogOut size={14} /> Sign out
                </button>
              </div>
            </section>
          </>
        )}

        {tab === "privacy" && (
          <>
            <section className="jiwa-card filled">
              <h2 className="jiwa-card-title">Quick Access Switches</h2>
              {(
                [
                  ["desktop_control", "Desktop control", "Allow clicking, typing, scrolling, and window tiling."],
                  ["screen_view", "Screen view", "Allow capturing screen snapshots to understand active apps."],
                  ["microphone", "Microphone", "Allow voice dictation and wake listening."],
                  ["app_launch", "App launch", "Allow opening allowlisted apps."],
                  ["file_access", "File access", "Allow reading and writing files inside authorized folders."],
                ] as [keyof JiwaAccess, string, string][]
              ).map(([key, label, desc]) => (
                <div key={key} className="jiwa-row-between">
                  <div>
                    <div className="jiwa-pop-title">{label}</div>
                    <div className="jiwa-pop-sub">{desc}</div>
                  </div>
                  <ToggleSwitch checked={Boolean(prefs.access[key])} label={label} onChange={(next) => onUpdatePrefs({ access: { ...prefs.access, [key]: next } })} />
                </div>
              ))}
            </section>

            <PrivacyPanel toast={onNotify} />

            <section className="jiwa-card filled">
              <h2 className="jiwa-card-title">Authorized folders</h2>
              <div className="jiwa-row">
                <input className="jiwa-input" style={{ flex: 1 }} placeholder="C:\Users\...\Documents\Project" value={newScopePath} onChange={(e) => setNewScopePath(e.target.value)} />
                {window.orchestraDesktop?.selectFolder && (
                  <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={async () => { const p = await window.orchestraDesktop?.selectFolder(); if (p) setNewScopePath(p); }}>
                    <FolderOpen size={14} />
                  </button>
                )}
                <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={handleAddScope}><Plus size={14} /> Add</button>
              </div>
              {scopes.map((s) => (
                <div key={s.id} className="jiwa-activity-row" style={{ padding: "8px 2px" }}>
                  <span className="mono" style={{ fontSize: 12 }}>{s.path}</span>
                  <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={async () => { await apiFetch(`/api/v1/security/folder-scopes/${s.id}`, { method: "DELETE" }); await onRefreshAll(); }}>
                    <Trash2 size={12} />
                  </button>
                </div>
              ))}
            </section>
          </>
        )}

        {tab === "apps" && (
          <>
            <section className="jiwa-card filled">
              <div className="jiwa-row-between">
                <div>
                  <h2 className="jiwa-card-title">Application Allowlist</h2>
                  <p className="jiwa-card-hint">Control which Windows executables Orchestra can launch, focus, or type into.</p>
                </div>
                <button
                  type="button"
                  className="jiwa-btn jiwa-btn-primary jiwa-btn-sm"
                  onClick={async () => {
                    try {
                      await apiFetch("/api/v1/security/grant-full-desktop", { method: "POST", body: JSON.stringify({ allow_input: true }) });
                      onNotify("Full desktop allowlist profile enabled.");
                      await onRefreshAll();
                    } catch (e: any) {
                      onNotify(e.message);
                    }
                  }}
                >
                  Grant Full Desktop Profile
                </button>
              </div>
              <div className="jiwa-row">
                <input className="jiwa-input" style={{ flex: 1 }} placeholder="App name (e.g. Notepad)" value={newAppName} onChange={(e) => setNewAppName(e.target.value)} />
                <input className="jiwa-input" style={{ flex: 1 }} placeholder="Executable (e.g. notepad.exe)" value={newAppExe} onChange={(e) => setNewAppExe(e.target.value)} />
                <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={handleAddApp}><Plus size={14} /> Add</button>
              </div>
            </section>

            <section className="jiwa-card filled">
              <div className="jiwa-table-wrap">
                <table className="jiwa-table">
                  <thead><tr><th>App</th><th>Executable</th><th>Launch</th><th>Input</th><th>Capture</th><th></th></tr></thead>
                  <tbody>
                    {appPerms.map((p) => (
                      <tr key={p.id}>
                        <td style={{ color: "var(--text)", fontWeight: 500 }}>{p.app_name}</td>
                        <td className="mono">{p.executable_path}</td>
                        <td><input type="checkbox" checked={Boolean(p.allow_launch)} onChange={async (e) => { await apiFetch(`/api/v1/security/app-permissions/${p.id}`, { method: "PATCH", body: JSON.stringify({ allow_launch: e.target.checked }) }); await onRefreshAll(); }} /></td>
                        <td><input type="checkbox" checked={Boolean(p.allow_input)} onChange={async (e) => { await apiFetch(`/api/v1/security/app-permissions/${p.id}`, { method: "PATCH", body: JSON.stringify({ allow_input: e.target.checked }) }); await onRefreshAll(); }} /></td>
                        <td><input type="checkbox" checked={Boolean(p.allow_capture)} onChange={async (e) => { await apiFetch(`/api/v1/security/app-permissions/${p.id}`, { method: "PATCH", body: JSON.stringify({ allow_capture: e.target.checked }) }); await onRefreshAll(); }} /></td>
                        <td><button type="button" className="jiwa-btn jiwa-btn-sm" onClick={async () => { await apiFetch(`/api/v1/security/app-permissions/${p.id}`, { method: "DELETE" }); await onRefreshAll(); }}><Trash2 size={12} /></button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          </>
        )}

        {tab === "notifications" && (
          <NotificationsView
            notifications={notifications}
            onMarkAllRead={async () => {
              await apiFetch("/api/v1/notifications/read-all", { method: "POST" });
              await onRefreshAll();
              onNotify("All notifications marked read.");
            }}
          />
        )}

        {tab === "raw" && (
          <section className="jiwa-card filled">
            <h2 className="jiwa-card-title">System Settings (JSON)</h2>
            <div className="jiwa-row">
              <input className="jiwa-input" style={{ maxWidth: 220 }} placeholder="setting_key" value={newSettingKey} onChange={(e) => setNewSettingKey(e.target.value)} />
              <input className="jiwa-input mono" style={{ flex: 1 }} placeholder='{"enabled": true}' value={newSettingVal} onChange={(e) => setNewSettingVal(e.target.value)} />
              <button
                type="button"
                className="jiwa-btn jiwa-btn-primary jiwa-btn-sm"
                onClick={async () => {
                  try {
                    const parsed = JSON.parse(newSettingVal);
                    await apiFetch("/api/v1/settings", { method: "PATCH", body: JSON.stringify({ key: newSettingKey.trim(), value: parsed }) });
                    setNewSettingKey(""); setNewSettingVal("{}");
                    onNotify("Setting saved.");
                    await onRefreshAll();
                  } catch (e: any) {
                    onNotify(e.message);
                  }
                }}
              >
                Save
              </button>
            </div>
            <div className="jiwa-table-wrap">
              <table className="jiwa-table">
                <thead><tr><th>Key</th><th>Category</th><th>Value</th></tr></thead>
                <tbody>
                  {settingsList.map((s) => (
                    <tr key={s.key}>
                      <td className="mono" style={{ color: "var(--text)" }}>{s.key}</td>
                      <td>{s.category}</td>
                      <td className="mono" style={{ fontSize: 11.5 }}>{JSON.stringify(s.value).slice(0, 140)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}
      </div>
    </div>
  );
}
