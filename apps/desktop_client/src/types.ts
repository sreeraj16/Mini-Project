export type JiwaView = "home" | "voice" | "desktop" | "connections" | "tasks" | "activity" | "settings";

export type VoiceFSMState =
  | "IDLE"
  | "LISTENING"
  | "TRANSCRIBING"
  | "PLANNING"
  | "APPROVAL"
  | "EXECUTING"
  | "VERIFYING"
  | "SPOKEN_CONFIRM";

export interface ChatTurn {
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
  numberedControls?: { number: number; text?: string; class_name?: string }[];
  failure_category?: string;
  generation_source?: string;
  llm_configured?: boolean;
  diagnostics?: any;
}

export type ApprovalMode = "hands-free" | "sensitive" | "always";
export type ThemePref = "light" | "dark" | "auto";
export type ShowInPref = "tray" | "taskbar" | "both";
export type WakeMode = "local" | "ai_voice";
export type SttLang = "en-US" | "en-IN" | "hi-IN";

export interface JiwaAccess {
  desktop_control: boolean;
  screen_view: boolean;
  microphone: boolean;
  app_launch: boolean;
  file_access: boolean;
}

export interface JiwaPrefs {
  wake_word_enabled: boolean;
  wake_mode: WakeMode;
  play_gemini_voice_replies: boolean;
  play_chime: boolean;
  speak_typed_replies: boolean;
  approval_mode: ApprovalMode;
  floating_bar_enabled: boolean;
  shortcut: string;
  show_in: ShowInPref;
  open_at_login: boolean;
  theme: ThemePref;
  send_anonymous_diagnostics: boolean;
  stt_lang: SttLang;
  voice_engine: string;
  access: JiwaAccess;
}

export const DEFAULT_JIWA_PREFS: JiwaPrefs = {
  wake_word_enabled: false,
  wake_mode: "local",
  play_gemini_voice_replies: true,
  play_chime: true,
  speak_typed_replies: false,
  approval_mode: "hands-free",
  floating_bar_enabled: true,
  shortcut: "Ctrl Space",
  show_in: "both",
  open_at_login: false,
  theme: "auto",
  send_anonymous_diagnostics: false,
  stt_lang: "en-US",
  voice_engine: "Local speech recognition",
  access: {
    desktop_control: true,
    screen_view: true,
    microphone: true,
    app_launch: true,
    file_access: true,
  },
};

export interface ProviderMeta {
  id: string;
  name: string;
  configured: boolean;
  key_hint: string;
  preset_models: string[];
  requires_key: boolean;
}

export interface ConnectionStatus {
  provider: string;
  display_name: string;
  model: string;
  label_with_model?: string;
  base_url: string;
  configured: boolean;
  key_hint: string;
  approval_mode: ApprovalMode;
  providers: ProviderMeta[];
}

export interface ActivityEvent {
  id: string;
  message: string;
  detail?: string;
  tone?: "accent" | "muted" | "default";
  timestamp: string;
  time: string;
}

export function approvalLabel(mode: ApprovalMode): string {
  if (mode === "sensitive") return "Ask sensitive";
  if (mode === "always") return "Always ask";
  return "Hands-free";
}

export function approvalLongLabel(mode: ApprovalMode): string {
  if (mode === "sensitive") return "Approvals: Sensitive actions";
  if (mode === "always") return "Approvals: Always ask";
  return "Approvals: Never (hands-free)";
}
