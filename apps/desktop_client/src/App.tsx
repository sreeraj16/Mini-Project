import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowUp,
  Bell,
  ChevronDown,
  ChevronRight,
  Clock,
  Download,
  Home,
  Link2,
  ListChecks,
  Mic,
  MicOff,
  Monitor,
  PanelTop,
  SlidersHorizontal,
  X,
} from "lucide-react";
import {
  apiFetch,
  connectEventStream,
  fetchAuthenticatedImageUrl,
  getApiBase,
  getToken,
  registerAuthExpiredHandler,
  setApiBase,
  setTokens,
  User,
} from "./api";
import { ActivityView } from "./components/ActivityView";
import { ConnectionsView } from "./components/ConnectionsView";
import { DesktopView } from "./components/DesktopView";
import { FloatingBar } from "./components/FloatingBar";
import { playChime } from "./components/JiwaAudio";
import { JiwaLogo, ToggleSwitch, WaveformIcon } from "./components/JiwaIcons";
import { FloatingAssistantApp } from "./components/OperatorViews";
import { SettingsView } from "./components/SettingsView";
import { TasksView } from "./components/TasksView";
import { VoiceView } from "./components/VoiceView";
import {
  ActivityEvent,
  ApprovalMode,
  approvalLabel,
  ChatTurn,
  ConnectionStatus,
  DEFAULT_JIWA_PREFS,
  JiwaAccess,
  JiwaPrefs,
  JiwaView,
  ThemePref,
  VoiceFSMState,
} from "./types";

const PREFS_STORAGE_KEY = "orchestra_jiwa_prefs_v2";

function loadLocalPrefs(): JiwaPrefs {
  try {
    const raw = localStorage.getItem(PREFS_STORAGE_KEY);
    if (!raw) return DEFAULT_JIWA_PREFS;
    const parsed = JSON.parse(raw);
    return {
      ...DEFAULT_JIWA_PREFS,
      ...parsed,
      access: { ...DEFAULT_JIWA_PREFS.access, ...(parsed.access || {}) },
    };
  } catch {
    return DEFAULT_JIWA_PREFS;
  }
}

function nowTimeStr(): string {
  return new Date().toTimeString().slice(0, 8);
}

export default function App() {
  // Auth
  const [user, setUser] = useState<User | null>(null);
  const [authMode, setAuthMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [authErr, setAuthErr] = useState("");
  const [showBackendCfg, setShowBackendCfg] = useState(false);
  const [backendUrlInput, setBackendUrlInput] = useState(() => getApiBase());

  // Navigation & UI chrome
  const [view, setView] = useState<JiwaView>("home");
  const [floatingExpanded, setFloatingExpanded] = useState(false);
  const [modeMenuOpen, setModeMenuOpen] = useState(false);
  const [toast, setToast] = useState("");
  const [inlineAction, setInlineAction] = useState<null | "note" | "video">(null);
  const [noteDraft, setNoteDraft] = useState("");
  const [videoQuery, setVideoQuery] = useState("");
  const [pendingConfirm, setPendingConfirm] = useState<string | null>(null);
  const [expandedTraces, setExpandedTraces] = useState<Record<string, boolean>>({});

  // Preferences & Connections
  const [prefs, setPrefs] = useState<JiwaPrefs>(loadLocalPrefs);
  const [connection, setConnection] = useState<ConnectionStatus | null>(null);
  const [freefallMode, setFreefallMode] = useState<string>("drive");
  const [activeApp, setActiveApp] = useState<string | null>(null);
  const [wsLive, setWsLive] = useState(false);

  // Command execution & multi-turn history
  const [cmdInput, setCmdInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [voiceFsm, setVoiceFsm] = useState<VoiceFSMState>("IDLE");
  const [voiceDiags, setVoiceDiags] = useState<any[]>([]);

  // Voice & Wake Word ("Hey Orchestra" / "Hey Jiwa")
  const [micMode, setMicMode] = useState<"off" | "wake_standby" | "active">("off");
  const [interimText, setInterimText] = useState("");
  const recRef = useRef<any>(null);
  const desiredModeRef = useRef<"off" | "wake_standby" | "active">("off");
  const isListeningRef = useRef(false);
  const isSpeakingRef = useRef(false);
  const awakeUntilRef = useRef<number>(0);
  const lastEscRef = useRef<number>(0);
  const prefsRef = useRef<JiwaPrefs>(prefs);
  const runCommandRef = useRef<(cmd: string, fromVoice?: boolean) => void>(() => {});
  const modeMenuRef = useRef<HTMLDivElement | null>(null);
  const homeInputRef = useRef<HTMLInputElement | null>(null);

  // Backend Data (ALL Orchestra AI entities)
  const [activityEvents, setActivityEvents] = useState<ActivityEvent[]>([]);
  const [summary, setSummary] = useState<any>(null);
  const [workflows, setWorkflows] = useState<any[]>([]);
  const [approvals, setApprovals] = useState<any[]>([]);
  const [artifacts, setArtifacts] = useState<any[]>([]);
  const [agents, setAgents] = useState<any[]>([]);
  const [agentExecs, setAgentExecs] = useState<any[]>([]);
  const [tools, setTools] = useState<any[]>([]);
  const [toolExecs, setToolExecs] = useState<any[]>([]);
  const [memory, setMemory] = useState<any[]>([]);
  const [audit, setAudit] = useState<any[]>([]);
  const [arch, setArch] = useState<any>(null);
  const [appPerms, setAppPerms] = useState<any[]>([]);
  const [notifications, setNotifications] = useState<any[]>([]);
  const [settingsList, setSettingsList] = useState<any[]>([]);
  const [ragDocs, setRagDocs] = useState<{ total_documents: number; total_chunks: number; documents: any[] }>({
    total_documents: 0,
    total_chunks: 0,
    documents: [],
  });
  const [scopes, setScopes] = useState<any[]>([]);
  const [desktopStatus, setDesktopStatus] = useState<any>(null);

  useEffect(() => {
    prefsRef.current = prefs;
    try {
      localStorage.setItem(PREFS_STORAGE_KEY, JSON.stringify(prefs));
    } catch {
      /* ignore */
    }
  }, [prefs]);

  useEffect(() => {
    const apply = () => {
      if (prefs.theme === "light") document.documentElement.className = "light";
      else if (prefs.theme === "dark") document.documentElement.className = "dark";
      else {
        const prefersDark = window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? true;
        document.documentElement.className = prefersDark ? "dark" : "light";
      }
    };
    apply();
    if (prefs.theme === "auto" && window.matchMedia) {
      const mq = window.matchMedia("(prefers-color-scheme: dark)");
      mq.addEventListener?.("change", apply);
      return () => mq.removeEventListener?.("change", apply);
    }
  }, [prefs.theme]);

  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      if (modeMenuOpen && modeMenuRef.current && !modeMenuRef.current.contains(e.target as Node)) {
        setModeMenuOpen(false);
      }
    };
    window.addEventListener("mousedown", onDown);
    return () => window.removeEventListener("mousedown", onDown);
  }, [modeMenuOpen]);

  const notify = useCallback((msg: string) => {
    setToast(msg);
    setTimeout(() => setToast((t) => (t === msg ? "" : t)), 3600);
  }, []);

  const logActivity = useCallback(
    (message: string, tone: "accent" | "muted" | "default" = "default", detail = "") => {
      const ev: ActivityEvent = {
        id: `loc_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
        message,
        detail,
        tone,
        timestamp: new Date().toISOString(),
        time: nowTimeStr(),
      };
      setActivityEvents((prev) => [ev, ...prev].slice(0, 120));
      if (getToken()) {
        apiFetch("/api/v1/activity/log", {
          method: "POST",
          body: JSON.stringify({ message, tone, detail }),
        }).catch(() => {});
      }
    },
    []
  );

  useEffect(() => {
    registerAuthExpiredHandler(() => {
      setUser(null);
      setAuthErr("Session expired — please sign in again.");
    });
  }, []);

  const refreshConnection = useCallback(async () => {
    if (!getToken()) return;
    try {
      const st = await apiFetch<ConnectionStatus>("/api/v1/connections/status");
      setConnection(st);
    } catch {
      /* ignore */
    }
  }, []);

  const refreshAll = useCallback(async () => {
    if (!getToken()) return;
    const reqs = await Promise.allSettled([
      apiFetch<ConnectionStatus>("/api/v1/connections/status"),
      apiFetch<JiwaPrefs>("/api/v1/jiwa/preferences"),
      apiFetch<ActivityEvent[]>("/api/v1/activity?limit=60"),
      apiFetch<any>("/api/v1/analytics/summary"),
      apiFetch<any[]>("/api/v1/workflows"),
      apiFetch<any[]>("/api/v1/approvals"),
      apiFetch<any[]>("/api/v1/artifacts"),
      apiFetch<any[]>("/api/v1/agents"),
      apiFetch<any[]>("/api/v1/agent-executions"),
      apiFetch<any[]>("/api/v1/tools"),
      apiFetch<any[]>("/api/v1/tools/executions"),
      apiFetch<any[]>("/api/v1/memory"),
      apiFetch<any[]>("/api/v1/audit/events?limit=120"),
      apiFetch<any>("/api/v1/system/architecture"),
      apiFetch<any[]>("/api/v1/security/app-permissions"),
      apiFetch<any[]>("/api/v1/notifications"),
      apiFetch<any[]>("/api/v1/settings"),
      apiFetch<any>("/api/v1/rag/documents"),
      apiFetch<any[]>("/api/v1/security/folder-scopes"),
      apiFetch<any>("/api/v1/desktop/status"),
      apiFetch<any>("/api/v1/freefall/status"),
      apiFetch<any>("/api/v1/skydive/session"),
    ]);
    const val = <T,>(i: number, fb: T): T =>
      reqs[i].status === "fulfilled" ? ((reqs[i] as PromiseFulfilledResult<T>).value ?? fb) : fb;

    const conn = val<ConnectionStatus | null>(0, null);
    if (conn) setConnection(conn);
    const serverPrefs = val<JiwaPrefs | null>(1, null);
    if (serverPrefs) {
      setPrefs((prev) => ({
        ...prev,
        ...serverPrefs,
        access: { ...prev.access, ...(serverPrefs.access || {}) },
      }));
    }
    const acts = val<ActivityEvent[]>(2, []);
    if (acts.length > 0) setActivityEvents(acts);
    setSummary(val(3, null));
    setWorkflows(val(4, []));
    setApprovals(val(5, []));
    setArtifacts(val(6, []));
    setAgents(val(7, []));
    setAgentExecs(val(8, []));
    setTools(val(9, []));
    setToolExecs(val(10, []));
    setMemory(val(11, []));
    setAudit(val(12, []));
    setArch(val(13, null));
    setAppPerms(val(14, []));
    setNotifications(val(15, []));
    setSettingsList(val(16, []));
    setRagDocs(val(17, { total_documents: 0, total_chunks: 0, documents: [] }));
    setScopes(val(18, []));
    setDesktopStatus(val(19, null));
    const ff = val<any>(20, null);
    if (ff?.mode) setFreefallMode(ff.mode);
    const sess = val<any>(21, null);
    if (sess?.last_active_app !== undefined) setActiveApp(sess.last_active_app || null);
  }, []);

  useEffect(() => {
    if (getToken()) {
      apiFetch<User>("/api/v1/auth/me")
        .then((u) => {
          setUser(u);
          void refreshAll();
        })
        .catch(() => setTokens(null));
    }
  }, [refreshAll]);

  useEffect(() => {
    if (!user) return;
    const ws = connectEventStream((evt) => {
      if (evt.event_type === "system.connected") setWsLive(true);
      else void refreshAll();
    });
    return () => {
      ws?.close();
      setWsLive(false);
    };
  }, [user, refreshAll]);

  const updatePrefs = useCallback(
    (patch: Partial<JiwaPrefs> & { access?: Partial<JiwaAccess> }) => {
      setPrefs((prev) => ({
        ...prev,
        ...patch,
        access: patch.access ? { ...prev.access, ...patch.access } : prev.access,
      }));
      if (patch.floating_bar_enabled === false) setFloatingExpanded(false);
      if (patch.open_at_login !== undefined) {
        window.orchestraDesktop?.setLoginItem?.(patch.open_at_login).catch(() => {});
      }
      if (patch.approval_mode) {
        apiFetch("/api/v1/connections/configure", {
          method: "POST",
          body: JSON.stringify({
            provider: connection?.provider || "none",
            approval_mode: patch.approval_mode,
          }),
        })
          .then(() => void refreshConnection())
          .catch(() => {});
      }
      if (patch.shortcut) {
        const accel = patch.shortcut.replace(/\s+/g, "+").replace("Ctrl", "CommandOrControl");
        window.orchestraDesktop?.updateShortcuts?.({ toggleFloating: accel }).catch(() => {});
      }
      if (getToken()) {
        apiFetch("/api/v1/jiwa/preferences", {
          method: "PATCH",
          body: JSON.stringify(patch),
        }).catch(() => {});
      }
    },
    [connection?.provider, refreshConnection]
  );

  const stopVoice = useCallback(
    (logMsg?: string) => {
      desiredModeRef.current = "off";
      isListeningRef.current = false;
      try {
        recRef.current?.stop();
      } catch {
        /* ignore */
      }
      setMicMode("off");
      setVoiceFsm("IDLE");
      setInterimText("");
      if (prefsRef.current.play_chime) playChime("stop");
      if (logMsg) logActivity(logMsg, "muted");
    },
    [logActivity]
  );

  const startRecognizer = useCallback(
    (mode: "wake_standby" | "active") => {
      if (!prefsRef.current.access.microphone) {
        notify("Microphone permission is turned off in Access settings.");
        return;
      }
      const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!SR) {
        notify("Voice recognition requires Chrome, Edge, or Electron.");
        return;
      }
      if (isSpeakingRef.current) return;

      desiredModeRef.current = mode;
      setMicMode(mode);
      setVoiceFsm(mode === "active" ? "LISTENING" : "IDLE");
      if (mode === "active") awakeUntilRef.current = Date.now() + 30000;
      if (isListeningRef.current) return;

      try {
        recRef.current?.abort?.();
      } catch {
        /* ignore */
      }

      const rec = new SR();
      rec.lang = prefsRef.current.stt_lang || "en-US";
      rec.interimResults = true;
      rec.continuous = true;

      rec.onstart = () => {
        isListeningRef.current = true;
        if (desiredModeRef.current === "wake_standby") setInterimText("");
      };

      rec.onerror = (ev: any) => {
        if (ev.error === "not-allowed" || ev.error === "service-not-allowed") {
          desiredModeRef.current = "off";
          isListeningRef.current = false;
          setMicMode("off");
          setVoiceFsm("IDLE");
          setInterimText("");
          notify("Microphone access was blocked by the browser.");
          logActivity("Microphone permission blocked", "muted");
        } else if (ev.error !== "no-speech" && ev.error !== "aborted") {
          isListeningRef.current = false;
        }
      };

      rec.onend = () => {
        isListeningRef.current = false;
        if (desiredModeRef.current !== "off" && !isSpeakingRef.current) {
          setTimeout(() => {
            if (desiredModeRef.current !== "off" && !isSpeakingRef.current) {
              startRecognizer(desiredModeRef.current);
            }
          }, 320);
        }
      };

      rec.onresult = (ev: any) => {
        let interim = "";
        let finalTxt = "";
        for (let i = ev.resultIndex; i < ev.results.length; i++) {
          const piece = ev.results[i][0]?.transcript || "";
          if (ev.results[i].isFinal) finalTxt += piece;
          else interim += piece;
        }

        if (desiredModeRef.current === "active" && interim) {
          setVoiceFsm("TRANSCRIBING");
          setInterimText(interim);
        }

        const chunk = finalTxt.trim();
        if (!chunk) return;
        const low = chunk.toLowerCase().replace(/[.,!?]+$/g, "").trim();

        if (low === "stop" || low === "stop listening" || low === "mic off") {
          stopVoice("Wake listening paused");
          return;
        }
        if (low === "go to sleep" || low === "sleep") {
          if (prefsRef.current.play_chime) playChime("stop");
          desiredModeRef.current = "wake_standby";
          setMicMode("wake_standby");
          setVoiceFsm("IDLE");
          setInterimText("");
          logActivity("Say Hey Orchestra to wake", "accent");
          return;
        }

        // Accepts BOTH "Hey Orchestra" and "Hey Jiwa" / "Hi Jiwa"
        const wakeMatch = low.match(/^(?:hey|hi|ok|okay)\s+(?:orchestra|jiwa|jeeva|jiva)(?:\s*[, ]+(.*))?$/i);
        if (desiredModeRef.current === "wake_standby") {
          if (wakeMatch) {
            if (prefsRef.current.play_chime) playChime("wake");
            const trailing = (wakeMatch[1] || "").trim();
            desiredModeRef.current = "active";
            setMicMode("active");
            setVoiceFsm("LISTENING");
            awakeUntilRef.current = Date.now() + 30000;
            logActivity("Wake word heard — listening", "accent");
            if (trailing) runCommandRef.current(trailing, true);
            else setInterimText("Listening...");
          }
          return;
        }

        if (desiredModeRef.current === "active") {
          awakeUntilRef.current = Date.now() + 30000;
          setInterimText("");
          const stripped = wakeMatch ? (wakeMatch[1] || "").trim() : chunk;
          if (stripped) runCommandRef.current(stripped, true);
        }
      };

      recRef.current = rec;
      try {
        rec.start();
      } catch {
        isListeningRef.current = false;
      }
    },
    [logActivity, notify, stopVoice]
  );

  useEffect(() => {
    const id = setInterval(() => {
      if (desiredModeRef.current === "active" && prefsRef.current.wake_word_enabled && Date.now() > awakeUntilRef.current) {
        desiredModeRef.current = "wake_standby";
        setMicMode("wake_standby");
        setVoiceFsm("IDLE");
        setInterimText("");
        logActivity("Say Hey Orchestra to wake", "accent");
      }
    }, 2000);
    return () => clearInterval(id);
  }, [logActivity]);

  const speakReply = useCallback(
    (text: string, fromVoice: boolean) => {
      const shouldSpeak = fromVoice ? prefsRef.current.play_gemini_voice_replies : prefsRef.current.speak_typed_replies;
      if (!shouldSpeak || !("speechSynthesis" in window)) return;
      try {
        window.speechSynthesis.cancel();
        isSpeakingRef.current = true;
        try {
          recRef.current?.stop();
        } catch {
          /* ignore */
        }
        const u = new SpeechSynthesisUtterance(text.slice(0, 220));
        const voices = window.speechSynthesis.getVoices();
        const natural = voices.find((v) => /google|natural|aria|jenny|zira/i.test(v.name) && /en/i.test(v.lang));
        if (natural) u.voice = natural;
        const finish = () => {
          if (!isSpeakingRef.current) return;
          isSpeakingRef.current = false;
          if (desiredModeRef.current !== "off") {
            setTimeout(() => startRecognizer(desiredModeRef.current as "wake_standby" | "active"), 260);
          }
        };
        u.onend = finish;
        u.onerror = finish;
        setTimeout(finish, 5000);
        window.speechSynthesis.speak(u);
      } catch {
        isSpeakingRef.current = false;
      }
    },
    [startRecognizer]
  );

  const toggleWakeListening = useCallback(() => {
    if (micMode === "wake_standby" || prefs.wake_word_enabled) {
      updatePrefs({ wake_word_enabled: false });
      stopVoice("Wake listening paused");
      notify("Wake listening paused.");
      return;
    }
    updatePrefs({ wake_word_enabled: true });
    if (prefsRef.current.play_chime) playChime("start");
    logActivity("Starting local speech recognition", "accent");
    logActivity("Say Hey Orchestra to wake", "accent");
    startRecognizer("wake_standby");
    notify('Say "Hey Orchestra" or "Hey Jiwa" to wake.');
  }, [logActivity, micMode, notify, prefs.wake_word_enabled, startRecognizer, stopVoice, updatePrefs]);

  const toggleDirectMic = useCallback(() => {
    if (micMode === "active") {
      if (prefsRef.current.wake_word_enabled) {
        desiredModeRef.current = "wake_standby";
        setMicMode("wake_standby");
        setVoiceFsm("IDLE");
        setInterimText("");
        if (prefsRef.current.play_chime) playChime("stop");
        logActivity("Say Hey Orchestra to wake", "accent");
      } else {
        stopVoice("Mic turned off");
      }
      return;
    }
    if (prefsRef.current.play_chime) playChime("start");
    logActivity("Listening for command", "accent");
    startRecognizer("active");
  }, [logActivity, micMode, startRecognizer, stopVoice]);

  const executeCommandNow = useCallback(
    async (cmd: string, fromVoice = false) => {
      setBusy(true);
      setVoiceFsm("EXECUTING");
      setCmdInput("");
      setInlineAction(null);
      setTurns((prev) => [
        ...prev,
        { id: `u_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`, role: "user", text: cmd, ts: nowTimeStr() },
      ]);
      try {
        const res = await apiFetch<any>("/api/v1/skydive/execute", {
          method: "POST",
          body: JSON.stringify({
            command: cmd,
            folder_scope: scopes[0]?.path || null,
          }),
        });
        setVoiceFsm("VERIFYING");
        let shotUrl: string | null = null;
        const thumbUrl =
          res.verification_thumbnail || (res.mode === "screenshot" && res.data?.url ? res.data.url : null);
        if (thumbUrl) {
          shotUrl = await fetchAuthenticatedImageUrl(thumbUrl).catch(() => null);
        }
        if (res.diagnostics) setVoiceDiags((prev) => [res.diagnostics, ...prev].slice(0, 30));
        if (res.active_app !== undefined) setActiveApp(res.active_app || null);
        const reply = res.spoken_reply || res.message || "Done.";
        const numbered =
          Array.isArray(res.data?.controls)
            ? res.data.controls
            : Array.isArray(res.data?.numbered)
            ? res.data.numbered
            : undefined;
        setTurns((prev) => [
          ...prev,
          {
            id: `a_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
            role: "agent",
            text: reply,
            ts: nowTimeStr(),
            mode: res.mode,
            verified: res.verified,
            duration_ms: res.duration_ms,
            active_app: res.active_app,
            agent_trace: res.agent_trace || [],
            screenshotUrl: shotUrl,
            numberedControls: numbered,
            generation_source: res.generation_source,
            diagnostics: res.diagnostics,
          },
        ]);
        setVoiceFsm("SPOKEN_CONFIRM");
        if (prefsRef.current.play_chime) playChime("done");
        logActivity(cmd, res.verified === false ? "muted" : "accent", res.mode || "");
        speakReply(reply, fromVoice);
        void refreshAll();
      } catch (e: any) {
        setTurns((prev) => [
          ...prev,
          { id: `e_${Date.now()}`, role: "agent", text: e.message || "Could not run command.", ts: nowTimeStr(), verified: false, mode: "error" },
        ]);
        notify(e.message);
      } finally {
        setBusy(false);
        setTimeout(() => setVoiceFsm(desiredModeRef.current === "active" ? "LISTENING" : "IDLE"), 900);
      }
    },
    [logActivity, notify, refreshAll, scopes, speakReply]
  );

  const runCommand = useCallback(
    (raw: string, fromVoice = false) => {
      const cmd = raw.trim();
      if (!cmd) return;
      if (prefsRef.current.approval_mode === "always" && !fromVoice) {
        setPendingConfirm(cmd);
        return;
      }
      if (
        prefsRef.current.approval_mode === "sensitive" &&
        /\b(close|delete|remove|send|email|lock|settings|shutdown|restart)\b/i.test(cmd)
      ) {
        setPendingConfirm(cmd);
        return;
      }
      void executeCommandNow(cmd, fromVoice);
    },
    [executeCommandNow]
  );

  useEffect(() => {
    runCommandRef.current = runCommand;
  }, [runCommand]);

  const handleSetFreefallMode = useCallback(
    async (mode: "dry-run" | "background" | "drive" | "guide") => {
      setFreefallMode(mode);
      try {
        await apiFetch("/api/v1/freefall/mode", {
          method: "PATCH",
          body: JSON.stringify({ mode }),
        });
        notify(`Control mode: ${mode}`);
      } catch (e: any) {
        notify(e.message);
      }
    },
    [notify]
  );

  const handleStopButton = useCallback(async () => {
    const estopActive = Boolean(desktopStatus?.estop?.active);
    if (estopActive) {
      try {
        await apiFetch("/api/v1/desktop/emergency-stop/reset", {
          method: "POST",
          body: JSON.stringify({ reason: "User resumed controls" }),
        });
        logActivity("Desktop controls resumed", "accent");
        notify("Desktop controls resumed.");
        void refreshAll();
      } catch (e: any) {
        notify(e.message);
      }
      return;
    }
    stopVoice("Desktop controls stopped");
    try {
      await apiFetch("/api/v1/desktop/emergency-stop", {
        method: "POST",
        body: JSON.stringify({ reason: "Stop button pressed" }),
      });
      notify("Stopped listening & paused desktop controls.");
      void refreshAll();
    } catch {
      /* ignore */
    }
  }, [desktopStatus?.estop?.active, logActivity, notify, refreshAll, stopVoice]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const sc = prefsRef.current.shortcut;
      const matchCtrlSpace = sc === "Ctrl Space" && e.ctrlKey && !e.shiftKey && !e.altKey && e.code === "Space";
      const matchCtrlShiftSpace = sc === "Ctrl Shift Space" && e.ctrlKey && e.shiftKey && e.code === "Space";
      const matchAltSpace = sc === "Alt Space" && e.altKey && !e.ctrlKey && e.code === "Space";
      if (matchCtrlSpace || matchCtrlShiftSpace || matchAltSpace) {
        e.preventDefault();
        if (!prefsRef.current.floating_bar_enabled) updatePrefs({ floating_bar_enabled: true });
        setFloatingExpanded((prev) => !prev);
        return;
      }
      if (e.key === "Escape") {
        if (floatingExpanded) return setFloatingExpanded(false);
        if (inlineAction) return setInlineAction(null);
        if (modeMenuOpen) return setModeMenuOpen(false);
        const now = Date.now();
        if (now - lastEscRef.current < 900 || micMode !== "off") {
          lastEscRef.current = 0;
          void handleStopButton();
        } else {
          lastEscRef.current = now;
        }
      }
    };
    window.addEventListener("keydown", onKey);
    window.orchestraDesktop?.onEstopHotkey?.(() => void handleStopButton());
    return () => window.removeEventListener("keydown", onKey);
  }, [floatingExpanded, handleStopButton, inlineAction, micMode, modeMenuOpen, updatePrefs]);

  const handleAuth = async (e: React.FormEvent) => {
    e.preventDefault();
    setAuthErr("");
    try {
      if (authMode === "register") {
        await apiFetch("/api/v1/auth/register", {
          method: "POST",
          body: JSON.stringify({ email, display_name: displayName || email.split("@")[0], password }),
        });
      }
      const res = await apiFetch("/api/v1/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      setTokens(res.tokens);
      setUser(res.user);
      await refreshAll();
    } catch (err: any) {
      setAuthErr(err.message);
    }
  };

  const handleLogout = () => {
    stopVoice();
    setTokens(null);
    setUser(null);
  };

  const handleQuickNoteSave = async (openInNotepad: boolean) => {
    const body = noteDraft.trim();
    if (!body) return;
    setInlineAction(null);
    setNoteDraft("");
    if (openInNotepad) {
      runCommand(`open notepad and write "${body.replace(/"/g, "'")}"`);
    } else {
      try {
        await apiFetch("/api/v1/rag/notes", {
          method: "POST",
          body: JSON.stringify({ title: body.slice(0, 36), content: body }),
        });
        logActivity("Saved quick note", "accent");
        notify("Note saved.");
        void refreshAll();
      } catch (e: any) {
        notify(e.message);
      }
    }
  };

  const handleVideoSearch = (e: React.FormEvent) => {
    e.preventDefault();
    const q = videoQuery.trim();
    if (!q) return;
    setInlineAction(null);
    setVideoQuery("");
    runCommand(`youtube ${q}`);
  };

  if (window.location.hash === "#floating") {
    return <FloatingAssistantApp />;
  }

  if (!user) {
    return (
      <div className="jiwa-auth-bg">
        <div className="jiwa-auth-card">
          <div className="jiwa-row" style={{ gap: 12, justifyContent: "center" }}>
            <JiwaLogo size={32} />
            <span style={{ fontSize: 24, fontWeight: 700, letterSpacing: "-0.025em" }}>Orchestra</span>
          </div>
          <p className="jiwa-card-hint" style={{ textAlign: "center", marginTop: -8 }}>
            Sign in to your autonomous desktop assistant.
          </p>
          <form onSubmit={handleAuth} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            {authMode === "register" && (
              <div>
                <label className="jiwa-label">Name</label>
                <input className="jiwa-input" value={displayName} onChange={(e) => setDisplayName(e.target.value)} placeholder="Your name" required />
              </div>
            )}
            <div>
              <label className="jiwa-label">Email</label>
              <input className="jiwa-input" type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" required />
            </div>
            <div>
              <label className="jiwa-label">Password</label>
              <input className="jiwa-input" type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="Min 8 characters" required />
            </div>
            {authErr && (
              <div className="jiwa-tag bad" style={{ padding: "8px 12px", borderRadius: 10 }}>
                {authErr}
              </div>
            )}
            <button type="submit" className="jiwa-btn jiwa-btn-primary" style={{ marginTop: 4, padding: "11px" }}>
              {authMode === "login" ? "Continue" : "Create account"}
            </button>
            <button
              type="button"
              className="jiwa-btn"
              onClick={() => setAuthMode(authMode === "login" ? "register" : "login")}
            >
              {authMode === "login" ? "Create an account" : "Back to sign in"}
            </button>
          </form>
          <div style={{ borderTop: "1px solid var(--border)", paddingTop: 12 }}>
            <button
              type="button"
              className="jiwa-footer-link"
              style={{ width: "100%", justifyContent: "space-between", padding: "4px 2px" }}
              onClick={() => setShowBackendCfg((v) => !v)}
            >
              <span>Backend URL{getApiBase() ? `: ${getApiBase()}` : " (local proxy)"}</span>
              <ChevronDown size={13} />
            </button>
            {showBackendCfg && (
              <div className="jiwa-row" style={{ marginTop: 8 }}>
                <input
                  className="jiwa-input"
                  style={{ flex: 1, fontSize: 12.5 }}
                  placeholder="https://your-orchestra-backend.example.com"
                  value={backendUrlInput}
                  onChange={(e) => setBackendUrlInput(e.target.value)}
                />
                <button
                  type="button"
                  className="jiwa-btn jiwa-btn-sm"
                  onClick={() => {
                    setApiBase(backendUrlInput);
                    setAuthErr("");
                    notify(backendUrlInput.trim() ? `Backend set to ${backendUrlInput.trim()}` : "Reset to default local proxy.");
                  }}
                >
                  Save
                </button>
              </div>
            )}
          </div>
        </div>
      </div>
    );
  }

  const estopActive = Boolean(desktopStatus?.estop?.active);
  const takeoverActive = Boolean(desktopStatus?.takeover?.takeover_active);
  const pendingApprovalsCount = approvals.filter((a) => a.status === "PENDING").length;
  const unreadNotifs = notifications.filter((n) => !n.is_read).length;
  const activeConnLabel = connection?.label_with_model || connection?.display_name || "Local commands";
  const micStatusLabel = micMode === "active" ? "Listening..." : micMode === "wake_standby" ? "Ready" : "Mic off";
  const wakeFooterText = micMode === "active" ? "Listening live" : micMode === "wake_standby" ? 'Say "Hey Orchestra" to wake' : "Wake listening paused";

  return (
    <div className="jiwa-shell">
      {/* Left Sidebar */}
      <aside className="jiwa-sidebar">
        <div className="jiwa-brand">
          <JiwaLogo size={26} />
          <span className="jiwa-brand-name">Orchestra</span>
        </div>

        <nav className="jiwa-nav" aria-label="Main">
          <button type="button" className={`jiwa-nav-item ${view === "home" ? "active" : ""}`} onClick={() => setView("home")}>
            <Home size={18} strokeWidth={1.75} />
            <span>Home</span>
          </button>
          <button type="button" className={`jiwa-nav-item ${view === "voice" ? "active" : ""}`} onClick={() => setView("voice")}>
            <Mic size={18} strokeWidth={1.75} />
            <span>Voice</span>
          </button>
          <button type="button" className={`jiwa-nav-item ${view === "desktop" ? "active" : ""}`} onClick={() => setView("desktop")}>
            <Monitor size={18} strokeWidth={1.75} />
            <span>Desktop</span>
          </button>
          <button type="button" className={`jiwa-nav-item ${view === "connections" ? "active" : ""}`} onClick={() => setView("connections")}>
            <Link2 size={18} strokeWidth={1.75} />
            <span>Connections</span>
          </button>
          <button type="button" className={`jiwa-nav-item ${view === "tasks" ? "active" : ""}`} onClick={() => setView("tasks")}>
            <ListChecks size={18} strokeWidth={1.75} />
            <span>Tasks</span>
            {pendingApprovalsCount > 0 && <span className="jiwa-nav-badge">{pendingApprovalsCount}</span>}
          </button>
          <button type="button" className={`jiwa-nav-item ${view === "activity" ? "active" : ""}`} onClick={() => setView("activity")}>
            <Clock size={18} strokeWidth={1.75} />
            <span>Activity</span>
          </button>
        </nav>

        <div className="jiwa-sidebar-spacer" />

        <div className="jiwa-sidebar-bottom">
          <div className="jiwa-toggle-row">
            <div className="jiwa-toggle-row-left">
              <PanelTop size={17} strokeWidth={1.75} color="var(--text-2)" />
              <span>Floating bar</span>
            </div>
            <ToggleSwitch checked={prefs.floating_bar_enabled} label="Floating bar" onChange={(next) => updatePrefs({ floating_bar_enabled: next })} />
          </div>

          <button type="button" className={`jiwa-nav-item ${view === "settings" ? "active" : ""}`} onClick={() => setView("settings")}>
            <SlidersHorizontal size={17} strokeWidth={1.75} />
            <span>Settings</span>
            {unreadNotifs > 0 && <span className="jiwa-nav-badge">{unreadNotifs}</span>}
          </button>

          <div className="jiwa-segmented" role="group" aria-label="Theme">
            {(["light", "dark", "auto"] as ThemePref[]).map((t) => (
              <button key={t} type="button" className={prefs.theme === t ? "active" : ""} onClick={() => updatePrefs({ theme: t })}>
                {t.charAt(0).toUpperCase() + t.slice(1)}
              </button>
            ))}
          </div>
        </div>
      </aside>

      {/* Main Content */}
      <main className="jiwa-main">
        <header className="jiwa-topbar">
          <div className="jiwa-topbar-left" ref={modeMenuRef}>
            <button type="button" className="jiwa-mode-trigger" onClick={() => setModeMenuOpen((v) => !v)}>
              <span>{activeConnLabel}</span>
              <ChevronDown size={14} color="var(--muted)" />
            </button>

            {modeMenuOpen && (
              <div className="jiwa-dropdown">
                <button
                  type="button"
                  className={`jiwa-dropdown-item ${!connection || connection.provider === "none" ? "active" : ""}`}
                  onClick={async () => {
                    setModeMenuOpen(false);
                    await apiFetch("/api/v1/connections/disconnect", { method: "POST" }).catch(() => {});
                    await refreshConnection();
                  }}
                >
                  <span>Local commands</span>
                  <span className="jiwa-pop-sub" style={{ marginTop: 0 }}>Built-in</span>
                </button>
                <div className="jiwa-dropdown-sep" />
                <div style={{ padding: "4px 11px", fontSize: 11, color: "var(--muted)", fontWeight: 600 }}>CONTROL MODE</div>
                {(["drive", "guide", "background", "dry-run"] as const).map((m) => (
                  <button
                    key={m}
                    type="button"
                    className={`jiwa-dropdown-item ${freefallMode === m ? "active" : ""}`}
                    onClick={() => {
                      setModeMenuOpen(false);
                      void handleSetFreefallMode(m);
                    }}
                  >
                    <span style={{ textTransform: "capitalize" }}>{m}</span>
                  </button>
                ))}
                <div className="jiwa-dropdown-sep" />
                <button type="button" className="jiwa-dropdown-item" onClick={() => { setModeMenuOpen(false); setView("connections"); }}>
                  Manage connections...
                </button>
              </div>
            )}
          </div>

          <div className="jiwa-topbar-center">
            <FloatingBar
              visible={prefs.floating_bar_enabled}
              expanded={floatingExpanded}
              onToggleExpand={() => setFloatingExpanded((v) => !v)}
              onClosePopover={() => setFloatingExpanded(false)}
              listening={micMode === "active"}
              onToggleMic={toggleDirectMic}
              onSubmitCommand={(cmd) => runCommand(cmd)}
              prefs={prefs}
              connection={connection}
              onUpdatePrefs={updatePrefs}
              onNavigate={(v) => setView(v)}
            />
          </div>

          <div className="jiwa-topbar-right">
            {takeoverActive && (
              <button
                type="button"
                className="jiwa-pill-badge sensitive"
                title="AI input was paused — click to resume control"
                onClick={async () => {
                  await apiFetch("/api/v1/desktop/hand-back", { method: "POST" }).catch(() => {});
                  notify("Handed control back to Orchestra.");
                  void refreshAll();
                }}
              >
                Hand Back Control
              </button>
            )}
            <button
              type="button"
              className={`jiwa-pill-badge ${prefs.approval_mode}`}
              title="Click to cycle approval mode"
              onClick={() => {
                const order: ApprovalMode[] = ["hands-free", "sensitive", "always"];
                const next = order[(order.indexOf(prefs.approval_mode) + 1) % order.length];
                updatePrefs({ approval_mode: next });
                notify(`Approvals: ${approvalLabel(next)}`);
              }}
            >
              {approvalLabel(prefs.approval_mode)}
            </button>

            <button type="button" className="jiwa-mic-status" onClick={() => setView("settings")} title="Notifications">
              <Bell size={15} />
              {unreadNotifs > 0 && <span>{unreadNotifs}</span>}
            </button>

            <button type="button" className={`jiwa-mic-status ${micMode !== "off" ? "listening" : ""}`} onClick={toggleDirectMic} title="Toggle microphone">
              <Download size={15} color="var(--warn-amber)" strokeWidth={2} />
              <span>{micStatusLabel}</span>
            </button>

            <button type="button" className={`jiwa-stop-btn ${estopActive ? "estop" : ""}`} onClick={handleStopButton} title={estopActive ? "Resume controls" : "Stop & pause controls (Esc)"}>
              <span className="jiwa-stop-square" />
              <span>{estopActive ? "Resume" : "Stop"}</span>
              <span className="jiwa-kbd">Esc</span>
            </button>
          </div>
        </header>

        {view === "home" && (
          <>
            <div className="jiwa-home" style={turns.length > 0 ? { justifyContent: "flex-start", paddingTop: 40 } : undefined}>
              <div className="jiwa-hero">
                <div className="jiwa-hero-wave">
                  <WaveformIcon size={turns.length > 0 ? 44 : 58} active={micMode === "active" || busy} />
                </div>
                <h1 className="jiwa-hero-title">What shall we do today?</h1>
                <p className="jiwa-hero-sub">Speak naturally or type a task.</p>

                <form
                  className="jiwa-composer"
                  onSubmit={(e) => {
                    e.preventDefault();
                    runCommand(cmdInput);
                  }}
                >
                  <input
                    ref={homeInputRef}
                    placeholder="Tell Orchestra what to do..."
                    value={cmdInput}
                    onChange={(e) => setCmdInput(e.target.value)}
                    disabled={busy}
                  />
                  <button type="button" className={`jiwa-composer-mic ${micMode === "active" ? "listening" : ""}`} title={micMode === "active" ? "Stop mic" : "Speak a command"} onClick={toggleDirectMic}>
                    {micMode === "active" ? <MicOff size={17} /> : <Mic size={17} />}
                  </button>
                  <button type="submit" className="jiwa-composer-send" disabled={busy || !cmdInput.trim()} title="Send">
                    <ArrowUp size={18} strokeWidth={2.4} />
                  </button>
                </form>

                {interimText && <div className="jiwa-live-interim">{interimText}</div>}

                <div className="jiwa-chips">
                  <button type="button" className="jiwa-chip" onClick={() => setInlineAction((v) => (v === "note" ? null : "note"))}>Take a note</button>
                  <button type="button" className="jiwa-chip" onClick={() => runCommand("Show controls")}>Show controls</button>
                  <button type="button" className="jiwa-chip" onClick={() => setInlineAction((v) => (v === "video" ? null : "video"))}>Find a video</button>
                  <button type="button" className="jiwa-chip" onClick={() => setView("desktop")}>Live desktop</button>
                </div>

                {inlineAction === "note" && (
                  <div className="jiwa-inline-action">
                    <div className="jiwa-row-between">
                      <strong style={{ fontSize: 13 }}>Take a note</strong>
                      <button type="button" className="jiwa-floating-logo-btn" onClick={() => setInlineAction(null)}><X size={15} /></button>
                    </div>
                    <textarea className="jiwa-textarea" style={{ minHeight: 68 }} placeholder="Write your note..." value={noteDraft} onChange={(e) => setNoteDraft(e.target.value)} autoFocus />
                    <div className="jiwa-row" style={{ justifyContent: "flex-end" }}>
                      <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={() => handleQuickNoteSave(false)}>Save to Notes</button>
                      <button type="button" className="jiwa-btn jiwa-btn-primary jiwa-btn-sm" onClick={() => handleQuickNoteSave(true)}>Open in Notepad</button>
                    </div>
                  </div>
                )}

                {inlineAction === "video" && (
                  <form className="jiwa-inline-action" onSubmit={handleVideoSearch}>
                    <div className="jiwa-row-between">
                      <strong style={{ fontSize: 13 }}>Find a video on YouTube</strong>
                      <button type="button" className="jiwa-floating-logo-btn" onClick={() => setInlineAction(null)}><X size={15} /></button>
                    </div>
                    <div className="jiwa-row">
                      <input className="jiwa-input" style={{ flex: 1 }} placeholder="Search YouTube..." value={videoQuery} onChange={(e) => setVideoQuery(e.target.value)} autoFocus />
                      <button type="submit" className="jiwa-btn jiwa-btn-primary jiwa-btn-sm">Search</button>
                    </div>
                  </form>
                )}

                <button type="button" className="jiwa-link-btn" onClick={toggleWakeListening}>
                  {micMode === "wake_standby" || prefs.wake_word_enabled ? 'Disable "Hey Orchestra"' : 'Enable "Hey Orchestra"'}
                </button>

                {/* Conversation History & Multi-Agent Trace */}
                {turns.length > 0 && (
                  <div className="jiwa-chat-feed">
                    <div className="jiwa-row-between">
                      <span className="jiwa-card-hint">Session ({Math.ceil(turns.length / 2)} turn{turns.length > 2 ? "s" : ""}) · Mode: {freefallMode}</span>
                      <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={() => setTurns([])}>Clear session</button>
                    </div>
                    {turns.map((t) => (
                      <div key={t.id} className={`jiwa-turn ${t.role}`}>
                        <div className="jiwa-row-between">
                          <div className="jiwa-row" style={{ gap: 6 }}>
                            <strong style={{ fontSize: 12 }}>{t.role === "user" ? "You" : "Orchestra"}</strong>
                            {t.role === "agent" && t.mode && (
                              <span className={`jiwa-tag ${t.verified === false ? "bad" : "ok"}`}>{t.mode}</span>
                            )}
                            {t.role === "agent" && t.generation_source && t.generation_source !== "none" && (
                              <span className="jiwa-tag info" style={{ fontSize: 10.5 }}>
                                {t.generation_source.replace(/^llm:/, "")}
                              </span>
                            )}
                            {t.duration_ms ? <span className="mono small muted">{t.duration_ms}ms</span> : null}
                          </div>
                          <span className="jiwa-activity-time">{t.ts}</span>
                        </div>
                        <div style={{ fontSize: 13.5, color: "var(--text)", whiteSpace: "pre-wrap", fontFamily: t.mode === "ai_answer" || t.mode === "generated_type" ? "inherit" : "inherit" }}>{t.text}</div>
                        {t.screenshotUrl && (
                          <img src={t.screenshotUrl} alt="Verification snapshot" style={{ width: "100%", maxHeight: 230, objectFit: "contain", borderRadius: 10, border: "1px solid var(--border)" }} />
                        )}
                        {t.numberedControls && t.numberedControls.length > 0 && (
                          <div className="jiwa-numbered-grid">
                            {t.numberedControls.slice(0, 12).map((c) => (
                              <button key={c.number} type="button" className="jiwa-num-chip" onClick={() => runCommand(`click ${c.number}`)}>
                                <span className="jiwa-num-badge">{c.number}</span>
                                <span>{c.text || c.class_name || `Control ${c.number}`}</span>
                              </button>
                            ))}
                          </div>
                        )}
                        {t.agent_trace && t.agent_trace.length > 0 && (
                          <div>
                            <button
                              type="button"
                              className="jiwa-btn jiwa-btn-sm"
                              onClick={() => setExpandedTraces((p) => ({ ...p, [t.id]: !p[t.id] }))}
                            >
                              {expandedTraces[t.id] ? "Hide" : "Show"} agent trace ({t.agent_trace.length})
                            </button>
                            {expandedTraces[t.id] && (
                              <div className="jiwa-trace-box" style={{ marginTop: 8 }}>
                                {t.agent_trace.map((st: any, idx: number) => (
                                  <div key={idx} className="mono">
                                    <span style={{ color: "var(--accent-blue)" }}>{st.agent}</span> · {st.action} ·{" "}
                                    <span style={{ color: st.status === "COMPLETED" ? "var(--ok)" : "var(--warn)" }}>{st.status}</span>{" "}
                                    {st.duration_ms ? `(${st.duration_ms}ms)` : ""} — {st.detail}
                                  </div>
                                ))}
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>

            <footer className="jiwa-footer">
              <div className="jiwa-row" style={{ gap: 10 }}>
                <span>Floating bar</span>
                <span className="mono" style={{ opacity: 0.72 }}>{prefs.shortcut.replace(/\s+/g, " + ")}</span>
                <span className="jiwa-fsm-pill" style={{ fontSize: 10.5 }}>{wsLive ? "Live Sync" : "Connected"}</span>
                {activeApp && <span className="jiwa-fsm-pill active" style={{ fontSize: 10.5 }}>App: {activeApp}</span>}
              </div>
              <button type="button" className={`jiwa-footer-link ${micMode !== "off" ? "active" : ""}`} onClick={() => setView("voice")}>
                <span>{wakeFooterText}</span>
                <ChevronRight size={13} />
              </button>
            </footer>
          </>
        )}

        {view === "voice" && (
          <VoiceView
            prefs={prefs}
            connection={connection}
            wakeActive={micMode === "wake_standby" || prefs.wake_word_enabled}
            listening={micMode === "active"}
            interimText={interimText}
            busy={busy}
            activeApp={activeApp}
            turns={turns}
            voiceFsm={voiceFsm}
            freefallMode={freefallMode}
            voiceDiags={voiceDiags}
            onSetFreefallMode={handleSetFreefallMode}
            onUpdatePrefs={updatePrefs}
            onToggleWake={toggleWakeListening}
            onToggleMic={toggleDirectMic}
            onStopSpeech={() => window.speechSynthesis?.cancel()}
            onRunPhrase={(cmd) => { setView("home"); runCommand(cmd); }}
            onStagePhrase={(draft) => { setView("home"); setCmdInput(draft); setTimeout(() => homeInputRef.current?.focus(), 60); }}
            onNotify={notify}
          />
        )}

        {view === "desktop" && (
          <DesktopView desktopStatus={desktopStatus} onNotify={notify} onRefreshAll={refreshAll} />
        )}

        {view === "connections" && (
          <ConnectionsView
            connection={connection}
            approvalMode={prefs.approval_mode}
            onChangeApprovalMode={(mode) => updatePrefs({ approval_mode: mode })}
            onRefreshConnection={refreshConnection}
            onNotify={notify}
            onLogActivity={(m, t) => logActivity(m, t)}
          />
        )}

        {view === "tasks" && (
          <TasksView
            workflows={workflows}
            approvals={approvals}
            artifacts={artifacts}
            agents={agents}
            agentExecs={agentExecs}
            tools={tools}
            toolExecs={toolExecs}
            memory={memory}
            ragDocs={ragDocs}
            scopes={scopes}
            onRunCommand={(cmd) => { setView("home"); runCommand(cmd); }}
            onRefreshAll={refreshAll}
            onNotify={notify}
            onLogActivity={(m, t) => logActivity(m, t)}
          />
        )}

        {view === "activity" && (
          <ActivityView
            events={activityEvents}
            prefs={prefs}
            summary={summary}
            agentExecs={agentExecs}
            audit={audit}
            arch={arch}
            onUpdatePrefs={updatePrefs}
            onClear={async () => {
              setActivityEvents([]);
              await apiFetch("/api/v1/activity", { method: "DELETE" }).catch(() => {});
              notify("Activity cleared.");
            }}
            onNotify={notify}
          />
        )}

        {view === "settings" && (
          <SettingsView
            user={user}
            prefs={prefs}
            desktopStatus={desktopStatus}
            scopes={scopes}
            appPerms={appPerms}
            notifications={notifications}
            settingsList={settingsList}
            onUpdatePrefs={updatePrefs}
            onToggleEstop={() => void handleStopButton()}
            onRefreshAll={refreshAll}
            onLogout={handleLogout}
            onNotify={notify}
          />
        )}
      </main>

      {pendingConfirm && (
        <div className="jiwa-modal-backdrop" onClick={() => setPendingConfirm(null)}>
          <div className="jiwa-modal" onClick={(e) => e.stopPropagation()}>
            <h3 className="jiwa-card-title">Confirm action</h3>
            <p className="jiwa-card-desc">
              Orchestra is about to run: <strong>&ldquo;{pendingConfirm}&rdquo;</strong>
            </p>
            <div className="jiwa-row" style={{ justifyContent: "flex-end" }}>
              <button type="button" className="jiwa-btn" onClick={() => setPendingConfirm(null)}>Cancel</button>
              <button
                type="button"
                className="jiwa-btn jiwa-btn-primary"
                onClick={() => {
                  const cmd = pendingConfirm;
                  setPendingConfirm(null);
                  void executeCommandNow(cmd, false);
                }}
              >
                Run now
              </button>
            </div>
          </div>
        </div>
      )}

      {toast && <div className="jiwa-toast">{toast}</div>}
    </div>
  );
}
