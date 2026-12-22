import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  Bell,
  CheckCircle2,
  Crosshair,
  Download,
  Eye,
  EyeOff,
  FileSpreadsheet,
  Hand,
  Keyboard,
  Layers,
  Maximize2,
  Mic,
  MicOff,
  Monitor,
  MousePointer2,
  OctagonAlert,
  Pause,
  Play,
  PlugZap,
  RefreshCw,
  Send,
  Shield,
  Sliders,
  Sparkles,
  Square,
  Trash2,
  Volume2,
  VolumeX,
  X,
} from "lucide-react";
import { apiFetch, connectDesktopStream, downloadAuthenticatedFile } from "../api";

/* ============================================================================
   Reusable Real-Time Desktop Preview (WebSocket frame stream + honest states)
   ============================================================================ */
export function LiveDesktopPreview({
  compact = false,
  onTakeoverChange,
}: {
  compact?: boolean;
  onTakeoverChange?: (tk: any) => void;
}) {
  const [connected, setConnected] = useState(false);
  const [paused, setPaused] = useState(false);
  const [mode, setMode] = useState<"active_app" | "display">("active_app");
  const [fps, setFps] = useState(compact ? 1 : 1.5);
  const [quality, setQuality] = useState(compact ? 55 : 72);
  const [displayIndex, setDisplayIndex] = useState(0);
  const [monitors, setMonitors] = useState<any[]>([]);
  const [frameSrc, setFrameSrc] = useState<string | null>(null);
  const [frameMeta, setFrameMeta] = useState<any>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [overlays, setOverlays] = useState<any[]>([]);
  const [takeover, setTakeover] = useState<any>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const boxRef = useRef<HTMLDivElement | null>(null);

  const loadMonitors = useCallback(async () => {
    try {
      const m = await apiFetch<any[]>("/api/v1/desktop/monitors");
      setMonitors(Array.isArray(m) ? m : []);
    } catch {
      setMonitors([]);
    }
  }, []);

  useEffect(() => {
    loadMonitors();
  }, [loadMonitors]);

  useEffect(() => {
    let closedByUs = false;
    let reconnectTimer: any = null;

    const connect = () => {
      if (closedByUs) return;
      const ws = connectDesktopStream(
        { fps, quality, displayIndex, mode },
        (msg) => {
          if (msg.takeover) {
            setTakeover(msg.takeover);
            onTakeoverChange?.(msg.takeover);
          }
          if (Array.isArray(msg.overlays)) {
            setOverlays(msg.overlays);
            window.orchestraDesktop?.pushOverlays?.(msg.overlays).catch(() => {});
          }
          if (msg.type === "frame") {
            if (msg.ok) {
              setErrorMsg(null);
              setFrameMeta(msg);
              if (msg.data_b64) {
                setFrameSrc(`data:${msg.mime || "image/png"};base64,${msg.data_b64}`);
              }
            } else {
              setErrorMsg(msg.error || "Desktop capture unavailable.");
            }
          }
        },
        (isOpen) => {
          setConnected(isOpen);
          if (!isOpen && !closedByUs) {
            reconnectTimer = setTimeout(connect, 2500);
          }
        }
      );
      wsRef.current = ws;
    };

    connect();
    return () => {
      closedByUs = true;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      try {
        wsRef.current?.close();
      } catch {
        /* ignore */
      }
    };
  }, [displayIndex, fps, mode, onTakeoverChange, quality]);

  const sendCtrl = (patch: Record<string, any>) => {
    try {
      if (wsRef.current?.readyState === WebSocket.OPEN) {
        wsRef.current.send(JSON.stringify(patch));
      }
    } catch {
      /* ignore */
    }
  };

  const togglePause = () => {
    const next = !paused;
    setPaused(next);
    sendCtrl({ paused: next });
  };

  const goFullscreen = () => {
    if (boxRef.current?.requestFullscreen) {
      boxRef.current.requestFullscreen().catch(() => {});
    }
  };

  const srcBounds = frameMeta?.source_bounds || { left: 0, top: 0, width: 1920, height: 1080 };

  return (
    <div ref={boxRef} className="card" style={{ padding: compact ? 12 : 16 }}>
      <div className="row between" style={{ marginBottom: 10, flexWrap: "wrap", gap: 8 }}>
        <div className="row" style={{ gap: 8 }}>
          <Monitor size={15} />
          <strong style={{ fontSize: 13 }}>{compact ? "Live Desktop Preview" : "Live Screen Observation Stream"}</strong>
          <span className={connected ? "tag tag-ok" : "tag tag-bad"}>{connected ? "LIVE WS" : "RECONNECTING"}</span>
          {takeover?.takeover_active && <span className="tag tag-warn">USER CONTROL</span>}
          {frameMeta && !errorMsg && (
            <span className="small muted">
              {frameMeta.target_window_title ? `${frameMeta.target_window_title.slice(0, 22)} · ` : ""}
              {frameMeta.width}×{frameMeta.height} · {frameMeta.latency_ms}ms
            </span>
          )}
        </div>
        <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
          <button
            className={`btn btn-sm ${mode === "active_app" ? "btn-primary" : ""}`}
            title="Crop preview to target app window (prevents ORCHESTRA mirror-of-mirrors)"
            onClick={() => {
              const next = mode === "active_app" ? "display" : "active_app";
              setMode(next);
              sendCtrl({ mode: next });
            }}
          >
            {mode === "active_app" ? "Active App" : "Full Display"}
          </button>
          {monitors.length > 1 && (
            <select
              className="input"
              style={{ width: 130, padding: "4px 8px", fontSize: 12 }}
              value={displayIndex}
              onChange={(e) => {
                const idx = Number(e.target.value);
                setDisplayIndex(idx);
                sendCtrl({ display_index: idx });
              }}
            >
              {monitors.map((m) => (
                <option key={m.index} value={m.index}>
                  Display {m.index + 1} {m.is_primary ? "(Primary)" : ""}
                </option>
              ))}
            </select>
          )}
          {!compact && (
            <>
              <label className="small muted row" style={{ gap: 4 }}>
                FPS
                <input
                  type="range"
                  min={0.5}
                  max={4}
                  step={0.5}
                  value={fps}
                  style={{ width: 64 }}
                  onChange={(e) => {
                    const v = Number(e.target.value);
                    setFps(v);
                    sendCtrl({ fps: v });
                  }}
                />
                <span>{fps}</span>
              </label>
              <label className="small muted row" style={{ gap: 4 }}>
                Q
                <input
                  type="range"
                  min={25}
                  max={95}
                  step={10}
                  value={quality}
                  style={{ width: 64 }}
                  onChange={(e) => {
                    const v = Number(e.target.value);
                    setQuality(v);
                    sendCtrl({ quality: v });
                  }}
                />
              </label>
            </>
          )}
          <button className="btn btn-sm" onClick={togglePause}>
            {paused ? <Play size={13} /> : <Pause size={13} />} {paused ? "Resume" : "Pause"}
          </button>
          <button className="btn btn-sm" onClick={goFullscreen} title="Fullscreen preview">
            <Maximize2 size={13} />
          </button>
        </div>
      </div>

      <div
        style={{
          position: "relative",
          width: "100%",
          aspectRatio: "16 / 9",
          maxHeight: compact ? 220 : 480,
          background: "#060911",
          borderRadius: 10,
          overflow: "hidden",
          border: "1px solid var(--border)",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
        }}
      >
        {frameSrc && !errorMsg ? (
          <>
            <img src={frameSrc} alt="Live Windows Desktop" style={{ width: "100%", height: "100%", objectFit: "contain" }} />
            {/* Live AI/User cursor reticle mapped from real coordinates */}
            {frameMeta?.cursor && srcBounds.width > 0 && (
              <div
                style={{
                  position: "absolute",
                  left: `${Math.max(0, Math.min(98, ((frameMeta.cursor.x - srcBounds.left) / srcBounds.width) * 100))}%`,
                  top: `${Math.max(0, Math.min(98, ((frameMeta.cursor.y - srcBounds.top) / srcBounds.height) * 100))}%`,
                  width: 14,
                  height: 14,
                  borderRadius: "50%",
                  border: "2px solid #38bdf8",
                  background: "rgba(56,189,248,0.28)",
                  transform: "translate(-50%,-50%)",
                  pointerEvents: "none",
                }}
                title={`Cursor (${frameMeta.cursor.x}, ${frameMeta.cursor.y})`}
              />
            )}
            {/* Visual Overlay Preview Annotations */}
            {overlays.map((ov) => (
              <div
                key={ov.id}
                style={{
                  position: "absolute",
                  left: `${((ov.x - srcBounds.left) / Math.max(1, srcBounds.width)) * 100}%`,
                  top: `${((ov.y - srcBounds.top) / Math.max(1, srcBounds.height)) * 100}%`,
                  width: `${(ov.width / Math.max(1, srcBounds.width)) * 100}%`,
                  height: `${(ov.height / Math.max(1, srcBounds.height)) * 100}%`,
                  border: `2px solid ${ov.color || "#38bdf8"}`,
                  borderRadius: ov.overlay_type === "circle" ? "999px" : 6,
                  background: "rgba(56,189,248,0.12)",
                  pointerEvents: "none",
                }}
              >
                {ov.label && (
                  <span
                    style={{
                      position: "absolute",
                      top: -22,
                      left: 0,
                      fontSize: 10,
                      padding: "2px 6px",
                      borderRadius: 4,
                      background: "rgba(15,23,42,0.92)",
                      color: "#fff",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {ov.label}
                  </span>
                )}
              </div>
            ))}
          </>
        ) : (
          <div style={{ textAlign: "center", padding: 20, maxWidth: 460 }}>
            <EyeOff size={24} style={{ opacity: 0.45, marginBottom: 8 }} />
            <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 4 }}>
              {errorMsg ? "Live Desktop Unavailable" : "Waiting for Live Windows Frame…"}
            </div>
            <div className="small muted">
              {errorMsg || "No fabricated placeholder image is shown. Connecting to your real Windows desktop companion stream."}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

/* ============================================================================
   Live Computer Control View
   ============================================================================ */
export function LiveControlView({ toast }: { toast: (m: string) => void }) {
  const [takeover, setTakeover] = useState<any>(null);
  const [cursorSpeed, setCursorSpeed] = useState(1.0);
  const [execSpeed, setExecSpeed] = useState(1.0);
  const [pauseOnUser, setPauseOnUser] = useState(true);
  const [coordX, setCoordX] = useState("640");
  const [coordY, setCoordY] = useState("360");
  const [dragToX, setDragToX] = useState("900");
  const [dragToY, setDragToY] = useState("500");
  const [typeText, setTypeText] = useState("");
  const [qaQuestion, setQaQuestion] = useState("What is currently on my screen and are there any errors?");
  const [qaResult, setQaResult] = useState<any>(null);
  const [ffLine, setFfLine] = useState('circle 320 220 48');
  const [ffResult, setFfResult] = useState<any>(null);
  const [ffClocks, setFfClocks] = useState<any[]>([]);
  const [noteApp, setNoteApp] = useState("notepad");
  const [noteText, setNoteText] = useState("");
  const [appNotes, setAppNotes] = useState<Record<string, string[]>>({});

  const loadFreefallExtras = useCallback(async () => {
    try {
      const [clks, notes] = await Promise.all([
        apiFetch<any[]>("/api/v1/freefall/clocks"),
        apiFetch<Record<string, string[]>>("/api/v1/freefall/app-notes"),
      ]);
      setFfClocks(Array.isArray(clks) ? clks : []);
      setAppNotes(notes || {});
    } catch {
      /* ignore */
    }
  }, []);

  useEffect(() => {
    loadFreefallExtras();
  }, [loadFreefallExtras]);

  const loadTakeover = useCallback(async () => {
    try {
      const tk = await apiFetch("/api/v1/desktop/takeover");
      setTakeover(tk);
      setCursorSpeed(tk.cursor_speed ?? 1.0);
      setExecSpeed(tk.execution_speed ?? 1.0);
      setPauseOnUser(tk.pause_on_user_input ?? true);
    } catch {
      /* ignore */
    }
  }, []);

  useEffect(() => {
    loadTakeover();
  }, [loadTakeover]);

  const engageTakeover = async () => {
    try {
      const tk = await apiFetch("/api/v1/desktop/takeover", {
        method: "POST",
        body: JSON.stringify({ reason: "Operator clicked Take Control" }),
      });
      setTakeover(tk);
      toast("Manual takeover active — AI input suspended.");
    } catch (e: any) {
      toast(e.message);
    }
  };

  const handBack = async () => {
    try {
      const res = await apiFetch("/api/v1/desktop/hand-back", { method: "POST" });
      setTakeover(res.takeover);
      toast(`Control returned. Re-observed '${res.screen_context?.foreground_window || "desktop"}'.`);
    } catch (e: any) {
      toast(e.message);
    }
  };

  const savePrefs = async (patch: Record<string, any>) => {
    try {
      const st = await apiFetch("/api/v1/desktop/control-prefs", {
        method: "PATCH",
        body: JSON.stringify(patch),
      });
      setTakeover(st);
      toast("Control preferences saved.");
    } catch (e: any) {
      toast(e.message);
    }
  };

  const askScreen = async () => {
    try {
      const r = await apiFetch("/api/v1/desktop/explain-screen", {
        method: "POST",
        body: JSON.stringify({ question: qaQuestion }),
      });
      setQaResult(r);
    } catch (e: any) {
      toast(e.message);
    }
  };

  return (
    <div className="stack">
      <div className="card">
        <div className="row between" style={{ flexWrap: "wrap", gap: 10 }}>
          <div className="row" style={{ gap: 10 }}>
            <Hand size={18} />
            <div>
              <strong>Live Collaboration & User Control</strong>
              <div className="small muted">
                {takeover?.takeover_active
                  ? `You hold manual control (${takeover.reason || "active"})`
                  : "AI control ready — moving your mouse pauses conflicting AI input automatically."}
              </div>
            </div>
          </div>
          <div className="row" style={{ gap: 8 }}>
            <span className={takeover?.takeover_active ? "tag tag-warn" : "tag tag-ok"}>
              {takeover?.takeover_active ? "USER TAKEOVER" : "AI READY"}
            </span>
            <button className="btn btn-sm" onClick={engageTakeover}>
              <Hand size={13} /> Take Control
            </button>
            <button className="btn btn-primary btn-sm" onClick={handBack}>
              <Play size={13} /> Hand Back (Re-observe)
            </button>
          </div>
        </div>
      </div>

      <LiveDesktopPreview onTakeoverChange={setTakeover} />

      <div className="grid-2">
        <div className="card stack">
          <div className="row between">
            <strong>Freefall Line-Command Console</strong>
            <span className="tag tag-info">MIT Grammar</span>
          </div>
          <div className="row" style={{ gap: 6 }}>
            <input className="input mono" style={{ flex: 1 }} value={ffLine} onChange={(e) => setFfLine(e.target.value)} placeholder='click 500 300 | circle 320 220 48 | type "hi" | clear' onKeyDown={(e) => e.key === "Enter" && apiFetch("/api/v1/freefall/execute", { method: "POST", body: JSON.stringify({ command: ffLine }) }).then((r) => { setFfResult(r); loadFreefallExtras(); })} />
            <button className="btn btn-primary btn-sm" onClick={() => apiFetch("/api/v1/freefall/execute", { method: "POST", body: JSON.stringify({ command: ffLine }) }).then((r) => { setFfResult(r); loadFreefallExtras(); toast(`Verdict: ${r.verdict}`); }).catch((e) => toast(e.message))}>
              Run Line
            </button>
          </div>
          <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
            {['circle 320 220 48', 'highlight 160 120 240 64', 'arrow 120 120 340 240', 'clear', 'scroll 0 0 0 360'].map((cmd) => (
              <button key={cmd} className="btn btn-sm mono" onClick={() => setFfLine(cmd)}>{cmd}</button>
            ))}
          </div>
          {ffResult && (
            <div className="small mono" style={{ padding: 8, borderRadius: 8, background: "rgba(99,102,241,0.08)", border: "1px solid var(--line)" }}>
              verdict={ffResult.verdict} · mode={ffResult.mode} {ffResult.clock ? `· dispatch=${ffResult.clock.dispatch_ms}ms` : ""} {ffResult.reason || ffResult.error || ""}
            </div>
          )}
          {ffClocks.length > 0 && (
            <div className="small muted mono">
              Recent clocks: {ffClocks.slice(0, 4).map((c) => `${c.command} (${c.total_ms}ms)`).join(" · ")}
            </div>
          )}
        </div>

        <div className="card stack">
          <strong>Per-App Notes (Freefall Privacy Pattern)</strong>
          <div className="row" style={{ gap: 6 }}>
            <input className="input" style={{ width: 120 }} value={noteApp} onChange={(e) => setNoteApp(e.target.value)} placeholder="App (e.g. notepad)" />
            <input className="input" style={{ flex: 1 }} value={noteText} onChange={(e) => setNoteText(e.target.value)} placeholder="App-specific instruction..." />
            <button className="btn btn-primary btn-sm" onClick={() => {
              if (!noteText.trim()) return;
              apiFetch("/api/v1/freefall/app-notes", { method: "POST", body: JSON.stringify({ app_name: noteApp, note: noteText }) })
                .then(() => { setNoteText(""); loadFreefallExtras(); toast("Per-app note saved."); })
                .catch((e) => toast(e.message));
            }}>Add</button>
          </div>
          {Object.keys(appNotes).length === 0 ? (
            <div className="small muted">No per-app notes yet. Notes apply only when that app is active.</div>
          ) : (
            <div className="stack" style={{ gap: 6 }}>
              {Object.entries(appNotes).map(([app, notes]) => (
                <div key={app} className="row between" style={{ fontSize: 12, padding: "4px 0", borderBottom: "1px solid var(--line)" }}>
                  <span><strong className="mono">{app}</strong>: {notes.join(" · ")}</span>
                  <button className="btn btn-sm" onClick={() => apiFetch(`/api/v1/freefall/app-notes/${encodeURIComponent(app)}`, { method: "DELETE" }).then(loadFreefallExtras)}><Trash2 size={11} /></button>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      <div className="grid-2">
        <div className="card stack">
          <strong>Pointer, Drag & Speed Controls</strong>
          <div className="row" style={{ gap: 10 }}>
            <label className="small muted" style={{ flex: 1 }}>
              Cursor Speed: {cursorSpeed.toFixed(1)}×
              <input
                type="range"
                min={0.2}
                max={3.0}
                step={0.2}
                value={cursorSpeed}
                style={{ width: "100%" }}
                onChange={(e) => setCursorSpeed(Number(e.target.value))}
                onMouseUp={() => savePrefs({ cursor_speed: cursorSpeed })}
              />
            </label>
            <label className="small muted" style={{ flex: 1 }}>
              Execution Speed: {execSpeed.toFixed(1)}×
              <input
                type="range"
                min={0.2}
                max={3.0}
                step={0.2}
                value={execSpeed}
                style={{ width: "100%" }}
                onChange={(e) => setExecSpeed(Number(e.target.value))}
                onMouseUp={() => savePrefs({ execution_speed: execSpeed })}
              />
            </label>
          </div>
          <label className="row small" style={{ gap: 8 }}>
            <input
              type="checkbox"
              checked={pauseOnUser}
              onChange={(e) => {
                setPauseOnUser(e.target.checked);
                savePrefs({ pause_on_user_input: e.target.checked });
              }}
            />
            Auto-pause AI input if I move my mouse
          </label>
          <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
            <input className="input" style={{ width: 76 }} value={coordX} onChange={(e) => setCoordX(e.target.value)} placeholder="X" />
            <input className="input" style={{ width: 76 }} value={coordY} onChange={(e) => setCoordY(e.target.value)} placeholder="Y" />
            <button
              className="btn btn-sm"
              onClick={() => apiFetch("/api/v1/desktop/cursor-move", { method: "POST", body: JSON.stringify({ x: Number(coordX), y: Number(coordY) }) }).then((r) => toast(r.verified ? `Moved to (${coordX},${coordY})` : r.error_message)).catch((e) => toast(e.message))}
            >
              <MousePointer2 size={13} /> Move
            </button>
            <button
              className="btn btn-sm"
              onClick={() => apiFetch("/api/v1/desktop/pointer-click", { method: "POST", body: JSON.stringify({ x: Number(coordX), y: Number(coordY), button: "left" }) }).then((r) => toast(r.verified ? "Clicked" : r.error_message)).catch((e) => toast(e.message))}
            >
              <Crosshair size={13} /> Click
            </button>
          </div>
          <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
            <input className="input" style={{ width: 76 }} value={dragToX} onChange={(e) => setDragToX(e.target.value)} placeholder="To X" />
            <input className="input" style={{ width: 76 }} value={dragToY} onChange={(e) => setDragToY(e.target.value)} placeholder="To Y" />
            <button
              className="btn btn-sm"
              onClick={() => apiFetch("/api/v1/desktop/drag-drop", { method: "POST", body: JSON.stringify({ from_x: Number(coordX), from_y: Number(coordY), to_x: Number(dragToX), to_y: Number(dragToY) }) }).then((r) => toast(r.verified ? "Drag & drop done" : r.error_message)).catch((e) => toast(e.message))}
            >
              Drag → ({dragToX},{dragToY})
            </button>
          </div>
          <div className="row" style={{ gap: 6 }}>
            <input className="input" style={{ flex: 1 }} value={typeText} onChange={(e) => setTypeText(e.target.value)} placeholder="Type text into active window..." />
            <button
              className="btn btn-primary btn-sm"
              onClick={() => {
                if (!typeText.trim()) return;
                apiFetch("/api/v1/desktop/type", { method: "POST", body: JSON.stringify({ text: typeText }) })
                  .then((r) => {
                    toast(r.verified ? "Typed into active window." : r.error_message);
                    if (r.verified) setTypeText("");
                  })
                  .catch((e) => toast(e.message));
              }}
            >
              <Send size={13} /> Type
            </button>
          </div>
        </div>

        <div className="card stack">
          <strong>Screen Understanding Q&A (Real Win32 / Vision)</strong>
          <div className="row" style={{ gap: 6 }}>
            <input className="input" style={{ flex: 1 }} value={qaQuestion} onChange={(e) => setQaQuestion(e.target.value)} />
            <button className="btn btn-primary btn-sm" onClick={askScreen}>
              <Sparkles size={13} /> Ask
            </button>
          </div>
          <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
            {["What is currently open?", "What is this error on my screen?", "List visible controls"].map((q) => (
              <button key={q} className="btn btn-sm" onClick={() => setQaQuestion(q)}>
                {q}
              </button>
            ))}
          </div>
          {qaResult && (
            <div style={{ padding: 10, borderRadius: 8, background: "rgba(56,189,248,0.08)", border: "1px solid var(--border)", fontSize: 13 }}>
              <div className="row between" style={{ marginBottom: 4 }}>
                <span className="small muted">Provider: {qaResult.llm_used ? qaResult.llm_provider : "Grounded Win32/UIA (no LLM key configured)"}</span>
                <span className="tag tag-info">{qaResult.context?.window_count ?? 0} windows</span>
              </div>
              <div>{qaResult.answer}</div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

/* ============================================================================
   Voice Assistant Dedicated View
   ============================================================================ */
export function VoiceConsoleView({
  listening,
  interimText,
  handsFree,
  speakReplies,
  busy,
  activeApp,
  turns,
  onToggleMic,
  onToggleHandsFree,
  onToggleSpeak,
  onStopSpeech,
  onRunCommand,
}: {
  listening: boolean;
  interimText: string;
  handsFree: boolean;
  speakReplies: boolean;
  busy: boolean;
  activeApp: string | null;
  turns: any[];
  onToggleMic: () => void;
  onToggleHandsFree: () => void;
  onToggleSpeak: () => void;
  onStopSpeech: () => void;
  onRunCommand: (cmd: string) => void;
}) {
  const voiceState = busy ? "EXECUTING" : listening ? "LISTENING" : "IDLE";
  const presets = [
    "Open Notepad and write a professional leave application",
    "What is currently open?",
    "Take control",
    "Give control back",
    "Explain what you're doing",
    "Where is the Save button?",
    "Take a screenshot",
    "Stop everything",
  ];
  return (
    <div className="stack">
      <div className="card" style={{ textAlign: "center", padding: 28 }}>
        <div
          style={{
            width: 84,
            height: 84,
            borderRadius: "50%",
            margin: "0 auto 14px",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            background: listening ? "rgba(56,189,248,0.22)" : "rgba(148,163,184,0.12)",
            border: `2px solid ${listening ? "#38bdf8" : "var(--border)"}`,
            cursor: "pointer",
          }}
          onClick={onToggleMic}
        >
          {listening ? <Mic size={34} color="#38bdf8" /> : <MicOff size={34} />}
        </div>
        <div className="row" style={{ justifyContent: "center", gap: 8, marginBottom: 6 }}>
          <span className={listening ? "tag tag-ok" : busy ? "tag tag-warn" : "tag tag-info"}>{voiceState}</span>
          {activeApp && <span className="tag tag-info">Context: {activeApp}</span>}
        </div>
        <div style={{ fontSize: 15, fontWeight: 600, minHeight: 24 }}>
          {interimText || (listening ? "Speak naturally — no need to click Submit…" : "Click the microphone to start continuous voice control")}
        </div>
        <div className="row" style={{ justifyContent: "center", gap: 8, marginTop: 14, flexWrap: "wrap" }}>
          <button className="btn btn-primary btn-sm" onClick={onToggleMic}>
            {listening ? <MicOff size={13} /> : <Mic size={13} />} {listening ? "Stop Mic" : "Start Listening"}
          </button>
          <button className="btn btn-sm" onClick={onToggleHandsFree}>
            Hands-Free: {handsFree ? "ON" : "OFF"}
          </button>
          <button className="btn btn-sm" onClick={onToggleSpeak}>
            {speakReplies ? <Volume2 size={13} /> : <VolumeX size={13} />} TTS: {speakReplies ? "ON" : "OFF"}
          </button>
          <button className="btn btn-sm" onClick={onStopSpeech}>
            <Square size={12} /> Interrupt Speech
          </button>
        </div>
      </div>

      <div className="card">
        <strong style={{ display: "block", marginBottom: 8 }}>Quick Contextual Voice Commands</strong>
        <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
          {presets.map((p) => (
            <button key={p} className="btn btn-sm" onClick={() => onRunCommand(p)}>
              {p}
            </button>
          ))}
        </div>
      </div>

      <div className="card">
        <strong style={{ display: "block", marginBottom: 8 }}>Recent Session Transcript ({turns.length})</strong>
        <div className="stack" style={{ maxHeight: 260, overflowY: "auto" }}>
          {turns.slice(-10).map((t) => (
            <div key={t.id} style={{ padding: 8, borderRadius: 8, border: "1px solid var(--border)", fontSize: 13 }}>
              <span className="tag tag-info" style={{ marginRight: 8 }}>{t.role === "user" ? "YOU" : "AI"}</span>
              {t.text}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

/* ============================================================================
   Screen Observation View (Multi-monitor + UI Control Inspector)
   ============================================================================ */
export function ScreenObservationView({ toast }: { toast: (m: string) => void }) {
  const [ctx, setCtx] = useState<any>(null);

  const refreshCtx = useCallback(async () => {
    try {
      setCtx(await apiFetch("/api/v1/desktop/context"));
    } catch (e: any) {
      toast(e.message);
    }
  }, [toast]);

  useEffect(() => {
    refreshCtx();
  }, [refreshCtx]);

  return (
    <div className="stack">
      <LiveDesktopPreview />
      <div className="card">
        <div className="row between" style={{ marginBottom: 10 }}>
          <strong>Detected Screen State, Errors & Controls</strong>
          <button className="btn btn-sm" onClick={refreshCtx}>
            <RefreshCw size={13} /> Re-observe Now
          </button>
        </div>
        {ctx ? (
          <div className="grid-2">
            <div className="stack">
              <div className="small muted">Foreground Window: <strong style={{ color: "var(--text)" }}>{ctx.foreground_window || "desktop"}</strong></div>
              <div className="small muted">Desktop Session: <strong>{ctx.desktop_name}</strong> ({ctx.interactive_desktop ? "Interactive Default" : "Isolated!"})</div>
              <div className="small muted">Monitors: <strong>{ctx.monitors?.length ?? 0}</strong> · Open Windows: <strong>{ctx.window_count}</strong></div>
              <div>
                <div className="small muted" style={{ marginBottom: 4 }}>Error Indicators ({ctx.error_indicators?.length ?? 0})</div>
                {ctx.error_indicators?.length ? ctx.error_indicators.map((e: string, i: number) => <div key={i} className="tag tag-bad" style={{ marginRight: 4, marginBottom: 4 }}>{e}</div>) : <span className="small muted">None visible</span>}
              </div>
              <div>
                <div className="small muted" style={{ marginBottom: 4 }}>Loading Indicators ({ctx.loading_indicators?.length ?? 0})</div>
                {ctx.loading_indicators?.length ? ctx.loading_indicators.map((e: string, i: number) => <div key={i} className="tag tag-warn" style={{ marginRight: 4, marginBottom: 4 }}>{e}</div>) : <span className="small muted">None visible</span>}
              </div>
            </div>
            <div>
              <div className="small muted" style={{ marginBottom: 4 }}>Visible Child Controls ({ctx.visible_controls?.length ?? 0})</div>
              <div style={{ maxHeight: 200, overflowY: "auto", fontSize: 12 }}>
                {(ctx.visible_controls || []).slice(0, 20).map((c: any, i: number) => (
                  <div key={i} className="row between" style={{ padding: "4px 0", borderBottom: "1px solid var(--border)" }}>
                    <span>{c.text || "(unnamed)"}</span>
                    <span className="muted mono">{c.class_name}</span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        ) : (
          <div className="small muted">Loading live desktop context…</div>
        )}
      </div>
    </div>
  );
}

/* ============================================================================
   Desktop Connection / Companion Pairing View
   ============================================================================ */
export function DesktopConnectionView({ toast }: { toast: (m: string) => void }) {
  const [st, setSt] = useState<any>(null);

  const load = useCallback(async () => {
    try {
      setSt(await apiFetch("/api/v1/companion/status"));
    } catch (e: any) {
      toast(e.message);
    }
  }, [toast]);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <div className="stack">
      <div className="card">
        <div className="row between" style={{ marginBottom: 12 }}>
          <div className="row" style={{ gap: 8 }}>
            <PlugZap size={16} />
            <strong>Windows Desktop Companion Status</strong>
          </div>
          <button className="btn btn-sm" onClick={load}>
            <RefreshCw size={13} /> Refresh Status
          </button>
        </div>
        {st && (
          <div className="grid-2">
            <div className="stack">
              <div className="row between"><span className="muted small">Desktop Session</span><span className={st.interactive_desktop ? "tag tag-ok" : "tag tag-warn"}>{st.desktop_name}</span></div>
              <div className="row between"><span className="muted small">Platform</span><span className="mono small">{st.platform}</span></div>
              <div className="row between"><span className="muted small">Standalone Companion URL</span><span className="mono small">{st.standalone_url}</span></div>
              <div className="row between"><span className="muted small">Token Configured</span><span className={st.token_configured ? "tag tag-ok" : "tag tag-bad"}>{st.token_configured ? "YES" : "NO"}</span></div>
              <div className="row between"><span className="muted small">Emergency Stop</span><span className={st.estop?.active ? "tag tag-bad" : "tag tag-ok"}>{st.estop?.active ? "ENGAGED" : "CLEAR"}</span></div>
              <div className="row between"><span className="muted small">Electron Bridge</span><span className={window.orchestraDesktop?.isElectron ? "tag tag-ok" : "tag tag-info"}>{window.orchestraDesktop?.isElectron ? "ACTIVE" : "WEB MODE"}</span></div>
            </div>
            <div className="stack">
              <strong className="small">Capabilities Detected</strong>
              {Object.entries(st.capabilities || {}).map(([k, v]) => (
                <div key={k} className="row between" style={{ fontSize: 12 }}>
                  <span className="mono muted">{k}</span>
                  <span className={v ? "tag tag-ok" : "tag tag-warn"}>{v ? "READY" : "MISSING"}</span>
                </div>
              ))}
            </div>
          </div>
        )}
        {st && !st.interactive_desktop && (
          <div style={{ marginTop: 12, padding: 10, borderRadius: 8, background: "rgba(245,158,11,0.12)", border: "1px solid rgba(245,158,11,0.35)", fontSize: 13 }}>
            Backend is currently on isolated desktop <code>{st.desktop_name}</code>. Double-click <code>START-ORCHESTRA.bat</code> to launch directly on your visible <code>WinSta0\Default</code> screen.
          </div>
        )}
      </div>
      {st?.monitors?.length > 0 && (
        <div className="card">
          <strong style={{ display: "block", marginBottom: 8 }}>Connected Displays ({st.monitors.length})</strong>
          {st.monitors.map((m: any) => (
            <div key={m.index} className="row between" style={{ padding: "6px 0", borderBottom: "1px solid var(--border)", fontSize: 13 }}>
              <span>Display {m.index + 1} · {m.device} {m.is_primary && <span className="tag tag-ok">PRIMARY</span>}</span>
              <span className="mono muted">{m.bounds.width}×{m.bounds.height} @ ({m.bounds.left},{m.bounds.top})</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/* ============================================================================
   Visual Overlay / Annotation Settings View
   ============================================================================ */
export function OverlaySettingsView({ toast }: { toast: (m: string) => void }) {
  const [cfg, setCfg] = useState<any>({ enabled: true, default_color: "#38bdf8", default_ttl_seconds: 6, opacity: 0.92, stroke_width: 3 });
  const [items, setItems] = useState<any[]>([]);
  const [ctrlName, setCtrlName] = useState("Save");

  const load = useCallback(async () => {
    try {
      const r = await apiFetch("/api/v1/desktop/overlays");
      setCfg(r.config);
      setItems(r.items || []);
    } catch {
      /* ignore */
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const updateCfg = async (patch: Record<string, any>) => {
    try {
      const next = await apiFetch("/api/v1/desktop/overlays/config", { method: "PATCH", body: JSON.stringify(patch) });
      setCfg(next);
      toast("Overlay settings saved.");
    } catch (e: any) {
      toast(e.message);
    }
  };

  const addTest = async (type: string) => {
    try {
      await apiFetch("/api/v1/desktop/overlays", {
        method: "POST",
        body: JSON.stringify({
          overlay_type: type,
          x: 240,
          y: 180,
          width: 180,
          height: 54,
          to_x: 420,
          to_y: 260,
          label: `Test ${type} annotation`,
          color: cfg.default_color,
        }),
      });
      await load();
      toast(`Placed ${type} overlay.`);
    } catch (e: any) {
      toast(e.message);
    }
  };

  const highlightReal = async () => {
    try {
      const r = await apiFetch("/api/v1/desktop/overlays/highlight-control", {
        method: "POST",
        body: JSON.stringify({ label: ctrlName }),
      });
      toast(r.found ? `Highlighted '${r.control.text}'` : r.message);
      await load();
    } catch (e: any) {
      toast(e.message);
    }
  };

  const clearAll = async () => {
    await apiFetch("/api/v1/desktop/overlays", { method: "DELETE" });
    await load();
    toast("Cleared all overlays.");
  };

  return (
    <div className="stack">
      <div className="card stack">
        <div className="row between">
          <div className="row" style={{ gap: 8 }}><Eye size={16} /><strong>Transparent Visual Overlay Settings</strong></div>
          <label className="row small" style={{ gap: 6 }}>
            <input type="checkbox" checked={!!cfg.enabled} onChange={(e) => updateCfg({ enabled: e.target.checked })} />
            Overlays Enabled
          </label>
        </div>
        <div className="grid-2">
          <label className="small muted">Accent Color
            <input className="input" type="color" value={cfg.default_color || "#38bdf8"} onChange={(e) => updateCfg({ default_color: e.target.value })} />
          </label>
          <label className="small muted">Auto-Clear TTL ({cfg.default_ttl_seconds}s)
            <input type="range" min={2} max={30} value={cfg.default_ttl_seconds || 6} onChange={(e) => setCfg({ ...cfg, default_ttl_seconds: Number(e.target.value) })} onMouseUp={() => updateCfg({ default_ttl_seconds: cfg.default_ttl_seconds })} style={{ width: "100%" }} />
          </label>
          <label className="small muted">Opacity ({Math.round((cfg.opacity || 0.92) * 100)}%)
            <input type="range" min={0.2} max={1} step={0.05} value={cfg.opacity || 0.92} onChange={(e) => setCfg({ ...cfg, opacity: Number(e.target.value) })} onMouseUp={() => updateCfg({ opacity: cfg.opacity })} style={{ width: "100%" }} />
          </label>
          <label className="small muted">Stroke Width ({cfg.stroke_width || 3}px)
            <input type="range" min={1} max={8} value={cfg.stroke_width || 3} onChange={(e) => setCfg({ ...cfg, stroke_width: Number(e.target.value) })} onMouseUp={() => updateCfg({ stroke_width: cfg.stroke_width })} style={{ width: "100%" }} />
          </label>
        </div>
        <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
          <button className="btn btn-sm" onClick={() => addTest("circle")}>Test Circle</button>
          <button className="btn btn-sm" onClick={() => addTest("highlight")}>Test Highlight</button>
          <button className="btn btn-sm" onClick={() => addTest("arrow")}>Test Arrow</button>
          <button className="btn btn-sm" onClick={clearAll}><Trash2 size={13} /> Clear All</button>
        </div>
        <div className="row" style={{ gap: 6 }}>
          <input className="input" style={{ flex: 1 }} value={ctrlName} onChange={(e) => setCtrlName(e.target.value)} placeholder="Highlight real control by name (e.g. Save)" />
          <button className="btn btn-primary btn-sm" onClick={highlightReal}>Locate & Highlight</button>
        </div>
        <div className="small muted">Active Annotations: {items.length}</div>
      </div>
    </div>
  );
}

/* ============================================================================
   Generated Files / Artifacts View
   ============================================================================ */
export function GeneratedFilesView({ toast }: { toast: (m: string) => void }) {
  const [files, setFiles] = useState<any[]>([]);
  const load = useCallback(async () => {
    try {
      setFiles(await apiFetch<any[]>("/api/v1/artifacts"));
    } catch (e: any) {
      toast(e.message);
    }
  }, [toast]);
  useEffect(() => {
    load();
  }, [load]);

  return (
    <div className="card">
      <div className="row between" style={{ marginBottom: 12 }}>
        <div className="row" style={{ gap: 8 }}><FileSpreadsheet size={16} /><strong>Generated Files & Verified Outputs ({files.length})</strong></div>
        <button className="btn btn-sm" onClick={load}><RefreshCw size={13} /> Refresh</button>
      </div>
      {files.length === 0 ? (
        <div className="small muted">No generated artifacts yet. Run a CSV-to-Excel/Word workflow to produce verified files.</div>
      ) : (
        <div className="stack">
          {files.map((f) => (
            <div key={f.id} className="row between" style={{ padding: 10, borderRadius: 8, border: "1px solid var(--border)", flexWrap: "wrap", gap: 8 }}>
              <div>
                <div style={{ fontWeight: 600, fontSize: 13 }}>{f.file_name}</div>
                <div className="small muted mono">{f.file_path}</div>
                <div className="small muted">{Math.round((f.size_bytes || 0) / 1024)} KB · SHA-256: {String(f.sha256_hash || "").slice(0, 16)}…</div>
              </div>
              <div className="row" style={{ gap: 8 }}>
                <span className={f.validation_status === "VERIFIED" ? "tag tag-ok" : "tag tag-info"}>{f.validation_status}</span>
                <button className="btn btn-primary btn-sm" onClick={() => downloadAuthenticatedFile(`/api/v1/artifacts/${f.id}/download`, f.file_name).catch((e) => toast(e.message))}>
                  <Download size={13} /> Download
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/* ============================================================================
   Privacy Panel (embedded in Permissions & Security)
   ============================================================================ */
export function PrivacyPanel({ toast }: { toast: (m: string) => void }) {
  const [priv, setPriv] = useState<any>({
    observation_enabled: true,
    retain_transcripts: true,
    retain_screenshots: true,
    memory_enabled: true,
    retain_voice_history: true,
  });

  useEffect(() => {
    apiFetch("/api/v1/privacy").then(setPriv).catch(() => {});
  }, []);

  const toggle = async (key: string) => {
    const next = { ...priv, [key]: !priv[key] };
    setPriv(next);
    try {
      await apiFetch("/api/v1/privacy", { method: "PATCH", body: JSON.stringify({ [key]: next[key] }) });
      toast(`Privacy setting '${key}' updated.`);
    } catch (e: any) {
      toast(e.message);
    }
  };

  const rows = [
    ["observation_enabled", "Enable Live Desktop Observation (gates screen capture & WS stream)"],
    ["retain_screenshots", "Retain Screenshots & Diagnostic Frames on Disk"],
    ["retain_transcripts", "Retain Task & Conversation Transcripts"],
    ["memory_enabled", "Enable Persistent Cross-Session Memory"],
    ["retain_voice_history", "Retain Voice Interaction History"],
  ];

  return (
    <div className="card stack">
      <div className="row" style={{ gap: 8 }}><Shield size={16} /><strong>Privacy & Data Retention Controls</strong></div>
      {rows.map(([k, label]) => (
        <label key={k} className="row between" style={{ fontSize: 13, padding: "4px 0", borderBottom: "1px solid var(--border)" }}>
          <span>{label}</span>
          <input type="checkbox" checked={!!priv[k]} onChange={() => toggle(k)} />
        </label>
      ))}
    </div>
  );
}

/* ============================================================================
   AI Model & Provider Settings View
   ============================================================================ */
export function ProvidersView() {
  const [data, setData] = useState<any>(null);
  useEffect(() => {
    apiFetch("/api/v1/providers/status").then(setData).catch(() => {});
  }, []);

  return (
    <div className="card stack">
      <div className="row between">
        <div className="row" style={{ gap: 8 }}><Layers size={16} /><strong>AI Model & Provider Configuration</strong></div>
        {data && <span className={data.active_configured ? "tag tag-ok" : "tag tag-warn"}>Active: {data.active_provider} ({data.active_configured ? "CONFIGURED" : "NO KEY"})</span>}
      </div>
      {data?.providers?.map((p: any) => (
        <div key={p.id} className="row between" style={{ padding: 10, borderRadius: 8, border: "1px solid var(--border)" }}>
          <div>
            <div style={{ fontWeight: 600, fontSize: 13 }}>{p.name}</div>
            <div className="small muted">Model: {p.model || "(default)"} · Vision: {p.supports_vision ? "Yes" : "No"} · Streaming: {p.supports_streaming ? "Yes" : "No"}</div>
          </div>
          <span className={p.configured ? "tag tag-ok" : "tag tag-warn"}>{p.configured ? "KEY SET" : "MISSING KEY"}</span>
        </div>
      ))}
      <div className="small muted">{data?.note} SMTP Configured: <strong>{data?.smtp_configured ? "YES" : "NO (email.send blocked until SMTP configured)"}</strong></div>
    </div>
  );
}

/* ============================================================================
   Voice Settings View
   ============================================================================ */
export function VoiceSettingsView({
  handsFree,
  speakReplies,
  onToggleHandsFree,
  onToggleSpeak,
  toast,
}: {
  handsFree: boolean;
  speakReplies: boolean;
  onToggleHandsFree: () => void;
  onToggleSpeak: () => void;
  toast: (m: string) => void;
}) {
  const [voices, setVoices] = useState<SpeechSynthesisVoice[]>([]);
  const [rate, setRate] = useState(1.05);
  useEffect(() => {
    if ("speechSynthesis" in window) {
      setVoices(window.speechSynthesis.getVoices());
    }
  }, []);
  return (
    <div className="card stack">
      <div className="row" style={{ gap: 8 }}><Volume2 size={16} /><strong>Voice & Audio Settings</strong></div>
      <label className="row between" style={{ fontSize: 13 }}>
        <span>Continuous Hands-Free Mode</span>
        <input type="checkbox" checked={handsFree} onChange={onToggleHandsFree} />
      </label>
      <label className="row between" style={{ fontSize: 13 }}>
        <span>Spoken TTS Replies</span>
        <input type="checkbox" checked={speakReplies} onChange={onToggleSpeak} />
      </label>
      <label className="small muted">Speech Rate: {rate.toFixed(2)}×
        <input type="range" min={0.7} max={1.5} step={0.05} value={rate} style={{ width: "100%" }} onChange={(e) => setRate(Number(e.target.value))} />
      </label>
      <button className="btn btn-sm" onClick={() => {
        if ("speechSynthesis" in window) {
          const u = new SpeechSynthesisUtterance("Orchestra AI voice output is working.");
          u.rate = rate;
          window.speechSynthesis.speak(u);
        } else {
          toast("Speech synthesis not supported in this browser.");
        }
      }}>Test Voice Output</button>
      <div className="small muted">Detected OS Voices: {voices.length}</div>
    </div>
  );
}

/* ============================================================================
   Keyboard Shortcuts View
   ============================================================================ */
export function ShortcutsView({ toast }: { toast: (m: string) => void }) {
  const [toggleFloating, setToggleFloating] = useState("CommandOrControl+Shift+Space");
  const [emergencyStop, setEmergencyStop] = useState("CommandOrControl+Shift+Escape");
  const [status, setStatus] = useState<string>("");

  const apply = async () => {
    if (window.orchestraDesktop?.updateShortcuts) {
      const res = await window.orchestraDesktop.updateShortcuts({ toggleFloating, emergencyStop });
      setStatus(JSON.stringify(res.status));
      toast("Global Electron shortcuts updated.");
    } else {
      await apiFetch("/api/v1/settings", {
        method: "PATCH",
        body: JSON.stringify({ key: "shortcuts", value: { toggleFloating, emergencyStop }, category: "shortcuts" }),
      });
      toast("Shortcut preferences saved (global registration requires Electron desktop app).");
    }
  };

  return (
    <div className="card stack">
      <div className="row" style={{ gap: 8 }}><Keyboard size={16} /><strong>Global Keyboard Shortcuts</strong></div>
      <label className="small muted">Toggle Floating Assistant
        <input className="input" value={toggleFloating} onChange={(e) => setToggleFloating(e.target.value)} />
      </label>
      <label className="small muted">Emergency Stop (E-STOP)
        <input className="input" value={emergencyStop} onChange={(e) => setEmergencyStop(e.target.value)} />
      </label>
      <button className="btn btn-primary btn-sm" onClick={apply}>Save & Register Shortcuts</button>
      {status && <div className="small mono muted">{status}</div>}
      <div className="small muted">In web mode, press <code>Ctrl+Shift+Escape</code> anytime inside the app to trigger Emergency Stop immediately.</div>
    </div>
  );
}

/* ============================================================================
   Appearance Settings View
   ============================================================================ */
export function AppearanceView({ theme, onToggleTheme }: { theme: "dark" | "light"; onToggleTheme: () => void }) {
  return (
    <div className="card stack">
      <div className="row" style={{ gap: 8 }}><Sliders size={16} /><strong>Appearance Settings</strong></div>
      <div className="row between">
        <div>
          <div style={{ fontWeight: 600, fontSize: 13 }}>Color Theme</div>
          <div className="small muted">Currently using {theme} mode (enterprise dark default)</div>
        </div>
        <button className="btn btn-primary btn-sm" onClick={onToggleTheme}>
          Switch to {theme === "dark" ? "Light" : "Dark"} Mode
        </button>
      </div>
      {window.orchestraDesktop?.toggleFloating && (
        <button className="btn btn-sm" onClick={() => window.orchestraDesktop?.toggleFloating?.(false)}>
          Open Always-On-Top Floating Assistant
        </button>
      )}
    </div>
  );
}

/* ============================================================================
   Notifications Dedicated View
   ============================================================================ */
export function NotificationsView({
  notifications,
  onMarkAllRead,
}: {
  notifications: any[];
  onMarkAllRead: () => void;
}) {
  return (
    <div className="card stack">
      <div className="row between">
        <div className="row" style={{ gap: 8 }}><Bell size={16} /><strong>Notifications ({notifications.length})</strong></div>
        <button className="btn btn-sm" onClick={onMarkAllRead}><CheckCircle2 size={13} /> Mark All Read</button>
      </div>
      {notifications.length === 0 ? (
        <div className="small muted">All caught up — no notifications yet.</div>
      ) : (
        notifications.map((n) => (
          <div key={n.id} style={{ padding: 10, borderRadius: 8, border: "1px solid var(--border)", opacity: n.is_read ? 0.65 : 1 }}>
            <div className="row between">
              <strong style={{ fontSize: 13 }}>{n.title}</strong>
              <span className="tag tag-info">{n.severity}</span>
            </div>
            <div className="small muted">{n.message}</div>
          </div>
        ))
      )}
    </div>
  );
}

/* ============================================================================
   Floating Always-On-Top Assistant Mode (#floating route in Electron)
   ============================================================================ */
export function FloatingAssistantApp() {
  const [expanded, setExpanded] = useState(false);
  const [input, setInput] = useState("");
  const [status, setStatus] = useState("IDLE");
  const [reply, setReply] = useState("Ready. Speak or type any Windows task.");

  const run = async () => {
    const cmd = input.trim();
    if (!cmd) return;
    setInput("");
    setStatus("EXECUTING");
    try {
      const res = await apiFetch("/api/v1/skydive/execute", { method: "POST", body: JSON.stringify({ command: cmd }) });
      setReply(res.spoken_reply || res.message || "Done.");
      setStatus("IDLE");
    } catch (e: any) {
      setReply(e.message);
      setStatus("ERROR");
    }
  };

  const estop = async () => {
    await apiFetch("/api/v1/desktop/emergency-stop", { method: "POST", body: JSON.stringify({ reason: "Floating panel E-STOP" }) }).catch(() => {});
    setStatus("PAUSED");
    setReply("Emergency Stop engaged.");
  };

  return (
    <div style={{ height: "100vh", background: "#0c111d", color: "#f1f5f9", padding: 12, display: "flex", flexDirection: "column", gap: 8, border: "1px solid rgba(56,189,248,0.35)" }}>
      <div className="row between" style={{ WebkitAppRegion: "drag" } as any}>
        <div className="row" style={{ gap: 6 }}>
          <Sparkles size={14} color="#38bdf8" />
          <strong style={{ fontSize: 12 }}>ORCHESTRA</strong>
          <span className={status === "EXECUTING" ? "tag tag-warn" : status === "ERROR" ? "tag tag-bad" : "tag tag-ok"}>{status}</span>
        </div>
        <div className="row" style={{ gap: 4, WebkitAppRegion: "no-drag" } as any}>
          <button className="btn btn-sm" onClick={() => { const n = !expanded; setExpanded(n); window.orchestraDesktop?.toggleFloating?.(n); }}>
            {expanded ? "Compact" : "Expand"}
          </button>
          <button className="btn btn-sm" onClick={() => window.orchestraDesktop?.hideFloating?.()}>
            <X size={12} />
          </button>
        </div>
      </div>
      <div className="small" style={{ flex: 1, overflowY: "auto", color: "#cbd5e1" }}>{reply}</div>
      <div className="row" style={{ gap: 6 }}>
        <input className="input" style={{ flex: 1 }} value={input} onChange={(e) => setInput(e.target.value)} onKeyDown={(e) => e.key === "Enter" && run()} placeholder="Tell ORCHESTRA what to do..." />
        <button className="btn btn-primary btn-sm" onClick={run}><Send size={13} /></button>
        <button className="btn btn-danger btn-sm" onClick={estop} title="Emergency Stop"><OctagonAlert size={13} /></button>
      </div>
    </div>
  );
}
