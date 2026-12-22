import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  BarChart3,
  Bell,
  BookOpen,
  Bot,
  Camera,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Cpu,
  Database,
  Download,
  Edit3,
  Eye,
  FileSearch,
  FileSpreadsheet,
  FolderOpen,
  GitBranch,
  Hand,
  History,
  Keyboard,
  Layers,
  LogOut,
  Maximize2,
  MessageSquare,
  Mic,
  MicOff,
  Minimize2,
  Monitor,
  Moon,
  OctagonAlert,
  Pause,
  Play,
  PlugZap,
  Plus,
  RefreshCw,
  Save,
  Search,
  Send,
  Settings,
  Shield,
  ShieldCheck,
  Sliders,
  Sparkles,
  Sun,
  Terminal,
  Trash2,
  Volume2,
  VolumeX,
  Wrench,
  X,
  XCircle,
  Zap,
} from "lucide-react";
import {
  apiFetch,
  connectEventStream,
  downloadAuthenticatedFile,
  fetchAuthenticatedImageUrl,
  getToken,
  registerAuthExpiredHandler,
  setTokens,
  User,
} from "./api";
import { HorizontalBars, StatusDonut, WorkflowDAG } from "./components/Charts";
import {
  AppearanceView,
  DesktopConnectionView,
  FloatingAssistantApp,
  GeneratedFilesView,
  LiveControlView,
  LiveDesktopPreview,
  NotificationsView,
  OverlaySettingsView,
  PrivacyPanel,
  ProvidersView,
  ScreenObservationView,
  ShortcutsView,
  VoiceConsoleView,
  VoiceSettingsView,
} from "./components/OperatorViews";

type ViewId =
  | "assistant"
  | "live_control"
  | "voice_console"
  | "workspace"
  | "workflow"
  | "agents"
  | "connection"
  | "observation"
  | "overlays"
  | "history"
  | "files"
  | "memory"
  | "rag"
  | "tools"
  | "security"
  | "approvals"
  | "providers"
  | "voice_settings"
  | "shortcuts"
  | "appearance"
  | "notifications"
  | "desktop"
  | "architecture"
  | "agent_config"
  | "analytics"
  | "audit"
  | "settings";

const NAV_SECTIONS: { title: string; items: { id: ViewId; label: string; icon: React.ReactNode }[] }[] = [
  {
    title: "Assistant",
    items: [
      { id: "assistant", label: "Home / Assistant", icon: <MessageSquare size={14} /> },
      { id: "voice_console", label: "Voice Console", icon: <Mic size={14} /> },
      { id: "workspace", label: "Task Workspace", icon: <Play size={14} /> },
      { id: "workflow", label: "Execution Timeline", icon: <GitBranch size={14} /> },
      { id: "approvals", label: "Approval Center", icon: <ShieldCheck size={14} /> },
    ],
  },
  {
    title: "Desktop & Agents",
    items: [
      { id: "live_control", label: "Live Control", icon: <Hand size={14} /> },
      { id: "observation", label: "Screen Observation", icon: <Eye size={14} /> },
      { id: "overlays", label: "Visual Annotations", icon: <Sparkles size={14} /> },
      { id: "connection", label: "Desktop Connection", icon: <PlugZap size={14} /> },
      { id: "desktop", label: "Windows Control", icon: <Monitor size={14} /> },
      { id: "agents", label: "Agent Activity", icon: <Bot size={14} /> },
      { id: "agent_config", label: "Agent Budgets", icon: <Cpu size={14} /> },
    ],
  },
  {
    title: "Data & Tools",
    items: [
      { id: "history", label: "Task History", icon: <History size={14} /> },
      { id: "files", label: "Generated Files", icon: <FileSpreadsheet size={14} /> },
      { id: "rag", label: "RAG Knowledge", icon: <BookOpen size={14} /> },
      { id: "memory", label: "Memory & Profile", icon: <Database size={14} /> },
      { id: "tools", label: "Integrations & Tools", icon: <Wrench size={14} /> },
    ],
  },
  {
    title: "System",
    items: [
      { id: "security", label: "Permissions & Privacy", icon: <Shield size={14} /> },
      { id: "providers", label: "AI Models", icon: <Layers size={14} /> },
      { id: "voice_settings", label: "Voice Settings", icon: <Volume2 size={14} /> },
      { id: "shortcuts", label: "Shortcuts", icon: <Keyboard size={14} /> },
      { id: "appearance", label: "Appearance", icon: <Sliders size={14} /> },
      { id: "notifications", label: "Notifications", icon: <Bell size={14} /> },
      { id: "analytics", label: "Analytics", icon: <BarChart3 size={14} /> },
      { id: "audit", label: "Audit Logs", icon: <FileSearch size={14} /> },
      { id: "architecture", label: "Diagnostics", icon: <Activity size={14} /> },
      { id: "settings", label: "Raw Settings", icon: <Settings size={14} /> },
    ],
  },
];

const AGENT_CATEGORY: Record<string, "Core" | "Desktop" | "Data"> = {
  orchestrator: "Core",
  planner: "Core",
  voice_assistant: "Core",
  validation: "Core",
  security_policy: "Core",
  desktop: "Desktop",
  desktop_vision: "Desktop",
  browser: "Desktop",
  coding: "Desktop",
  file_management: "Data",
  document: "Data",
  spreadsheet: "Data",
  research: "Data",
  rag_knowledge: "Data",
  email: "Data",
};

function RadialGauge({ pct, label, color }: { pct: number; label: string; color: string }) {
  const clamped = Math.max(0, Math.min(100, pct || 0));
  const r = 24;
  const c = 2 * Math.PI * r;
  return (
    <div className="gauge-box">
      <svg width={62} height={62} viewBox="0 0 62 62">
        <circle cx={31} cy={31} r={r} fill="none" stroke="rgba(148,163,184,0.16)" strokeWidth={6} />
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
      <span className="small muted" style={{ fontWeight: 600 }}>{label}</span>
    </div>
  );
}

function tagClass(s: string) {
  const u = (s || "").toUpperCase();
  if (["COMPLETED", "VERIFIED", "APPROVED", "OK", "SUCCESS", "LOW", "ONLINE"].includes(u)) return "tag tag-ok";
  if (["WAITING_FOR_APPROVAL", "PENDING", "PAUSED", "MEDIUM", "RETRYING", "MODIFIED", "WARNING"].includes(u)) return "tag tag-warn";
  if (["FAILED", "REJECTED", "CANCELLED", "HIGH", "ERROR", "DENIED"].includes(u)) return "tag tag-bad";
  return "tag tag-info";
}

interface ChatTurn {
  id: string;
  role: "user" | "agent";
  text: string;
  ts: string;
  mode?: string;
  verified?: boolean;
  duration_ms?: number;
  active_app?: string | null;
  agent_trace?: any[];
  results?: any[];
  screenshotUrl?: string | null;
  live?: any;
  failure_category?: string;
  generation_source?: string;
  llm_configured?: boolean;
  diagnostics?: any;
}

type VoiceFSMState =
  | "IDLE"
  | "LISTENING"
  | "TRANSCRIBING"
  | "PLANNING"
  | "APPROVAL"
  | "EXECUTING"
  | "VERIFYING"
  | "SPOKEN_CONFIRM";

const _CLIENT_SHORT_OK = new Set([
  "undo", "redo", "save", "close", "approve", "stop", "pause", "resume", "continue",
  "skip", "cancel", "copy", "paste", "cut", "enter", "help", "hello", "hi", "hey",
  "mute", "unmute", "screenshot", "save it", "select all", "clear all", "go back",
  "new tab", "close tab", "alt tab", "scroll down", "scroll up", "close popup", "dismiss popup",
]);

export default function App() {
  const [theme, setTheme] = useState<"dark" | "light">("dark");
  const [user, setUser] = useState<User | null>(null);
  const [authMode, setAuthMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [authErr, setAuthErr] = useState("");

  const [view, setView] = useState<ViewId>("assistant");
  const [navSearch, setNavSearch] = useState("");
  const [collapsedGroups, setCollapsedGroups] = useState<Record<string, boolean>>({
    "Data & Tools": true,
    System: true,
  });
  const [expandedTraces, setExpandedTraces] = useState<Record<string, boolean>>({});
  const [agentCatFilter, setAgentCatFilter] = useState<"All" | "Core" | "Desktop" | "Data">("All");
  const [voiceFsm, setVoiceFsm] = useState<VoiceFSMState>("IDLE");
  const [diagOpen, setDiagOpen] = useState(false);
  const [voiceDiags, setVoiceDiags] = useState<any[]>([]);
  const [freefallMode, setFreefallMode] = useState<"dry-run" | "background" | "drive" | "guide">("drive");
  const lastEscRef = useRef<number>(0);
  const [pendingCommit, setPendingCommit] = useState<{ text: string; confidence: number; timer: any } | null>(null);
  const [lastConfidence, setLastConfidence] = useState<number | null>(null);
  const silenceTimerRef = useRef<any>(null);
  const sttBufferRef = useRef<string>("");
  const lastConfRef = useRef<number | null>(null);
  const [toast, setToast] = useState("");
  const [wsLive, setWsLive] = useState(false);

  // Continuous Conversation & Voice State
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [cmdInput, setCmdInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [listening, setListening] = useState(false);
  const [interimText, setInterimText] = useState("");
  const [handsFree, setHandsFree] = useState(true);
  const [sttLang, setSttLang] = useState<"en-US" | "en-IN" | "hi-IN">("en-IN");
  const sttLangRef = useRef<"en-US" | "en-IN" | "hi-IN">("en-IN");
  const [speakReplies, setSpeakReplies] = useState(true);
  const [activeApp, setActiveApp] = useState<string | null>(null);
  const [injectedCount, setInjectedCount] = useState(0);
  const sendCommandRef = useRef<(raw: string) => void>(() => {});
  const cmdQueueRef = useRef<string[]>([]);
  const processingRef = useRef<boolean>(false);
  const recRef = useRef<any>(null);
  const handsFreeRef = useRef<boolean>(true);
  const voiceDesiredRef = useRef<boolean>(false);
  const isListeningRef = useRef<boolean>(false);
  const manualStopRef = useRef<boolean>(false);
  const isSpeakingRef = useRef<boolean>(false);
  const speakWatchdogRef = useRef<any>(null);
  const restartTimerRef = useRef<any>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    handsFreeRef.current = handsFree;
  }, [handsFree]);

  useEffect(() => {
    sttLangRef.current = sttLang;
  }, [sttLang]);

  // Preload browser speech synthesis voices so TTS replies are ALWAYS crisp & audible
  useEffect(() => {
    if (!("speechSynthesis" in window)) return;
    window.speechSynthesis.getVoices();
    const onVoices = () => window.speechSynthesis.getVoices();
    window.speechSynthesis.addEventListener?.("voiceschanged", onVoices);
    return () => window.speechSynthesis.removeEventListener?.("voiceschanged", onVoices);
  }, []);

  // Global E-STOP shortcut (Ctrl+Shift+Escape) inside web app + Electron hotkey listener
  useEffect(() => {
    const triggerEmergency = () => {
      apiFetch("/api/v1/desktop/emergency-stop", {
        method: "POST",
        body: JSON.stringify({ reason: "Keyboard shortcut Ctrl+Shift+Escape" }),
      })
        .then(() => {
          setToast("EMERGENCY STOP ENGAGED — all automation halted.");
        })
        .catch(() => {});
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey && e.shiftKey && e.key === "Escape") {
        e.preventDefault();
        triggerEmergency();
        return;
      }
      // Freefall signature kill switch: Esc twice within 1 second halts everything!
      if (e.key === "Escape" && !e.ctrlKey && !e.shiftKey && !e.altKey) {
        const now = Date.now();
        if (now - lastEscRef.current < 1000) {
          lastEscRef.current = 0;
          triggerEmergency();
        } else {
          lastEscRef.current = now;
        }
      }
    };
    window.addEventListener("keydown", onKey);
    window.orchestraDesktop?.onEstopHotkey?.(triggerEmergency);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Live Backend State
  const [health, setHealth] = useState<any>(null);
  const [summary, setSummary] = useState<any>(null);
  const [workflows, setWorkflows] = useState<any[]>([]);
  const [selectedWfId, setSelectedWfId] = useState<string | null>(null);
  const [wfDetail, setWfDetail] = useState<any>(null);
  const [wfHistory, setWfHistory] = useState<any[]>([]);
  const [liveWf, setLiveWf] = useState<any>(null);
  const [agents, setAgents] = useState<any[]>([]);
  const [agentExecs, setAgentExecs] = useState<any[]>([]);
  const [approvals, setApprovals] = useState<any[]>([]);
  const [tools, setTools] = useState<any[]>([]);
  const [toolExecs, setToolExecs] = useState<any[]>([]);
  const [desktopStatus, setDesktopStatus] = useState<any>(null);
  const [desktopWindows, setDesktopWindows] = useState<any>(null);
  const [desktopActions, setDesktopActions] = useState<any[]>([]);
  const [screenshotUrl, setScreenshotUrl] = useState<string | null>(null);
  const [scopes, setScopes] = useState<any[]>([]);
  const [appPerms, setAppPerms] = useState<any[]>([]);
  const [memory, setMemory] = useState<any[]>([]);
  const [audit, setAudit] = useState<any[]>([]);
  const [auditVerify, setAuditVerify] = useState<any>(null);
  const [auditFilter, setAuditFilter] = useState("");
  const [settingsList, setSettingsList] = useState<any[]>([]);
  const [notifications, setNotifications] = useState<any[]>([]);
  const [notifOpen, setNotifOpen] = useState(false);
  const [ragDocs, setRagDocs] = useState<any>({ total_documents: 0, total_chunks: 0, documents: [] });
  const [arch, setArch] = useState<any>(null);

  // Forms
  const [taskTitle, setTaskTitle] = useState("Q1 Project CSV Analysis");
  const [instruction, setInstruction] = useState(
    "Find the CSV files in my selected project folder, analyse them, create an Excel workbook with useful charts, generate a Word summary, and save both files in a new output folder."
  );
  const [folderScope, setFolderScope] = useState("");
  const [recipientEmail, setRecipientEmail] = useState("");
  const [openExplorer, setOpenExplorer] = useState(true);
  const [useRagContext, setUseRagContext] = useState(true);
  const [runningWf, setRunningWf] = useState(false);
  const [ragFolder, setRagFolder] = useState("");
  const [ragQuestion, setRagQuestion] = useState("");
  const [ragAnswer, setRagAnswer] = useState<any>(null);
  const [ragNoteTitle, setRagNoteTitle] = useState("");
  const [ragNoteBody, setRagNoteBody] = useState("");
  const [newScopePath, setNewScopePath] = useState("");
  const [newAppName, setNewAppName] = useState("");
  const [newAppExe, setNewAppExe] = useState("");
  const [clipText, setClipText] = useState("");
  const [urlInput, setUrlInput] = useState("");
  const [memQuery, setMemQuery] = useState("");
  const [memContent, setMemContent] = useState("");
  const [memLayer, setMemLayer] = useState("LONG_TERM");
  const [memResults, setMemResults] = useState<any[] | null>(null);
  const [editingAgent, setEditingAgent] = useState<any | null>(null);
  const [editingApproval, setEditingApproval] = useState<any | null>(null);
  const [editTo, setEditTo] = useState("");
  const [editSubj, setEditSubj] = useState("");
  const [editBody, setEditBody] = useState("");
  const [toolCat, setToolCat] = useState("ALL");
  const [wfSearch, setWfSearch] = useState("");
  const [newSettingKey, setNewSettingKey] = useState("");
  const [newSettingVal, setNewSettingVal] = useState("{}");

  const notify = useCallback((m: string) => {
    setToast(m);
    setTimeout(() => setToast((t) => (t === m ? "" : t)), 4500);
  }, []);

  const startVoiceSession = useCallback(() => {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) {
      notify("Voice recognition requires Chrome or Edge browser.");
      return;
    }
    if (isSpeakingRef.current || isListeningRef.current) return;
    voiceDesiredRef.current = true;
    manualStopRef.current = false;
    try {
      recRef.current?.abort?.();
    } catch {
      /* ignore */
    }
    const rec = new SR();
    rec.lang = sttLangRef.current;
    rec.interimResults = true;
    rec.continuous = true;
    rec.onstart = () => {
      isListeningRef.current = true;
      setListening(true);
      setVoiceFsm("LISTENING");
      setInterimText('LIVE — Listening continuously until you say "stop listening"');
    };
    rec.onerror = (ev: any) => {
      if (ev.error === "not-allowed" || ev.error === "service-not-allowed") {
        voiceDesiredRef.current = false;
        manualStopRef.current = true;
        isListeningRef.current = false;
        setListening(false);
        setInterimText("");
        notify("Microphone permission blocked by browser.");
      } else if (ev.error !== "no-speech" && ev.error !== "aborted") {
        // Transient network/audio-capture glitch — keep-alive heartbeat will restart automatically!
        isListeningRef.current = false;
      }
    };
    rec.onend = () => {
      isListeningRef.current = false;
      setListening(false);
      // Indestructible Google-Assistant continuous listening until explicit Stop!
      if (handsFreeRef.current && voiceDesiredRef.current && !manualStopRef.current && !isSpeakingRef.current) {
        clearTimeout(restartTimerRef.current);
        restartTimerRef.current = setTimeout(() => {
          if (handsFreeRef.current && voiceDesiredRef.current && !manualStopRef.current && !isSpeakingRef.current) {
            startVoiceSession();
          }
        }, 350);
      } else if (!isSpeakingRef.current) {
        setInterimText("");
      }
    };
    rec.onresult = (ev: any) => {
      let interim = "";
      let finalTxt = "";
      let confSum = 0;
      let confCnt = 0;
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        const alt = ev.results[i][0];
        const piece = alt.transcript;
        if (ev.results[i].isFinal) {
          finalTxt += piece;
          if (typeof alt.confidence === "number" && alt.confidence > 0) {
            confSum += alt.confidence;
            confCnt += 1;
          }
        } else {
          interim += piece;
        }
      }
      if (interim) {
        setVoiceFsm("TRANSCRIBING");
        setInterimText(interim);
      }
      if (finalTxt.trim()) {
        const chunk = finalTxt.trim();
        const conf = confCnt > 0 ? confSum / confCnt : 0.85;
        lastConfRef.current = conf;
        setLastConfidence(conf);

        const lowChunk = chunk.toLowerCase().replace(/[.,!?]+$/g, "").trim();
        // Immediate preemption controls — zero debounce delay!
        if (lowChunk === "stop listening" || lowChunk === "mic off" || lowChunk === "go to sleep") {
          clearTimeout(silenceTimerRef.current);
          sttBufferRef.current = "";
          voiceDesiredRef.current = false;
          manualStopRef.current = true;
          isListeningRef.current = false;
          clearTimeout(restartTimerRef.current);
          try { rec.stop(); } catch { /* ignore */ }
          setListening(false);
          setVoiceFsm("IDLE");
          setInterimText("");
          notify("Voice mic stopped. Click the mic to resume.");
          return;
        }
        if (lowChunk === "emergency stop" || lowChunk === "cancel") {
          clearTimeout(silenceTimerRef.current);
          sttBufferRef.current = "";
          if (pendingCommit) {
            clearTimeout(pendingCommit.timer);
            setPendingCommit(null);
            notify("Cancelled pending voice command.");
            setVoiceFsm("LISTENING");
            return;
          }
          sendCommandRef.current(chunk);
          return;
        }

        // Accumulate utterance & wait 900ms of VAD silence finality before routing
        sttBufferRef.current = `${sttBufferRef.current} ${chunk}`.trim();
        setVoiceFsm("TRANSCRIBING");
        setInterimText(`Heard: "${sttBufferRef.current}" (${Math.round(conf * 100)}%)`);
        clearTimeout(silenceTimerRef.current);
        silenceTimerRef.current = setTimeout(() => {
          const full = sttBufferRef.current.trim();
          const fConf = lastConfRef.current ?? 0.85;
          sttBufferRef.current = "";
          if (!full) return;
          const words = full.toLowerCase().replace(/[.,!?]+$/g, "").trim().split(/\s+/);
          const isShortOk = _CLIENT_SHORT_OK.has(full.toLowerCase().replace(/[.,!?]+$/g, "").trim());
          const knownStart = /^(open|launch|start|write|type|enter|draft|compose|generate|focus|switch|click|scroll|close|minimize|maximize|copy|go|google|youtube|ask|rag|snap|lock|play|highlight|press|take|list|check|read|clear|approve|undo|redo|save)\b/i.test(full);
          const isLowConfOrAmbig = (fConf < 0.65) || (!isShortOk && words.length <= 2 && !knownStart) || /\b(for|to|with|about|of|and)$/i.test(full);

          if (isLowConfOrAmbig) {
            // 2-second cancelable toast ONLY for low-confidence / ambiguous utterances!
            setVoiceFsm("PLANNING");
            const tmr = setTimeout(() => {
              setPendingCommit(null);
              sendCommandRef.current(full);
            }, 2000);
            setPendingCommit({ text: full, confidence: fConf, timer: tmr });
          } else {
            // Clear command executes IMMEDIATELY with post-run Undo available!
            setVoiceFsm("PLANNING");
            sendCommandRef.current(full);
          }
        }, 900);
      }
    };
    recRef.current = rec;
    try {
      rec.start();
    } catch {
      // Retry shortly if Chromium had not yet released the mic handle
      isListeningRef.current = false;
      if (handsFreeRef.current && voiceDesiredRef.current && !manualStopRef.current && !isSpeakingRef.current) {
        clearTimeout(restartTimerRef.current);
        restartTimerRef.current = setTimeout(() => startVoiceSession(), 550);
      }
    }
  }, [notify]);

  // Keep-alive watchdog: guarantees continuous voice NEVER silently dies across Windows app switches!
  useEffect(() => {
    const id = setInterval(() => {
      if (
        handsFreeRef.current &&
        voiceDesiredRef.current &&
        !manualStopRef.current &&
        !isSpeakingRef.current &&
        !isListeningRef.current
      ) {
        startVoiceSession();
      }
    }, 2000);
    return () => clearInterval(id);
  }, [startVoiceSession]);

  const speak = useCallback(
    (txt: string) => {
      if (!speakReplies || !("speechSynthesis" in window)) return;
      try {
        window.speechSynthesis.cancel();
        isSpeakingRef.current = true;
        try {
          recRef.current?.stop();
        } catch {
          /* ignore */
        }
        const u = new SpeechSynthesisUtterance(txt.slice(0, 240));
        const voices = window.speechSynthesis.getVoices();
        const natural = voices.find((v) => /google|natural|aria|jenny|zira/i.test(v.name) && /en/i.test(v.lang));
        if (natural) u.voice = natural;
        u.rate = 1.03;
        const doneSpeaking = () => {
          clearTimeout(speakWatchdogRef.current);
          if (!isSpeakingRef.current) return;
          isSpeakingRef.current = false;
          // Resume microphone automatically after assistant finishes speaking (when Hands-free is ON)!
          if (handsFreeRef.current && !manualStopRef.current) {
            clearTimeout(restartTimerRef.current);
            restartTimerRef.current = setTimeout(() => startVoiceSession(), 320);
          }
        };
        u.onend = doneSpeaking;
        u.onerror = doneSpeaking;
        // Safety watchdog: Chrome/Edge TTS sometimes drops onend when switching focus to Notepad!
        clearTimeout(speakWatchdogRef.current);
        speakWatchdogRef.current = setTimeout(doneSpeaking, 5500);
        window.speechSynthesis.speak(u);
      } catch {
        isSpeakingRef.current = false;
      }
    },
    [speakReplies, startVoiceSession]
  );

  useEffect(() => {
    registerAuthExpiredHandler(() => {
      setUser(null);
      setAuthErr("Session expired — please sign in again.");
    });
  }, []);

  useEffect(() => {
    document.documentElement.className = theme;
  }, [theme]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [turns, busy]);

  const loadAll = useCallback(async () => {
    if (!getToken()) return;
    const reqs = [
      fetch("/health/ready").then((r) => r.json()),
      apiFetch("/api/v1/analytics/summary"),
      apiFetch("/api/v1/workflows"),
      apiFetch("/api/v1/agents"),
      apiFetch("/api/v1/agent-executions"),
      apiFetch("/api/v1/approvals"),
      apiFetch("/api/v1/tools"),
      apiFetch("/api/v1/tools/executions"),
      apiFetch("/api/v1/desktop/status"),
      apiFetch("/api/v1/desktop/actions"),
      apiFetch("/api/v1/security/folder-scopes"),
      apiFetch("/api/v1/security/app-permissions"),
      apiFetch("/api/v1/memory"),
      apiFetch("/api/v1/audit/events?limit=120"),
      apiFetch("/api/v1/settings"),
      apiFetch("/api/v1/notifications"),
      apiFetch("/api/v1/rag/documents"),
      apiFetch("/api/v1/system/architecture"),
      apiFetch("/api/v1/skydive/session"),
    ];
    const settled = await Promise.allSettled(reqs);
    const val = <T,>(i: number, fb: T): T =>
      settled[i].status === "fulfilled" ? ((settled[i] as PromiseFulfilledResult<T>).value ?? fb) : fb;
    const w = val<any[]>(2, []);
    const sc = val<any[]>(10, []);
    const sess = val<any>(18, null);
    setHealth(val(0, null));
    setSummary(val(1, null));
    setWorkflows(w);
    setAgents(val(3, []));
    setAgentExecs(val(4, []));
    setApprovals(val(5, []));
    setTools(val(6, []));
    setToolExecs(val(7, []));
    setDesktopStatus(val(8, null));
    setDesktopActions(val(9, []));
    setScopes(sc);
    setAppPerms(val(11, []));
    setMemory(val(12, []));
    setAudit(val(13, []));
    setSettingsList(val(14, []));
    setNotifications(val(15, []));
    setRagDocs(val(16, { total_documents: 0, total_chunks: 0, documents: [] }));
    setArch(val(17, null));
    if (sess) {
      setActiveApp(sess.last_active_app || null);
      setInjectedCount(sess.injected_queue_size || 0);
    }
    if (!selectedWfId && w.length) setSelectedWfId(w[0].id);
    if (!folderScope && sc.length) {
      setFolderScope(sc[0].path);
      setRagFolder(sc[0].path);
    }
  }, [selectedWfId, folderScope]);

  const loadWfDetail = useCallback(async (id: string) => {
    try {
      const [d, h, lv] = await Promise.all([
        apiFetch(`/api/v1/workflows/${id}`),
        apiFetch(`/api/v1/workflows/${id}/history`),
        apiFetch(`/api/v1/workflows/${id}/live`),
      ]);
      setWfDetail(d);
      setWfHistory(h);
      setLiveWf(lv);
    } catch (e: any) {
      notify(e.message);
    }
  }, [notify]);

  useEffect(() => {
    if (getToken()) {
      apiFetch<User>("/api/v1/auth/me").then((u) => { setUser(u); loadAll(); }).catch(() => setTokens(null));
      apiFetch("/api/v1/freefall/status").then((s) => s?.mode && setFreefallMode(s.mode)).catch(() => {});
    }
  }, [loadAll]);

  useEffect(() => {
    if (!user) return;
    const ws = connectEventStream((evt) => {
      if (evt.event_type === "system.connected") setWsLive(true);
      else if (evt.event_type === "workflow.progress" && evt.payload?.workflow_id) {
        setLiveWf((prev: any) =>
          prev && prev.workflow_id === evt.payload.workflow_id ? { ...prev, ...evt.payload } : prev
        );
      } else {
        loadAll();
      }
    });
    return () => { ws?.close(); setWsLive(false); };
  }, [user, loadAll]);

  useEffect(() => {
    if (user && selectedWfId) loadWfDetail(selectedWfId);
  }, [user, selectedWfId, loadWfDetail]);

  const drainCommandQueue = useCallback(async () => {
    if (processingRef.current) return;
    processingRef.current = true;
    setBusy(true);
    setView("assistant");

    try {
      while (cmdQueueRef.current.length > 0) {
        const txt = cmdQueueRef.current.shift()!;
        setInjectedCount(cmdQueueRef.current.length);
        try {
          setVoiceFsm("EXECUTING");
          const res = await apiFetch("/api/v1/skydive/execute", {
            method: "POST",
            body: JSON.stringify({
              command: txt,
              folder_scope: folderScope || null,
              stt_confidence: lastConfRef.current,
            }),
          });
          setVoiceFsm("VERIFYING");
          let shotObjUrl: string | null = null;
          const thumbUrl = res.verification_thumbnail || (res.mode === "screenshot" && res.data?.url ? res.data.url : null);
          if (thumbUrl) {
            shotObjUrl = await fetchAuthenticatedImageUrl(thumbUrl).catch(() => null);
            if (shotObjUrl && res.mode === "screenshot") setScreenshotUrl(shotObjUrl);
          }
          if (res.diagnostics) {
            setVoiceDiags((prev) => [res.diagnostics, ...prev].slice(0, 30));
          }
          if (res.mode === "windows" && res.data) setDesktopWindows(res.data);
          if (res.active_app !== undefined) setActiveApp(res.active_app || null);
          if (res.mode === "rag" && res.data) setRagAnswer(res.data);
          if (res.mode === "workflow" && res.data?.workflow_id) {
            setSelectedWfId(res.data.workflow_id);
            setLiveWf(res.data.live || null);
            await loadWfDetail(res.data.workflow_id);
          }

          const reply = res.spoken_reply || res.message;
          setTurns((prev) => [
            ...prev,
            {
              id: `a_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
              role: "agent",
              text: reply,
              ts: new Date().toLocaleTimeString(),
              mode: res.mode,
              verified: res.verified,
              duration_ms: res.duration_ms,
              active_app: res.active_app,
              agent_trace: res.agent_trace || [],
              failure_category: res.failure_category,
              generation_source: res.generation_source,
              llm_configured: res.llm_configured,
              diagnostics: res.diagnostics,
              screenshotUrl: shotObjUrl,
              live: res.data?.live,
              results: res.results || [],
            },
          ]);
          setVoiceFsm("SPOKEN_CONFIRM");
          // Speak only when no newer command is waiting in the FIFO queue so rapid speech executes fast!
          if (cmdQueueRef.current.length === 0) {
            speak(reply);
          }
          await loadAll();
        } catch (e: any) {
          setTurns((prev) => [
            ...prev,
            { id: `e_${Date.now()}`, role: "agent", text: e.message, ts: new Date().toLocaleTimeString(), verified: false, mode: "error" },
          ]);
          if (cmdQueueRef.current.length === 0) speak(e.message);
        }
      }
    } finally {
      processingRef.current = false;
      setBusy(false);
      setInjectedCount(0);
    }
  }, [folderScope, loadAll, loadWfDetail, speak]);

  const sendCommand = useCallback(
    async (raw: string) => {
      const txt = raw.trim();
      if (!txt) return;
      setCmdInput("");
      setInterimText("");
      setTurns((prev) => [
        ...prev,
        { id: `u_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`, role: "user", text: txt, ts: new Date().toLocaleTimeString() },
      ]);
      cmdQueueRef.current.push(txt);
      setInjectedCount(cmdQueueRef.current.length);
      void drainCommandQueue();
    },
    [drainCommandQueue]
  );

  useEffect(() => {
    sendCommandRef.current = sendCommand;
  }, [sendCommand]);

  const toggleVoice = useCallback(() => {
    if (voiceDesiredRef.current || listening) {
      voiceDesiredRef.current = false;
      manualStopRef.current = true;
      isListeningRef.current = false;
      clearTimeout(restartTimerRef.current);
      try { recRef.current?.stop(); } catch { /* ignore */ }
      setListening(false);
      setInterimText("");
      return;
    }
    voiceDesiredRef.current = true;
    manualStopRef.current = false;
    startVoiceSession();
  }, [listening, startVoiceSession]);

  const handleAuth = async (e: React.FormEvent) => {
    e.preventDefault();
    setAuthErr("");
    try {
      if (authMode === "register") {
        await apiFetch("/api/v1/auth/register", { method: "POST", body: JSON.stringify({ email, display_name: displayName || email.split("@")[0], password }) });
      }
      const res = await apiFetch("/api/v1/auth/login", { method: "POST", body: JSON.stringify({ email, password }) });
      setTokens(res.tokens);
      setUser(res.user);
      await loadAll();
    } catch (err: any) {
      setAuthErr(err.message);
    }
  };

  const handlePickFolder = async (setter: (v: string) => void) => {
    if (window.orchestraDesktop?.selectFolder) {
      const p = await window.orchestraDesktop.selectFolder();
      if (p) setter(p);
    } else notify("Paste a full Windows folder path.");
  };

  const handleToggleEstop = async () => {
    const active = desktopStatus?.estop?.active;
    try {
      if (active) {
        await apiFetch("/api/v1/desktop/emergency-stop/reset", { method: "POST", body: JSON.stringify({ reason: "Operator reset" }) });
        notify("E-STOP cleared.");
      } else {
        await apiFetch("/api/v1/desktop/emergency-stop", { method: "POST", body: JSON.stringify({ reason: "Operator E-STOP" }) });
        notify("EMERGENCY STOP ACTIVE.");
      }
      loadAll();
    } catch (e: any) { notify(e.message); }
  };

  const handleExecuteBatch = async () => {
    setRunningWf(true);
    try {
      let prompt = instruction;
      if (useRagContext && ragDocs.total_chunks > 0) {
        const r = await apiFetch("/api/v1/rag/query", { method: "POST", body: JSON.stringify({ question: instruction, top_k: 3 }) }).catch(() => null);
        if (r?.citations?.length) prompt += `\n\n[RAG References: ${r.citations.map((c: any) => c.file_name).join(", ")}]`;
      }
      const res = await apiFetch("/api/v1/orchestrate/execute", {
        method: "POST",
        body: JSON.stringify({ title: taskTitle, instruction: prompt, authorized_folder_scope: folderScope || null, recipient_email: recipientEmail || null, open_explorer: openExplorer }),
      });
      setSelectedWfId(res.workflow_id);
      await loadAll();
      await loadWfDetail(res.workflow_id);
      notify(`Workflow ${res.status}`);
      setView(res.status === "WAITING_FOR_APPROVAL" ? "approvals" : "workflow");
    } catch (e: any) { notify(e.message); } finally { setRunningWf(false); }
  };

  const handleApproval = async (id: string, decision: "APPROVED" | "REJECTED" | "MODIFIED", mod?: any) => {
    try {
      const r = await apiFetch(`/api/v1/approvals/${id}/decide`, { method: "POST", body: JSON.stringify({ decision, comment: `Operator ${decision}`, modified_payload: mod }) });
      setEditingApproval(null);
      notify(r.note || `Decision saved: ${decision}`);
      await loadAll();
      if (selectedWfId) await loadWfDetail(selectedWfId);
    } catch (e: any) { notify(e.message); }
  };

  const filteredTools = useMemo(() => tools.filter((t) => toolCat === "ALL" || t.category === toolCat), [tools, toolCat]);
  const filteredWfs = useMemo(() => workflows.filter((w) => !wfSearch || w.title.toLowerCase().includes(wfSearch.toLowerCase())), [workflows, wfSearch]);
  const filteredAudit = useMemo(() => audit.filter((a) => !auditFilter || a.event_type.toLowerCase().includes(auditFilter.toLowerCase())), [audit, auditFilter]);
  const latencyBars = useMemo(() => {
    const map: Record<string, { s: number; c: number }> = {};
    for (const e of agentExecs) {
      map[e.agent_code] ||= { s: 0, c: 0 };
      map[e.agent_code].s += e.duration_ms || 0;
      map[e.agent_code].c += 1;
    }
    return Object.entries(map).map(([label, v]) => ({ label, value: Math.round(v.s / v.c) })).sort((a, b) => b.value - a.value);
  }, [agentExecs]);

  if (window.location.hash === "#floating") {
    return <FloatingAssistantApp />;
  }

  if (!user) {
    return (
      <div className="auth-bg">
        <div className="auth-card stack">
          <div className="row" style={{ gap: 12 }}>
            <div className="brand-badge" style={{ width: 42, height: 42, fontSize: 15 }}>OA</div>
            <div>
              <div style={{ fontSize: 19, fontWeight: 800, letterSpacing: "-0.02em" }}>ORCHESTRA AI</div>
              <div className="small muted">Enterprise Autonomous Desktop OS</div>
            </div>
          </div>
          <form onSubmit={handleAuth} className="stack" style={{ gap: 12 }}>
            {authMode === "register" && <div><label className="label">Display Name</label><input className="field" value={displayName} onChange={(e) => setDisplayName(e.target.value)} required /></div>}
            <div><label className="label">Email Address</label><input className="field" type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="operator@company.com" required /></div>
            <div><label className="label">Password (min 8 chars)</label><input className="field" type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="••••••••" required /></div>
            {authErr && <div className="tag tag-bad">{authErr}</div>}
            <button type="submit" className="btn btn-primary" style={{ padding: "11px 16px" }}>
              {authMode === "login" ? "Open Mission Control" : "Create Operator Account"}
            </button>
            <button type="button" className="btn" onClick={() => setAuthMode(authMode === "login" ? "register" : "login")}>
              {authMode === "login" ? "New account? Register" : "Already registered? Sign In"}
            </button>
          </form>
        </div>
      </div>
    );
  }

  const pendingCount = approvals.filter((a) => a.status === "PENDING").length;
  const unreadNotifs = notifications.filter((n) => !n.is_read).length;
  const estopActive = Boolean(desktopStatus?.estop?.active);
  const tel = desktopStatus?.telemetry;
  const activeLabel = NAV_SECTIONS.flatMap((s) => s.items).find((i) => i.id === view)?.label || "ORCHESTRA";
  const showInspector = view === "assistant" || view === "desktop";

  return (
    <div className={`mc-shell ${showInspector ? "" : "wide"}`}>
      {/* Left Navigation Sidebar (4 Collapsible Groups + Search Filter) */}
      <aside className="mc-sidebar">
        <div className="brand-row">
          <div className="brand-badge">OA</div>
          <div>
            <div className="brand-name">ORCHESTRA AI</div>
            <div className="brand-tag"><span className="led" style={{ background: wsLive ? "var(--ok)" : "var(--warn)" }} /> {wsLive ? "Live Sync" : "Connected"}</div>
          </div>
        </div>

        <div className="nav-search-wrap">
          <Search size={12} className="nav-search-ico" />
          <input
            className="nav-search"
            value={navSearch}
            onChange={(e) => setNavSearch(e.target.value)}
            placeholder="Filter views…"
          />
          {navSearch && (
            <button className="nav-search-clr" onClick={() => setNavSearch("")} title="Clear filter">
              <X size={11} />
            </button>
          )}
        </div>

        <div className="nav-scroll">
          {NAV_SECTIONS.map((sec) => {
            const q = navSearch.trim().toLowerCase();
            const visibleItems = q ? sec.items.filter((i) => i.label.toLowerCase().includes(q)) : sec.items;
            if (visibleItems.length === 0) return null;
            const isCollapsed = !q && Boolean(collapsedGroups[sec.title]);
            return (
              <div key={sec.title} className="nav-group-block">
                <button
                  className="nav-grp-btn"
                  onClick={() => setCollapsedGroups((prev) => ({ ...prev, [sec.title]: !prev[sec.title] }))}
                >
                  <span>{sec.title}</span>
                  <span className="row" style={{ gap: 4 }}>
                    <span className="mono" style={{ fontSize: 9.5, opacity: 0.65 }}>{visibleItems.length}</span>
                    {isCollapsed ? <ChevronRight size={12} /> : <ChevronDown size={12} />}
                  </span>
                </button>
                {!isCollapsed &&
                  visibleItems.map((item) => (
                    <button key={item.id} className={`nav-btn ${view === item.id ? "active" : ""}`} onClick={() => setView(item.id)}>
                      {item.icon}
                      <span>{item.label}</span>
                      {item.id === "approvals" && pendingCount > 0 && <span className="nav-count">{pendingCount}</span>}
                    </button>
                  ))}
              </div>
            );
          })}
        </div>

        <div style={{ marginTop: "auto", paddingTop: 10, borderTop: "1px solid var(--line)" }}>
          <div className="small muted" style={{ padding: "0 8px 6px" }}>{user.display_name} · {user.role}</div>
          <button className="nav-btn" onClick={() => { setTokens(null); setUser(null); }}><LogOut size={14} /> Sign Out</button>
        </div>
      </aside>

      {/* Center Workspace */}
      <div className="mc-center">
        <header className="mc-topbar">
          <div className="row">
            <strong style={{ fontSize: 15, letterSpacing: "-0.015em" }}>{activeLabel}</strong>
            {estopActive && <span className="tag tag-bad">E-STOP ACTIVE</span>}
            {desktopStatus && !desktopStatus.interactive_desktop && (
              <span className="tag tag-warn">Non-default desktop — use START-ORCHESTRA.bat</span>
            )}
          </div>
          <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
            <div className="ff-mode-switch" title="Freefall execution mode (Dry-run / Background / Drive / Guide)">
              {(["dry-run", "background", "drive", "guide"] as const).map((m) => (
                <button
                  key={m}
                  className={`ff-mode-btn ${freefallMode === m ? "active" : ""}`}
                  onClick={() => {
                    setFreefallMode(m);
                    apiFetch("/api/v1/freefall/mode", { method: "PATCH", body: JSON.stringify({ mode: m }) })
                      .then(() => notify(`Mode switched to ${m}`))
                      .catch((e) => notify(e.message));
                  }}
                >
                  {m}
                </button>
              ))}
            </div>
            <button className="btn" title="Voice Replies" onClick={() => setSpeakReplies((v) => !v)}>
              {speakReplies ? <Volume2 size={14} /> : <VolumeX size={14} />}
            </button>
            <button className="btn" onClick={() => setNotifOpen(true)}>
              <Bell size={14} /> {unreadNotifs > 0 && <span className="tag tag-bad">{unreadNotifs}</span>}
            </button>
            <button className="btn" onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>
              {theme === "dark" ? <Sun size={14} /> : <Moon size={14} />}
            </button>
            <button className="btn" onClick={loadAll}><RefreshCw size={13} /></button>
            <button className={estopActive ? "btn btn-ok" : "btn btn-estop"} onClick={handleToggleEstop}>
              <OctagonAlert size={14} /> {estopActive ? "Reset STOP" : "E-STOP"}
            </button>
          </div>
        </header>

        <main className="mc-scroll">
          {/* ============== MAIN: CONTINUOUS AUTONOMOUS AGENT STREAM ============== */}
          {view === "assistant" && (
            <div className="stream-wrap">
              {turns.length === 0 && (
                <div className="welcome-hero">
                  <div className="row" style={{ marginBottom: 8 }}>
                    <span className="tag tag-info"><Sparkles size={11} /> 15 Specialized Agents</span>
                    <span className="tag tag-ok">Continuous Multi-Task</span>
                  </div>
                  <h1 className="hero-title">What should ORCHESTRA execute next?</h1>
                  <p className="hero-sub">
                    Give one voice or text instruction with multiple chained actions — I open apps, wait for focus, type text, analyze CSVs, generate Excel charts & Word reports, and remember context so you can keep instructing continuously.
                  </p>
                  <div className="prompt-grid">
                    {[
                      { icon: <Terminal size={16} />, title: "Open Notepad & write notes", sub: "Chains launch → wait focus → real typing", cmd: "open notepad and write Meeting Notes: Project review at 4 PM" },
                      { icon: <Zap size={16} />, title: "Multi-app chain + screenshot", sub: "Notepad → Calculator → Live Screen", cmd: "open notepad and write Hello from Orchestra and then open calculator and then take a screenshot" },
                      { icon: <FileSpreadsheet size={16} />, title: "Analyze CSVs → Excel + Word", sub: "Monthly totals, charts & output folder", cmd: "Find the CSV files in my selected project folder, analyse them, create an Excel workbook with useful charts, generate a Word summary, and save both files in a new output folder." },
                      { icon: <Activity size={16} />, title: "Check PC status & windows", sub: "Live telemetry + visible shell inspection", cmd: "check system info and then list windows" },
                    ].map((p) => (
                      <button key={p.title} className="prompt-card" onClick={() => sendCommand(p.cmd)}>
                        <div className="ico-box">{p.icon}</div>
                        <div>
                          <div style={{ fontWeight: 700, fontSize: 12.5 }}>{p.title}</div>
                          <div className="small muted" style={{ marginTop: 2 }}>{p.sub}</div>
                        </div>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {turns.map((t) =>
                t.role === "user" ? (
                  <div key={t.id} className="msg-user">{t.text}</div>
                ) : (
                  <div key={t.id} className="msg-agent">
                    <div className="row" style={{ justifyContent: "space-between", flexWrap: "wrap", gap: 6 }}>
                      <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
                        <span className={tagClass(t.verified === false ? "FAILED" : "COMPLETED")}>
                          {t.verified === false ? "FAILED" : t.mode || "agent"}
                        </span>
                        {t.failure_category && t.failure_category !== "none" && (
                          <span className={t.failure_category === "llm_unconfigured" ? "tag tag-warn" : "tag tag-bad"}>
                            {t.failure_category}
                          </span>
                        )}
                        {t.generation_source && t.generation_source !== "none" && (
                          <span className={t.generation_source.startsWith("llm:") ? "tag tag-ok" : "tag tag-warn"} title="Content generation provider">
                            {t.generation_source.startsWith("llm:") ? `AI: ${t.generation_source.slice(4)}` : "Template Fallback (no LLM key)"}
                          </span>
                        )}
                        {t.duration_ms !== undefined && <span className="mono small muted tabular">{t.duration_ms} ms</span>}
                        {t.active_app && <span className="tag tag-info">{t.active_app}</span>}
                      </div>
                      <div className="row" style={{ gap: 6 }}>
                        {(t.mode === "type" || t.mode === "generated_type" || t.mode === "shortcut") && (
                          <button className="dock-link-btn" onClick={() => sendCommand("undo")} title="Undo last action">Undo</button>
                        )}
                        <span className="small muted mono tabular">{t.ts}</span>
                      </div>
                    </div>
                    <div style={{ fontSize: 13.5, lineHeight: 1.55, color: "var(--text)" }}>{t.text}</div>

                    {t.screenshotUrl && <img src={t.screenshotUrl} alt="Captured screen" className="shot-img" />}

                    {(t.agent_trace || []).length > 0 && (
                      <div className="trace-drawer">
                        <button
                          className="trace-toggle"
                          onClick={() => setExpandedTraces((prev) => ({ ...prev, [t.id]: !prev[t.id] }))}
                        >
                          <span className="row" style={{ gap: 6 }}>
                            {expandedTraces[t.id] ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                            <span>Inspect trace</span>
                            <span className="mono muted" style={{ fontSize: 10.5 }}>({t.agent_trace!.length} steps)</span>
                          </span>
                          <span className="mono muted tabular" style={{ fontSize: 10.5 }}>
                            {t.agent_trace!.reduce((s: number, tr: any) => s + (tr.duration_ms || 0), 0)}ms total
                          </span>
                        </button>
                        {expandedTraces[t.id] && (
                          <div className="trace-timeline">
                            {t.agent_trace!.map((tr: any, idx: number) => (
                              <div key={idx} className="trace-item">
                                <div className="row" style={{ gap: 8, minWidth: 0 }}>
                                  <span className={`trace-dot ${tr.status === "FAILED" ? "bad" : tr.status === "WARNING" ? "warn" : ""}`} />
                                  <strong className="mono small" style={{ flexShrink: 0 }}>{tr.agent}</strong>
                                  <span className="muted small" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{tr.detail}</span>
                                </div>
                                <span className="mono small muted tabular" style={{ flexShrink: 0 }}>{tr.duration_ms}ms</span>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    )}

                    {t.live?.output_folder && (
                      <div className="row" style={{ justifyContent: "space-between", background: "var(--ok-soft)", padding: "8px 12px", borderRadius: 10, border: "1px solid rgba(16,185,129,0.3)" }}>
                        <span className="small mono" style={{ color: "#34d399" }}>Saved in: {t.live.output_folder}</span>
                        <button className="btn btn-ok btn-sm" onClick={() => setView("workflow")}>Open Artifacts</button>
                      </div>
                    )}
                  </div>
                )
              )}

              {busy && (
                <div className="msg-agent">
                  <div className="row"><span className="led" /><strong>Agents executing continuously…</strong>{injectedCount > 0 && <span className="tag tag-warn">+{injectedCount} queued</span>}</div>
                  <div className="small muted">You can type or speak an extra instruction right now to inject it into the running loop!</div>
                </div>
              )}

              <div ref={bottomRef} />
            </div>
          )}

          {/* ============== BATCH WORKFLOWS ============== */}
          {view === "workspace" && (
            <div className="grid-2">
              <div className="card stack">
                <div className="card-head">Launch Autonomous Multi-Agent Workflow</div>
                <div><label className="label">Title</label><input className="field" value={taskTitle} onChange={(e) => setTaskTitle(e.target.value)} /></div>
                <div><label className="label">Instruction</label><textarea className="textarea" value={instruction} onChange={(e) => setInstruction(e.target.value)} /></div>
                <div>
                  <label className="label">Authorized Project Folder</label>
                  <div className="row" style={{ flexWrap: "nowrap" }}>
                    <input className="field" value={folderScope} onChange={(e) => setFolderScope(e.target.value)} placeholder="C:\path\to\project" />
                    <button className="btn" onClick={() => handlePickFolder(setFolderScope)}><FolderOpen size={14} /></button>
                  </div>
                </div>
                <div><label className="label">Recipient Email (optional)</label><input className="field" value={recipientEmail} onChange={(e) => setRecipientEmail(e.target.value)} placeholder="guide@university.edu" /></div>
                <label className="row small"><input type="checkbox" className="checkbox" checked={openExplorer} onChange={(e) => setOpenExplorer(e.target.checked)} /> Open authorized folder in File Explorer</label>
                <label className="row small"><input type="checkbox" className="checkbox" checked={useRagContext} onChange={(e) => setUseRagContext(e.target.checked)} /> Inject RAG knowledge citations</label>
                <button className="btn btn-primary" disabled={runningWf} onClick={handleExecuteBatch}><Play size={14} /> {runningWf ? "Running Pipeline…" : "Execute Workflow"}</button>
              </div>
              <div className="card stack">
                <div className="card-head">Authorized Project Folders ({scopes.length})</div>
                <div className="row" style={{ flexWrap: "nowrap" }}>
                  <input className="field" value={newScopePath} onChange={(e) => setNewScopePath(e.target.value)} placeholder="C:\Users\...\ProjectFolder" />
                  <button className="btn btn-primary" onClick={async () => {
                    if (!newScopePath.trim()) return;
                    const r = await apiFetch("/api/v1/security/folder-scopes", { method: "POST", body: JSON.stringify({ path: newScopePath, label: "Project", allow_read: true, allow_write: true }) });
                    setFolderScope(r.path); setRagFolder(r.path); setNewScopePath(""); notify(`Authorized ${r.path}`); loadAll();
                  }}>Authorize</button>
                </div>
                {scopes.map((s) => (
                  <div key={s.id} className="row small" style={{ justifyContent: "space-between", borderBottom: "1px solid var(--line)", paddingBottom: 6 }}>
                    <span className="mono">{s.path}</span>
                    <button className="btn" onClick={() => { setFolderScope(s.path); setRagFolder(s.path); }}>Select</button>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* ============== WORKFLOW DAG ============== */}
          {view === "workflow" && (
            <div className="stack">
              <div className="card row" style={{ justifyContent: "space-between" }}>
                <select className="select" style={{ maxWidth: 360 }} value={selectedWfId || ""} onChange={(e) => setSelectedWfId(e.target.value)}>
                  {workflows.map((w) => <option key={w.id} value={w.id}>{w.title} — {w.status}</option>)}
                </select>
                {wfDetail && (
                  <div className="row">
                    <span className={tagClass(wfDetail.status)}>{wfDetail.status}</span>
                    {wfDetail.status === "RUNNING" && <button className="btn btn-warn" onClick={() => apiFetch(`/api/v1/workflows/${wfDetail.id}/pause`, { method: "POST" }).then(() => loadWfDetail(wfDetail.id))}><Pause size={12} /> Pause</button>}
                    {wfDetail.status === "PAUSED" && <button className="btn btn-ok" onClick={() => apiFetch(`/api/v1/workflows/${wfDetail.id}/resume`, { method: "POST" }).then(() => loadWfDetail(wfDetail.id))}><Play size={12} /> Resume</button>}
                    <button className="btn" onClick={() => apiFetch(`/api/v1/workflows/${wfDetail.id}/replay`, { method: "POST" }).then((r) => { setSelectedWfId(r.workflow_id); loadAll(); })}>Replay</button>
                  </div>
                )}
              </div>
              {liveWf && (
                <div className="card stack">
                  <div className="row" style={{ justifyContent: "space-between" }}>
                    <strong>Verified Progress: {liveWf.progress_pct}%</strong>
                    <span className="small muted">{liveWf.counts?.completed ?? 0}/{liveWf.counts?.total ?? 0} steps</span>
                  </div>
                  <div className="bar-track"><div className="bar-fill" style={{ width: `${liveWf.progress_pct ?? 0}%` }} /></div>
                  {liveWf.output_folder && <div className="small mono" style={{ color: "#34d399" }}>Output: {liveWf.output_folder}</div>}
                </div>
              )}
              {wfDetail && (
                <>
                  <div className="card"><div className="card-head">Execution Graph (DAG)</div><WorkflowDAG graph={wfDetail.graph} /></div>
                  <div className="grid-2">
                    <div className="card">
                      <div className="card-head">Verified Artifacts</div>
                      <table><tbody>{(wfDetail.artifacts || []).map((a: any) => <tr key={a.id}><td><b>{a.file_name}</b></td><td><span className={tagClass(a.validation_status)}>{a.validation_status}</span></td><td><button className="btn btn-primary" onClick={() => downloadAuthenticatedFile(`/api/v1/artifacts/${a.id}/download`, a.file_name)}><Download size={12} /> Get</button></td></tr>)}</tbody></table>
                    </div>
                    <div className="card">
                      <div className="card-head">A2A Collaboration Log</div>
                      <table><tbody>{(wfDetail.a2a_messages || []).map((m: any) => <tr key={m.id}><td className="mono small">{m.from_agent} → {m.to_agent}</td><td>{m.summary}</td></tr>)}</tbody></table>
                    </div>
                  </div>
                  <div className="card"><div className="card-head">Replay Events ({wfHistory.length})</div><table><tbody>{wfHistory.map((h) => <tr key={h.id}><td className="mono">#{h.seq_no}</td><td className="mono">{h.event_type}</td><td>{h.actor}</td></tr>)}</tbody></table></div>
                </>
              )}
            </div>
          )}

          {/* ============== 12 AI AGENTS ============== */}
          {view === "agents" && (
            <div className="stack">
              <div className="grid-3">
                {agents.map((a) => (
                  <div key={a.code} className="card stack" style={{ gap: 8 }}>
                    <div className="row" style={{ justifyContent: "space-between" }}>
                      <strong>{a.name}</strong>
                      <span className={a.is_enabled ? "tag tag-ok" : "tag tag-bad"}>{a.is_enabled ? "ONLINE" : "OFF"}</span>
                    </div>
                    <div className="small muted">{a.role_description}</div>
                    <div className="row"><span className="tag mono">{a.code}</span><span className="tag">{a.config.max_iterations} iter</span><span className="tag">{a.config.timeout_seconds}s</span></div>
                  </div>
                ))}
              </div>
              <div className="card">
                <div className="card-head">Execution History ({agentExecs.length})</div>
                <table><tbody>{agentExecs.slice(0, 25).map((e) => <tr key={e.id}><td className="mono">{e.agent_code}</td><td>{e.input_summary}</td><td><span className={tagClass(e.status)}>{e.status}</span></td><td className="mono">{e.duration_ms}ms</td></tr>)}</tbody></table>
              </div>
            </div>
          )}

          {/* ============== DESKTOP MONITOR ============== */}
          {view === "desktop" && (
            <div className="stack">
              <div className="card row" style={{ justifyContent: "space-between" }}>
                <div className="row">
                  <button className="btn btn-primary" onClick={() => sendCommand("take screenshot")}><Camera size={13} /> Screenshot</button>
                  <button className="btn" onClick={() => sendCommand("list windows")}><Monitor size={13} /> Refresh Windows</button>
                  <button className="btn" onClick={() => sendCommand("volume up")}>Vol +</button>
                  <button className="btn" onClick={() => sendCommand("mute")}>Mute</button>
                </div>
                <span className={desktopStatus?.interactive_desktop ? "tag tag-ok" : "tag tag-warn"}>{desktopStatus?.desktop_name || "win32"}</span>
              </div>
              <div className="grid-2">
                <div className="card stack">
                  <div className="card-head">Clipboard & URL</div>
                  <div className="row" style={{ flexWrap: "nowrap" }}>
                    <input className="field" value={urlInput} onChange={(e) => setUrlInput(e.target.value)} placeholder="github.com" />
                    <button className="btn btn-primary" onClick={() => sendCommand(`go to ${urlInput}`)}>Open</button>
                  </div>
                  <div className="row" style={{ flexWrap: "nowrap" }}>
                    <input className="field" value={clipText} onChange={(e) => setClipText(e.target.value)} placeholder="Clipboard…" />
                    <button className="btn" onClick={() => apiFetch("/api/v1/desktop/clipboard", { method: "POST", body: JSON.stringify({ text: clipText }) }).then(() => notify("Copied"))}>Set</button>
                    <button className="btn" onClick={() => apiFetch("/api/v1/desktop/clipboard").then((r) => setClipText(r.text || ""))}>Read</button>
                  </div>
                </div>
                <div className="card"><div className="card-head">Live Screen</div>{screenshotUrl ? <img src={screenshotUrl} alt="Desktop" className="shot-img" /> : <div className="empty">No snapshot yet.</div>}</div>
              </div>
              {desktopWindows && (
                <div className="card">
                  <div className="card-head">Visible Windows ({desktopWindows.count})</div>
                  <table><tbody>{(desktopWindows.windows || []).slice(0, 25).map((w: any) => (
                    <tr key={w.hwnd}>
                      <td>{w.title}</td><td className="mono small">{w.pid}</td>
                      <td className="row">
                        <button className="btn" onClick={() => apiFetch("/api/v1/desktop/window-action", { method: "POST", body: JSON.stringify({ hwnd: w.hwnd, action: "focus" }) })}>Focus</button>
                        <button className="btn" onClick={() => apiFetch("/api/v1/desktop/window-action", { method: "POST", body: JSON.stringify({ hwnd: w.hwnd, action: "minimize" }) })}><Minimize2 size={12} /></button>
                        <button className="btn" onClick={() => apiFetch("/api/v1/desktop/window-action", { method: "POST", body: JSON.stringify({ hwnd: w.hwnd, action: "maximize" }) })}><Maximize2 size={12} /></button>
                        <button className="btn btn-bad" onClick={() => apiFetch("/api/v1/desktop/window-action", { method: "POST", body: JSON.stringify({ hwnd: w.hwnd, action: "close" }) }).then(() => sendCommand("list windows"))}><X size={12} /></button>
                      </td>
                    </tr>
                  ))}</tbody></table>
                </div>
              )}
              <div className="card"><div className="card-head">Action Log ({desktopActions.length})</div><table><tbody>{desktopActions.slice(0, 15).map((a) => <tr key={a.id}><td className="mono">{a.action_type}</td><td>{a.target_app}</td><td><span className={tagClass(a.verified ? "OK" : "FAILED")}>{a.status}</span></td><td className="mono">{a.duration_ms}ms</td></tr>)}</tbody></table></div>
            </div>
          )}

          {/* ============== RAG ============== */}
          {view === "rag" && (
            <div className="stack">
              <div className="grid-2">
                <div className="card stack">
                  <div className="card-head">RAG Knowledge Query <span className="tag tag-ok">{ragDocs.total_documents} docs · {ragDocs.total_chunks} chunks</span></div>
                  <div className="row" style={{ flexWrap: "nowrap" }}>
                    <input className="field" value={ragQuestion} onChange={(e) => setRagQuestion(e.target.value)} onKeyDown={(e) => e.key === "Enter" && apiFetch("/api/v1/rag/query", { method: "POST", body: JSON.stringify({ question: ragQuestion }) }).then(setRagAnswer)} placeholder="Ask anything across your indexed files…" />
                    <button className="btn btn-primary" onClick={() => apiFetch("/api/v1/rag/query", { method: "POST", body: JSON.stringify({ question: ragQuestion }) }).then(setRagAnswer)}><Search size={13} /> Ask</button>
                  </div>
                  {ragAnswer && <><span className="tag tag-ok" style={{ alignSelf: "flex-start" }}>{ragAnswer.answer_mode}</span><pre className="codebox">{ragAnswer.answer}</pre>{(ragAnswer.citations || []).map((c: any, i: number) => <div key={i} className="card" style={{ padding: 10 }}><div className="row" style={{ justifyContent: "space-between" }}><b>{c.file_name} #{c.chunk_index}</b><span className="tag tag-info">{c.score}</span></div><div className="small muted">{c.snippet}</div></div>)}</>}
                </div>
                <div className="stack">
                  <div className="card stack"><div className="card-head">Index Authorized Folder</div><input className="field" value={ragFolder} onChange={(e) => setRagFolder(e.target.value)} /><button className="btn btn-primary" onClick={async () => { const r = await apiFetch("/api/v1/rag/index-folder", { method: "POST", body: JSON.stringify({ folder_path: ragFolder }) }); notify(`Indexed ${r.indexed_documents} docs`); loadAll(); }}>Index Folder</button></div>
                  <div className="card stack"><div className="card-head">Add Direct Note</div><input className="field" value={ragNoteTitle} onChange={(e) => setRagNoteTitle(e.target.value)} placeholder="Title" /><textarea className="textarea" value={ragNoteBody} onChange={(e) => setRagNoteBody(e.target.value)} /><button className="btn" onClick={async () => { await apiFetch("/api/v1/rag/notes", { method: "POST", body: JSON.stringify({ title: ragNoteTitle, content: ragNoteBody }) }); setRagNoteTitle(""); setRagNoteBody(""); loadAll(); }}><Plus size={13} /> Save Note</button></div>
                </div>
              </div>
              <div className="card"><table><thead><tr><th>File</th><th>Type</th><th>Chunks</th><th></th></tr></thead><tbody>{ragDocs.documents.map((d: any) => <tr key={d.id}><td><b>{d.file_name}</b></td><td className="mono">{d.file_type}</td><td>{d.chunk_count}</td><td><button className="btn btn-bad" onClick={() => apiFetch(`/api/v1/rag/documents/${d.id}`, { method: "DELETE" }).then(loadAll)}><Trash2 size={12} /></button></td></tr>)}</tbody></table></div>
            </div>
          )}

          {/* ============== APPROVALS ============== */}
          {view === "approvals" && (
            <div className="stack">
              {approvals.length === 0 ? <div className="card empty">No pending approvals.</div> : approvals.map((a) => (
                <div key={a.id} className="card stack">
                  <div className="row" style={{ justifyContent: "space-between" }}><div className="row"><span className={tagClass(a.risk_level)}>{a.risk_level} RISK</span><strong>{a.action_type}</strong><span className="muted">→ {a.affected_resource}</span></div><span className={tagClass(a.status)}>{a.status}</span></div>
                  <pre className="codebox">{JSON.stringify(a.preview, null, 2)}</pre>
                  {a.status === "PENDING" && <div className="row"><button className="btn btn-ok" onClick={() => handleApproval(a.id, "APPROVED")}><CheckCircle2 size={13} /> Approve</button><button className="btn btn-warn" onClick={() => { setEditingApproval(a); setEditTo(a.proposed_payload?.to || ""); setEditSubj(a.proposed_payload?.subject || ""); setEditBody(a.proposed_payload?.body || ""); }}><Edit3 size={13} /> Modify</button><button className="btn btn-bad" onClick={() => handleApproval(a.id, "REJECTED")}><XCircle size={13} /> Reject</button></div>}
                </div>
              ))}
            </div>
          )}

          {/* ============== MICROSERVICES ============== */}
          {view === "architecture" && (
            <div className="stack">
              <div className="card row" style={{ justifyContent: "space-between" }}><div><strong>15 Logical Microservices (Services A–O)</strong><div className="small muted">Mode: {arch?.deployment_mode} · Events: {arch?.broker_events_seen ?? 0} · DLQ: {arch?.broker_dlq ?? 0}</div></div><span className="tag tag-ok">{arch?.services?.length ?? 15} / 15 ONLINE</span></div>
              {(["Client", "Edge", "Intelligence", "Execution", "Governance"] as const).map((layer) => (
                <div key={layer} className="card">
                  <div className="card-head">{layer} Plane</div>
                  <div className="grid-3">{(arch?.services || []).filter((s: any) => s.layer === layer).map((s: any) => (
                    <div key={s.code} style={{ background: "var(--card-2)", border: "1px solid var(--line)", borderRadius: 11, padding: 12 }}>
                      <div className="row" style={{ justifyContent: "space-between" }}><b>{s.code}. {s.name}</b><span className={tagClass(s.status)}>{s.status}</span></div>
                      <div className="small muted" style={{ marginTop: 4 }}>{s.owns}</div>
                      <div className="mono small muted" style={{ marginTop: 5 }}>:{s.port} · {s.protocol}</div>
                    </div>
                  ))}</div>
                </div>
              ))}
            </div>
          )}

          {/* ============== REMAINING ENTERPRISE VIEWS ============== */}
          {view === "history" && (
            <div className="stack">
              <div className="card"><input className="field" style={{ maxWidth: 300 }} value={wfSearch} onChange={(e) => setWfSearch(e.target.value)} placeholder="Search runs…" /></div>
              <div className="card"><table><tbody>{filteredWfs.map((w) => <tr key={w.id}><td><b>{w.title}</b></td><td><span className={tagClass(w.status)}>{w.status}</span></td><td className="mono">{w.duration_ms}ms</td><td><button className="btn" onClick={() => { setSelectedWfId(w.id); setView("workflow"); }}>Inspect</button></td></tr>)}</tbody></table></div>
            </div>
          )}

          {view === "memory" && (
            <div className="stack">
              <div className="grid-2">
                <div className="card stack"><div className="card-head">Search Memory</div><div className="row" style={{ flexWrap: "nowrap" }}><input className="field" value={memQuery} onChange={(e) => setMemQuery(e.target.value)} /><button className="btn btn-primary" onClick={() => apiFetch("/api/v1/memory/search", { method: "POST", body: JSON.stringify({ query: memQuery }) }).then(setMemResults)}>Go</button></div>{memResults && <pre className="codebox">{JSON.stringify(memResults, null, 2)}</pre>}</div>
                <div className="card stack"><div className="card-head">Save Memory</div><select className="select" value={memLayer} onChange={(e) => setMemLayer(e.target.value)}><option value="LONG_TERM">LONG_TERM</option><option value="SEMANTIC">SEMANTIC</option><option value="EPISODIC">EPISODIC</option><option value="SHORT_TERM">SHORT_TERM</option></select><input className="field" value={memContent} onChange={(e) => setMemContent(e.target.value)} /><button className="btn btn-primary" onClick={async () => { await apiFetch("/api/v1/memory", { method: "POST", body: JSON.stringify({ layer: memLayer, content: memContent }) }); setMemContent(""); loadAll(); }}>Save</button></div>
              </div>
              <div className="card"><table><tbody>{memory.map((m) => <tr key={m.id}><td><span className="tag">{m.layer}</span></td><td>{m.content}</td><td><button className="btn btn-bad" onClick={() => apiFetch(`/api/v1/memory/${m.id}`, { method: "DELETE" }).then(loadAll)}><Trash2 size={12} /></button></td></tr>)}</tbody></table></div>
            </div>
          )}

          {view === "tools" && (
            <div className="stack">
              <div className="card row">{["ALL", ...Array.from(new Set(tools.map((t) => t.category)))].map((c) => <button key={c} className={`btn ${toolCat === c ? "btn-primary" : ""}`} onClick={() => setToolCat(c)}>{c}</button>)}</div>
              <div className="card"><table><thead><tr><th>Tool</th><th>Risk</th><th>Permission</th><th>Description</th></tr></thead><tbody>{filteredTools.map((t) => <tr key={t.id}><td className="mono">{t.tool_id}</td><td><span className={tagClass(t.risk_level)}>{t.risk_level}</span></td><td className="mono small">{t.required_permission}</td><td>{t.description}</td></tr>)}</tbody></table></div>
              <div className="card"><div className="card-head">Recent Dispatches ({toolExecs.length})</div><table><tbody>{toolExecs.slice(0, 15).map((e) => <tr key={e.id}><td className="mono">{e.tool_id}</td><td className="mono">{e.agent_code}</td><td><span className={tagClass(e.status)}>{e.status}</span></td><td className="mono">{e.duration_ms}ms</td></tr>)}</tbody></table></div>
            </div>
          )}

          {view === "agent_config" && (
            <div className="card"><table><thead><tr><th>Agent</th><th>Iter</th><th>Timeout</th><th>Budget</th><th></th></tr></thead><tbody>{agents.map((a) => <tr key={a.code}><td><b>{a.name}</b></td><td className="mono">{a.config.max_iterations}</td><td className="mono">{a.config.timeout_seconds}s</td><td className="mono">${a.config.budget_usd}</td><td className="row"><button className="btn" onClick={() => setEditingAgent({ ...a, draft: { ...a.config } })}><Edit3 size={12} /> Edit</button><button className="btn" onClick={() => apiFetch(`/api/v1/agents/${a.code}/config`, { method: "PATCH", body: JSON.stringify({ is_enabled: !a.is_enabled }) }).then(loadAll)}>{a.is_enabled ? "Disable" : "Enable"}</button></td></tr>)}</tbody></table></div>
          )}

          {view === "security" && (
            <div className="stack">
              <PrivacyPanel toast={notify} />
              <div className="card row" style={{ justifyContent: "space-between" }}>
                <div><strong>Enable Full Windows Desktop Control</strong><div className="small muted">Grants launch, focus, capture, and typing across all allowlisted Windows apps. E-STOP and user takeover always override.</div></div>
                <button className="btn btn-primary" onClick={async () => { const r = await apiFetch("/api/v1/security/grant-full-desktop", { method: "POST", body: JSON.stringify({ allow_input: true }) }); notify(`Enabled ${r.updated_apps} apps`); loadAll(); }}>Enable All</button>
              </div>
              <div className="grid-2">
                <div className="card stack"><div className="card-head">Authorized Folders</div>{scopes.map((s) => <div key={s.id} className="row" style={{ justifyContent: "space-between" }}><span className="mono small">{s.path}</span><button className="btn btn-bad" onClick={() => apiFetch(`/api/v1/security/folder-scopes/${s.id}`, { method: "DELETE" }).then(loadAll)}>Revoke</button></div>)}<div className="row" style={{ flexWrap: "nowrap" }}><input className="field" value={newScopePath} onChange={(e) => setNewScopePath(e.target.value)} placeholder="Folder path…" /><button className="btn btn-primary" onClick={async () => { await apiFetch("/api/v1/security/folder-scopes", { method: "POST", body: JSON.stringify({ path: newScopePath, label: "Authorized", allow_read: true, allow_write: true }) }); setNewScopePath(""); loadAll(); }}>Grant</button></div></div>
                <div className="card stack"><div className="card-head">Add Allowlisted App</div><input className="field" value={newAppName} onChange={(e) => setNewAppName(e.target.value)} placeholder="App name" /><input className="field" value={newAppExe} onChange={(e) => setNewAppExe(e.target.value)} placeholder="Executable" /><button className="btn btn-primary" onClick={async () => { await apiFetch("/api/v1/security/app-permissions", { method: "POST", body: JSON.stringify({ app_name: newAppName, executable_path: newAppExe, allow_launch: true, allow_focus: true, allow_capture: true, allow_input: true }) }); setNewAppName(""); setNewAppExe(""); loadAll(); }}>Add App</button></div>
              </div>
              <div className="card"><table><thead><tr><th>App</th><th>Exe</th><th>On</th><th>Launch</th><th>Focus</th><th>Input</th><th>Cap</th><th></th></tr></thead><tbody>{appPerms.map((p) => <tr key={p.id}><td><b>{p.app_name}</b></td><td className="mono small">{p.executable_path}</td>{(["is_enabled", "allow_launch", "allow_focus", "allow_input", "allow_capture"] as const).map((f) => <td key={f}><input type="checkbox" className="checkbox" checked={Boolean(p[f])} onChange={(e) => apiFetch(`/api/v1/security/app-permissions/${p.id}`, { method: "PATCH", body: JSON.stringify({ [f]: e.target.checked }) }).then(loadAll)} /></td>)}<td><button className="btn btn-bad" onClick={() => apiFetch(`/api/v1/security/app-permissions/${p.id}`, { method: "DELETE" }).then(loadAll)}><Trash2 size={12} /></button></td></tr>)}</tbody></table></div>
            </div>
          )}

          {view === "analytics" && (
            <div className="grid-2">
              <div className="card"><div className="card-head">Workflow Status Distribution</div><StatusDonut counts={summary?.workflows_by_status || {}} /></div>
              <div className="card"><div className="card-head">Agent Avg Latency</div><HorizontalBars items={latencyBars} unit=" ms" /></div>
            </div>
          )}

          {view === "audit" && (
            <div className="stack">
              <div className="card row" style={{ justifyContent: "space-between" }}><input className="field" style={{ maxWidth: 260 }} value={auditFilter} onChange={(e) => setAuditFilter(e.target.value)} placeholder="Filter…" /><div className="row">{auditVerify && <span className={auditVerify.valid ? "tag tag-ok" : "tag tag-bad"}>{auditVerify.valid ? `VERIFIED (${auditVerify.checked})` : "TAMPERED"}</span>}<button className="btn btn-primary" onClick={() => apiFetch("/api/v1/audit/verify").then(setAuditVerify)}>Verify Hash Chain</button></div></div>
              <div className="card"><table><tbody>{filteredAudit.map((ev) => <tr key={ev.id}><td className="small muted">{new Date(ev.created_at).toLocaleTimeString()}</td><td className="mono">{ev.event_type}</td><td className="mono small">{ev.actor_id.slice(0, 12)}</td><td><span className={tagClass(ev.outcome)}>{ev.outcome}</span></td><td className="mono small">{ev.entry_hash.slice(0, 12)}…</td></tr>)}</tbody></table></div>
            </div>
          )}

          {view === "live_control" && <LiveControlView toast={notify} />}

          {view === "voice_console" && (
            <VoiceConsoleView
              listening={listening}
              interimText={interimText}
              handsFree={handsFree}
              speakReplies={speakReplies}
              busy={busy}
              activeApp={activeApp}
              turns={turns}
              onToggleMic={toggleVoice}
              onToggleHandsFree={() => setHandsFree((h) => !h)}
              onToggleSpeak={() => setSpeakReplies((s) => !s)}
              onStopSpeech={() => window.speechSynthesis?.cancel?.()}
              onRunCommand={sendCommand}
            />
          )}

          {view === "connection" && <DesktopConnectionView toast={notify} />}

          {view === "observation" && <ScreenObservationView toast={notify} />}

          {view === "overlays" && <OverlaySettingsView toast={notify} />}

          {view === "files" && <GeneratedFilesView toast={notify} />}

          {view === "providers" && <ProvidersView />}

          {view === "voice_settings" && (
            <VoiceSettingsView
              handsFree={handsFree}
              speakReplies={speakReplies}
              onToggleHandsFree={() => setHandsFree((h) => !h)}
              onToggleSpeak={() => setSpeakReplies((s) => !s)}
              toast={notify}
            />
          )}

          {view === "shortcuts" && <ShortcutsView toast={notify} />}

          {view === "appearance" && <AppearanceView theme={theme} onToggleTheme={() => setTheme((t) => (t === "dark" ? "light" : "dark"))} />}

          {view === "notifications" && (
            <NotificationsView
              notifications={notifications}
              onMarkAllRead={() => apiFetch("/api/v1/notifications/read-all", { method: "POST" }).then(loadAll)}
            />
          )}

          {view === "settings" && (
            <div className="stack">
              <PrivacyPanel toast={notify} />
              <div className="card stack"><div className="card-head">Save Setting</div><div className="grid-2"><input className="field" value={newSettingKey} onChange={(e) => setNewSettingKey(e.target.value)} placeholder="key" /><input className="field mono" value={newSettingVal} onChange={(e) => setNewSettingVal(e.target.value)} placeholder='{"enabled": true}' /></div><button className="btn btn-primary" style={{ alignSelf: "flex-start" }} onClick={async () => { await apiFetch("/api/v1/settings", { method: "PATCH", body: JSON.stringify({ key: newSettingKey, value: JSON.parse(newSettingVal) }) }); setNewSettingKey(""); loadAll(); }}><Save size={13} /> Save</button></div>
              <div className="card"><pre className="codebox">{JSON.stringify({ health, settings: settingsList }, null, 2)}</pre></div>
            </div>
          )}
        </main>

        {/* Unified Clean Bottom Dock (Voice FSM + Cancelable Low-Conf Toast + Chips + Diagnostics + Waveform) */}
        <footer className="composer-dock">
          <div className="composer-inner">
            {pendingCommit && (
              <div className="commit-toast">
                <span className="small">
                  Low-confidence / ambiguous ({Math.round(pendingCommit.confidence * 100)}%): <strong>"{pendingCommit.text}"</strong>
                </span>
                <div className="row" style={{ gap: 6 }}>
                  <button
                    className="btn btn-sm"
                    onClick={() => {
                      clearTimeout(pendingCommit.timer);
                      setPendingCommit(null);
                      setVoiceFsm(listening ? "LISTENING" : "IDLE");
                    }}
                  >
                    Cancel
                  </button>
                  <button
                    className="btn btn-primary btn-sm"
                    onClick={() => {
                      const txt = pendingCommit.text;
                      clearTimeout(pendingCommit.timer);
                      setPendingCommit(null);
                      sendCommand(txt);
                    }}
                  >
                    Run now
                  </button>
                </div>
              </div>
            )}

            <div className="chip-row">
              {[
                { label: "Notepad + Leave App", cmd: "open notepad and write a leave application to my HR" },
                { label: "Tile Chrome + Notepad", cmd: "arrange chrome and notepad side by side" },
                { label: "Show Numbers", cmd: "show numbers" },
                { label: "Close popup", cmd: "close popup" },
                { label: "Screenshot", cmd: "take screenshot" },
              ].map((c) => (
                <button key={c.label} className="quick-chip" onClick={() => sendCommand(c.cmd)}>{c.label}</button>
              ))}
            </div>

            <div className="dock-meta-row">
              <div className="row" style={{ gap: 8, minWidth: 0 }}>
                <span className={`dock-status-pill ${listening ? "listening" : busy ? "busy" : ""}`}>
                  {listening ? (
                    <span className="wave-bars" aria-hidden="true"><i /><i /><i /><i /></span>
                  ) : (
                    <span className="led" style={{ width: 6, height: 6, background: busy ? "var(--warn)" : "var(--ok)" }} />
                  )}
                  <span className="mono" style={{ fontSize: 10 }}>{pendingCount > 0 && voiceFsm === "IDLE" ? "APPROVAL" : busy ? voiceFsm : listening ? "LISTENING" : "IDLE"}</span>
                </span>
                {lastConfidence !== null && <span className="mono small muted tabular">{Math.round(lastConfidence * 100)}%</span>}
                {interimText && <span className="small muted" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{interimText}</span>}
                {!interimText && activeApp && <span className="tag tag-info">App: {activeApp}</span>}
              </div>
              <div className="row" style={{ gap: 8, flexShrink: 0 }}>
                <select
                  className="select"
                  style={{ width: "auto", padding: "2px 6px", fontSize: 10.5, borderRadius: 7 }}
                  title="Voice language (Jiwa English / Hinglish / Hindi)"
                  value={sttLang}
                  onChange={(e) => setSttLang(e.target.value as "en-US" | "en-IN" | "hi-IN")}
                >
                  <option value="en-US">EN-US</option>
                  <option value="en-IN">Hinglish (EN-IN)</option>
                  <option value="hi-IN">Hindi (HI-IN)</option>
                </select>
                <label className="dock-toggle">
                  <input type="checkbox" className="checkbox" checked={handsFree} onChange={(e) => setHandsFree(e.target.checked)} />
                  <span>Hands-free</span>
                </label>
                <button className="dock-link-btn" onClick={() => { setDiagOpen((o) => !o); apiFetch("/api/v1/skydive/diagnostics").then(setVoiceDiags).catch(() => {}); }}>
                  {diagOpen ? "Hide Diagnostics" : "Diagnostics"}
                </button>
                {activeApp && (
                  <button className="dock-link-btn" onClick={() => setActiveApp(null)}>Clear context</button>
                )}
                {turns.length > 0 && (
                  <button className="dock-link-btn" onClick={() => sendCommand("undo")}>Undo</button>
                )}
              </div>
            </div>

            {diagOpen && (
              <div className="diag-drawer">
                <div className="row between" style={{ marginBottom: 6 }}>
                  <strong className="small">Voice Diagnostics (Raw STT → Intent → Agent → Allowlist → Verify)</strong>
                  <span className="mono small muted">{voiceDiags.length} recent</span>
                </div>
                {voiceDiags.length === 0 ? (
                  <div className="small muted">No voice/command traces recorded yet.</div>
                ) : (
                  <div className="diag-scroll">
                    <table>
                      <thead><tr><th>Raw STT</th><th>Conf</th><th>Intent</th><th>Agent</th><th>Decision</th><th>Category</th><th>Result</th></tr></thead>
                      <tbody>
                        {voiceDiags.slice(0, 12).map((d, i) => (
                          <tr key={d.run_id || i}>
                            <td className="small" style={{ maxWidth: 180, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{d.raw_stt}</td>
                            <td className="mono small tabular">{d.confidence != null ? `${Math.round(d.confidence * 100)}%` : "—"}</td>
                            <td className="mono small">{d.intent}</td>
                            <td className="mono small">{d.matched_agent}</td>
                            <td className="mono small muted">{d.allowlist_decision}</td>
                            <td><span className={d.failure_category && d.failure_category !== "none" ? "tag tag-warn" : "tag tag-ok"}>{d.failure_category || "none"}</span></td>
                            <td className="mono small tabular">{d.verification} · {d.duration_ms}ms</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            )}

            <div className="composer-box">
              <button className={`mic-btn ${listening ? "live" : ""}`} title={listening ? "Stop listening" : "Start voice control"} onClick={toggleVoice}>
                {listening ? <MicOff size={16} /> : <Mic size={16} />}
              </button>
              <input
                value={cmdInput}
                onChange={(e) => setCmdInput(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && sendCommand(cmdInput)}
                placeholder={busy ? "Inject instruction into running task…" : "Ask ORCHESTRA or chain tasks…"}
              />
              <button className="btn btn-primary" disabled={!cmdInput.trim()} onClick={() => sendCommand(cmdInput)}>
                <Send size={13} /> {busy ? "Inject" : "Execute"}
              </button>
            </div>
          </div>
        </footer>
      </div>

      {/* Right Live Telemetry & Agents Inspector */}
      {showInspector && (
        <aside className="mc-inspector">
          <div className="insp-card insp-compact">
            <div className="insp-title" style={{ marginBottom: 8 }}>
              <span>Windows Host</span>
              <span className="row" style={{ gap: 6 }}>
                {(tel?.ram_percent ?? 0) > 85 && <span className="tag tag-warn">HIGH RAM</span>}
                <span className="led" />
              </span>
            </div>
            <div className="host-stats-bar">
              <div className="host-stat"><span className="host-k">RAM</span><strong className="mono tabular">{Math.round(tel?.ram_percent ?? 0)}%</strong></div>
              <div className="host-stat"><span className="host-k">DISK</span><strong className="mono tabular">{Math.round(tel?.disk_percent ?? 0)}%</strong></div>
              <div className="host-stat"><span className="host-k">CPU</span><strong className="mono tabular">{tel?.cpu_cores ?? 0}c</strong></div>
              <div className="host-stat"><span className="host-k">RES</span><strong className="mono tabular">{tel?.screen_width ? `${tel.screen_width}×${tel.screen_height}` : "—"}</strong></div>
            </div>
            <div className="host-bar-track"><div className="host-bar-fill" style={{ width: `${Math.min(100, tel?.ram_percent ?? 0)}%` }} /></div>
          </div>

          <div className="insp-card insp-compact">
            <div className="insp-title" style={{ marginBottom: 8 }}>Quick Actions</div>
            <div className="quick-grid">
              {[
                { label: "Notepad", cmd: "open notepad" },
                { label: "Calculator", cmd: "open calculator" },
                { label: "Explorer", cmd: "open explorer" },
                { label: "Screenshot", cmd: "take screenshot" },
                { label: "Save", cmd: "save it" },
                { label: "Select All", cmd: "select all" },
                { label: "Undo", cmd: "undo" },
                { label: "Alt+Tab", cmd: "switch window" },
              ].map((q) => (
                <button key={q.label} className="quick-tile" onClick={() => sendCommand(q.cmd)}>
                  <Zap size={11} color="#818cf8" /> {q.label}
                </button>
              ))}
            </div>
          </div>

          <div className="insp-card insp-compact">
            <LiveDesktopPreview compact />
          </div>

          <div className="insp-card insp-compact">
            <div className="insp-title" style={{ marginBottom: 8 }}>
              <span>Agents ({agents.length || 15})</span>
              <span className="tag tag-ok">{agents.filter((a) => a.is_enabled).length} ON</span>
            </div>
            <div className="pill-filter-row">
              {(["All", "Core", "Desktop", "Data"] as const).map((cat) => (
                <button
                  key={cat}
                  className={`pill-filter ${agentCatFilter === cat ? "active" : ""}`}
                  onClick={() => setAgentCatFilter(cat)}
                >
                  {cat}
                </button>
              ))}
            </div>
            <div className="agent-pill-grid">
              {agents
                .filter((a) => agentCatFilter === "All" || (AGENT_CATEGORY[a.code] || "Core") === agentCatFilter)
                .map((a) => (
                  <span
                    key={a.code}
                    className={`agent-pill ${a.is_enabled ? "on" : "off"}`}
                    title={`${a.name} (${a.config.max_iterations} iter · ${a.config.timeout_seconds}s) — ${a.role_description}`}
                  >
                    <span className="agent-pill-dot" />
                    <span className="mono">{a.code}</span>
                  </span>
                ))}
            </div>
          </div>
        </aside>
      )}

      {/* Modals */}
      {editingAgent && (
        <div className="modal-bg" onClick={() => setEditingAgent(null)}>
          <div className="card modal-card stack" onClick={(e) => e.stopPropagation()}>
            <div className="card-head">Edit {editingAgent.name} <button className="btn" onClick={() => setEditingAgent(null)}><X size={13} /></button></div>
            <div className="grid-2">
              <div><label className="label">Max Iterations</label><input className="field" type="number" value={editingAgent.draft.max_iterations} onChange={(e) => setEditingAgent({ ...editingAgent, draft: { ...editingAgent.draft, max_iterations: Number(e.target.value) } })} /></div>
              <div><label className="label">Timeout (s)</label><input className="field" type="number" value={editingAgent.draft.timeout_seconds} onChange={(e) => setEditingAgent({ ...editingAgent, draft: { ...editingAgent.draft, timeout_seconds: Number(e.target.value) } })} /></div>
              <div><label className="label">Budget ($)</label><input className="field" type="number" step="0.1" value={editingAgent.draft.budget_usd} onChange={(e) => setEditingAgent({ ...editingAgent, draft: { ...editingAgent.draft, budget_usd: Number(e.target.value) } })} /></div>
              <div><label className="label">Temperature</label><input className="field" type="number" step="0.1" value={editingAgent.draft.temperature} onChange={(e) => setEditingAgent({ ...editingAgent, draft: { ...editingAgent.draft, temperature: Number(e.target.value) } })} /></div>
            </div>
            <button className="btn btn-primary" onClick={async () => { await apiFetch(`/api/v1/agents/${editingAgent.code}/config`, { method: "PATCH", body: JSON.stringify(editingAgent.draft) }); setEditingAgent(null); loadAll(); }}>Save</button>
          </div>
        </div>
      )}

      {editingApproval && (
        <div className="modal-bg" onClick={() => setEditingApproval(null)}>
          <div className="card modal-card stack" onClick={(e) => e.stopPropagation()}>
            <div className="card-head">Modify & Approve <button className="btn" onClick={() => setEditingApproval(null)}><X size={13} /></button></div>
            <input className="field" value={editTo} onChange={(e) => setEditTo(e.target.value)} />
            <input className="field" value={editSubj} onChange={(e) => setEditSubj(e.target.value)} />
            <textarea className="textarea" value={editBody} onChange={(e) => setEditBody(e.target.value)} />
            <button className="btn btn-primary" onClick={() => handleApproval(editingApproval.id, "MODIFIED", { ...editingApproval.proposed_payload, to: editTo, subject: editSubj, body: editBody })}>Save & Approve</button>
          </div>
        </div>
      )}

      {notifOpen && (
        <div className="modal-bg" onClick={() => setNotifOpen(false)}>
          <div className="card modal-card stack" onClick={(e) => e.stopPropagation()}>
            <div className="card-head">Notifications <div className="row"><button className="btn" onClick={() => apiFetch("/api/v1/notifications/read-all", { method: "POST" }).then(loadAll)}>Read All</button><button className="btn" onClick={() => setNotifOpen(false)}><X size={13} /></button></div></div>
            {notifications.length === 0 ? <div className="empty">No alerts.</div> : notifications.map((n) => (
              <div key={n.id} style={{ borderBottom: "1px solid var(--line)", paddingBottom: 8 }}>
                <span className={tagClass(n.severity)}>{n.severity}</span> <b>{n.title}</b><div className="small muted">{n.message}</div>
              </div>
            ))}
          </div>
        </div>
      )}

      {toast && <div className="toast">{toast}</div>}
    </div>
  );
}
