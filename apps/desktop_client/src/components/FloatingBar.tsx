import React, { useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, ExternalLink, Mic, MicOff } from "lucide-react";
import {
  ApprovalMode,
  approvalLabel,
  ConnectionStatus,
  JiwaAccess,
  JiwaPrefs,
  JiwaView,
  ShowInPref,
} from "../types";
import { JiwaLogo, ToggleSwitch } from "./JiwaIcons";

const SHORTCUT_OPTIONS = ["Ctrl Space", "Ctrl Shift Space", "Alt Space"];

export function FloatingBar({
  visible,
  expanded,
  onToggleExpand,
  onClosePopover,
  listening,
  onToggleMic,
  onSubmitCommand,
  prefs,
  connection,
  onUpdatePrefs,
  onNavigate,
}: {
  visible: boolean;
  expanded: boolean;
  onToggleExpand: () => void;
  onClosePopover: () => void;
  listening: boolean;
  onToggleMic: () => void;
  onSubmitCommand: (cmd: string) => void;
  prefs: JiwaPrefs;
  connection: ConnectionStatus | null;
  onUpdatePrefs: (patch: Partial<JiwaPrefs> & { access?: Partial<JiwaAccess> }) => void;
  onNavigate: (view: JiwaView) => void;
}) {
  const [text, setText] = useState("");
  const [subMenu, setSubMenu] = useState<null | "ask" | "access" | "shortcut" | "voice" | "more">(null);
  const wrapRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!expanded) setSubMenu(null);
  }, [expanded]);

  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      if (expanded && wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        onClosePopover();
      }
    };
    window.addEventListener("mousedown", onDown);
    return () => window.removeEventListener("mousedown", onDown);
  }, [expanded, onClosePopover]);

  if (!visible) return null;

  const accessCount = Object.values(prefs.access).filter(Boolean).length;
  const aiSub =
    connection && connection.provider !== "none" && connection.configured
      ? `${connection.display_name}${connection.model ? ` · ${connection.model}` : ""}`
      : "Not set up yet";

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const cmd = text.trim();
    if (!cmd) return;
    setText("");
    onSubmitCommand(cmd);
    if (expanded) onClosePopover();
  };

  return (
    <div ref={wrapRef} className={`jiwa-floating-wrap ${expanded ? "expanded" : ""}`}>
      <form className="jiwa-floating-pill" onSubmit={handleSubmit}>
        <button type="button" className="jiwa-floating-logo-btn" title="Open Orchestra quick menu" onClick={onToggleExpand}>
          <JiwaLogo size={20} />
        </button>
        <input
          className="jiwa-floating-input"
          placeholder="Ask Orchestra..."
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Escape" && expanded) {
              e.stopPropagation();
              onClosePopover();
            }
          }}
        />
        <button
          type="button"
          className={`jiwa-floating-mic ${listening ? "listening" : ""}`}
          title={listening ? "Stop listening" : "Start voice command"}
          onClick={onToggleMic}
        >
          {listening ? <MicOff size={15} /> : <Mic size={15} />}
        </button>
      </form>

      {expanded && (
        <div className="jiwa-floating-popover">
          {subMenu === null && (
            <>
              <button type="button" className="jiwa-pop-row" onClick={() => { onClosePopover(); onNavigate("connections"); }}>
                <div>
                  <div className="jiwa-pop-title">Your AI</div>
                  <div className="jiwa-pop-sub">{aiSub}</div>
                </div>
                <ChevronRight size={15} color="var(--muted)" />
              </button>

              <button type="button" className="jiwa-pop-row" onClick={() => setSubMenu("voice")}>
                <div>
                  <div className="jiwa-pop-title">Voice</div>
                  <div className="jiwa-pop-sub">
                    {prefs.wake_mode === "ai_voice" && connection?.configured
                      ? `Heard by ${connection.display_name}`
                      : prefs.voice_engine || "Local speech recognition"}
                  </div>
                </div>
                <ChevronRight size={15} color="var(--muted)" />
              </button>

              <button type="button" className="jiwa-pop-row" onClick={() => setSubMenu("ask")}>
                <div>
                  <div className="jiwa-pop-title">Ask before</div>
                  <div className="jiwa-pop-sub">{approvalLabel(prefs.approval_mode)}</div>
                </div>
                <ChevronRight size={15} color="var(--muted)" />
              </button>

              <button type="button" className="jiwa-pop-row" onClick={() => setSubMenu("access")}>
                <div>
                  <div className="jiwa-pop-title">Access</div>
                  <div className="jiwa-pop-sub">{accessCount === 5 ? "Everything is on" : `${accessCount} of 5 permissions on`}</div>
                </div>
                <ChevronRight size={15} color="var(--muted)" />
              </button>

              <button type="button" className="jiwa-pop-row" onClick={() => setSubMenu("shortcut")}>
                <div>
                  <div className="jiwa-pop-title">Shortcut</div>
                  <div className="jiwa-pop-sub">{prefs.shortcut}</div>
                </div>
                <ChevronRight size={15} color="var(--muted)" />
              </button>

              <div className="jiwa-pop-row-static">
                <span className="jiwa-pop-title">Show Orchestra in</span>
                <div className="jiwa-pop-seg">
                  {(["tray", "taskbar", "both"] as ShowInPref[]).map((opt) => (
                    <button key={opt} type="button" className={prefs.show_in === opt ? "active" : ""} onClick={() => onUpdatePrefs({ show_in: opt })}>
                      {opt.charAt(0).toUpperCase() + opt.slice(1)}
                    </button>
                  ))}
                </div>
              </div>

              <div className="jiwa-pop-row-static">
                <span className="jiwa-pop-title">Open at login</span>
                <ToggleSwitch checked={prefs.open_at_login} label="Open at login" onChange={(next) => onUpdatePrefs({ open_at_login: next })} />
              </div>

              <button type="button" className="jiwa-pop-row" onClick={() => setSubMenu("more")}>
                <span className="jiwa-pop-title">More</span>
                <div className="jiwa-row" style={{ gap: 6 }}>
                  <span className="jiwa-pop-sub" style={{ marginTop: 0 }}>Version 0.9.3</span>
                  <ChevronRight size={15} color="var(--muted)" />
                </div>
              </button>
            </>
          )}

          {subMenu !== null && (
            <>
              <button type="button" className="jiwa-pop-row" onClick={() => setSubMenu(null)}>
                <div className="jiwa-row" style={{ gap: 6 }}>
                  <ChevronLeft size={15} />
                  <span className="jiwa-pop-title">
                    {subMenu === "ask" ? "Ask before" : subMenu === "access" ? "Access" : subMenu === "shortcut" ? "Shortcut" : subMenu === "voice" ? "Voice" : "More"}
                  </span>
                </div>
              </button>

              {subMenu === "ask" && (
                <div className="jiwa-pop-subpanel">
                  {(
                    [
                      ["hands-free", "Hands-free (run immediately)"],
                      ["sensitive", "Sensitive actions only"],
                      ["always", "Always ask before acting"],
                    ] as [ApprovalMode, string][]
                  ).map(([id, label]) => (
                    <button key={id} type="button" className={`jiwa-dropdown-item ${prefs.approval_mode === id ? "active" : ""}`} onClick={() => { onUpdatePrefs({ approval_mode: id }); setSubMenu(null); }}>
                      {label}
                    </button>
                  ))}
                </div>
              )}

              {subMenu === "access" && (
                <div className="jiwa-pop-subpanel">
                  {(
                    [
                      ["desktop_control", "Desktop control"],
                      ["screen_view", "Screen view"],
                      ["microphone", "Microphone"],
                      ["app_launch", "App launch"],
                      ["file_access", "File access"],
                    ] as [keyof JiwaAccess, string][]
                  ).map(([key, label]) => (
                    <div key={key} className="jiwa-row-between" style={{ padding: "3px 2px" }}>
                      <span style={{ fontSize: 13 }}>{label}</span>
                      <ToggleSwitch checked={Boolean(prefs.access[key])} label={label} onChange={(next) => onUpdatePrefs({ access: { ...prefs.access, [key]: next } })} />
                    </div>
                  ))}
                </div>
              )}

              {subMenu === "shortcut" && (
                <div className="jiwa-pop-subpanel">
                  {SHORTCUT_OPTIONS.map((sc) => (
                    <button key={sc} type="button" className={`jiwa-dropdown-item ${prefs.shortcut === sc ? "active" : ""}`} onClick={() => { onUpdatePrefs({ shortcut: sc }); setSubMenu(null); }}>
                      {sc}
                    </button>
                  ))}
                </div>
              )}

              {subMenu === "voice" && (
                <div className="jiwa-pop-subpanel">
                  <button type="button" className={`jiwa-dropdown-item ${prefs.wake_mode === "local" ? "active" : ""}`} onClick={() => onUpdatePrefs({ wake_mode: "local", voice_engine: "Local speech recognition" })}>
                    Local speech recognition
                  </button>
                  <button type="button" className={`jiwa-dropdown-item ${prefs.wake_mode === "ai_voice" ? "active" : ""}`} onClick={() => onUpdatePrefs({ wake_mode: "ai_voice", voice_engine: connection?.configured ? `Heard by ${connection.display_name}` : "AI voice (setup needed)" })}>
                    AI voice streaming
                  </button>
                  <button type="button" className="jiwa-btn jiwa-btn-sm" style={{ marginTop: 4 }} onClick={() => { onClosePopover(); onNavigate("voice"); }}>
                    Open Voice settings
                  </button>
                </div>
              )}

              {subMenu === "more" && (
                <div className="jiwa-pop-subpanel">
                  <div className="jiwa-card-hint">Orchestra v0.9.3 · 15-agent autonomous Windows platform + Jiwa voice & UI.</div>
                  {window.orchestraDesktop?.toggleFloating && (
                    <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={() => { window.orchestraDesktop?.toggleFloating?.(false); onClosePopover(); }}>
                      <ExternalLink size={12} /> Pop out desktop widget
                    </button>
                  )}
                  <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={() => { onClosePopover(); onNavigate("desktop"); }}>
                    Open Live Desktop Control
                  </button>
                  <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={() => { onClosePopover(); onNavigate("settings"); }}>
                    All Settings
                  </button>
                  <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={() => { onClosePopover(); onNavigate("activity"); }}>
                    Activity & Diagnostics
                  </button>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}
