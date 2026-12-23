import React, { useState } from "react";
import { ChatTurn, ConnectionStatus, JiwaPrefs, SttLang, VoiceFSMState, WakeMode } from "../types";
import { ShortcutsView, VoiceConsoleView, VoiceSettingsView } from "./OperatorViews";

const LOCAL_PHRASES: { label: string; command?: string; stageOnly?: boolean }[] = [
  { label: "Open Chrome", command: "Open Chrome" },
  { label: "Open calculator", command: "Open calculator" },
  { label: "Notepad kholo", command: "Notepad kholo" },
  { label: "Scroll down", command: "Scroll down" },
  { label: "Scroll up", command: "Scroll up" },
  { label: "Show numbers", command: "Show numbers" },
  { label: "Open YouTube", command: "Open YouTube" },
  { label: "YouTube search (dictate, then Send)", command: "youtube ", stageOnly: true },
  { label: "What can you do?", command: "What can you do?" },
];

type VoiceTab = "wake" | "console" | "settings";

export function VoiceView({
  prefs,
  connection,
  wakeActive,
  listening,
  interimText,
  busy,
  activeApp,
  turns,
  voiceFsm,
  freefallMode,
  voiceDiags,
  onSetFreefallMode,
  onUpdatePrefs,
  onToggleWake,
  onToggleMic,
  onStopSpeech,
  onRunPhrase,
  onStagePhrase,
  onNotify,
}: {
  prefs: JiwaPrefs;
  connection: ConnectionStatus | null;
  wakeActive: boolean;
  listening: boolean;
  interimText: string;
  busy: boolean;
  activeApp: string | null;
  turns: ChatTurn[];
  voiceFsm: VoiceFSMState;
  freefallMode: string;
  voiceDiags: any[];
  onSetFreefallMode: (mode: "dry-run" | "background" | "drive" | "guide") => void;
  onUpdatePrefs: (patch: Partial<JiwaPrefs>) => void;
  onToggleWake: () => void;
  onToggleMic: () => void;
  onStopSpeech: () => void;
  onRunPhrase: (cmd: string) => void;
  onStagePhrase: (draft: string) => void;
  onNotify: (msg: string) => void;
}) {
  const [tab, setTab] = useState<VoiceTab>("wake");
  const aiConnected = Boolean(connection && connection.provider !== "none" && connection.configured);

  return (
    <div className="jiwa-page">
      <div className={`jiwa-page-inner ${tab !== "wake" ? "wide" : ""}`}>
        <div className="jiwa-tabs">
          <button type="button" className={`jiwa-tab ${tab === "wake" ? "active" : ""}`} onClick={() => setTab("wake")}>
            Hey Orchestra
          </button>
          <button type="button" className={`jiwa-tab ${tab === "console" ? "active" : ""}`} onClick={() => setTab("console")}>
            Voice Console & Modes
          </button>
          <button type="button" className={`jiwa-tab ${tab === "settings" ? "active" : ""}`} onClick={() => setTab("settings")}>
            Audio & Shortcuts
          </button>
        </div>

        {tab === "wake" && (
          <>
            {/* Card 1: Hey Orchestra / Hey Jiwa */}
            <section className="jiwa-card">
              <h2 className="jiwa-card-title">Hey Orchestra</h2>
              <p className="jiwa-card-desc">
                Listens locally for &ldquo;Hey Orchestra&rdquo;, &ldquo;Hey Jiwa&rdquo;, or &ldquo;Hi Jiwa&rdquo;. A
                soft chime means Orchestra heard you. With AI voice, just talk after the chime; wake listening resumes
                automatically when the session ends.
              </p>
              <div className="jiwa-row">
                <select
                  className="jiwa-select"
                  value={prefs.wake_mode}
                  onChange={(e) => onUpdatePrefs({ wake_mode: e.target.value as WakeMode })}
                  aria-label="Wake mode"
                >
                  <option value="local">Local commands</option>
                  <option value="ai_voice">
                    {aiConnected ? `AI voice (${connection?.display_name})` : "AI voice (connect in Connections)"}
                  </option>
                </select>
                <select
                  className="jiwa-select"
                  style={{ minWidth: 168 }}
                  value={prefs.stt_lang}
                  onChange={(e) => onUpdatePrefs({ stt_lang: e.target.value as SttLang })}
                  aria-label="Speech language"
                >
                  <option value="en-US">English (US)</option>
                  <option value="en-IN">English (India)</option>
                  <option value="hi-IN">Hindi / Hinglish (IN)</option>
                </select>
              </div>
              <p className="jiwa-card-hint">
                {prefs.wake_mode === "local"
                  ? "Only the listed commands run. No cloud audio. After 30 seconds of silence, say Hey Orchestra again."
                  : aiConnected
                  ? `Connected to ${connection?.display_name} (${connection?.model}). Speak naturally after the chime.`
                  : "Connect a provider API key or custom server in Connections to enable AI voice replies."}
              </p>
              <div className="jiwa-row" style={{ marginTop: 2 }}>
                <button
                  type="button"
                  className={`jiwa-btn ${wakeActive ? "jiwa-btn-danger" : "jiwa-btn-primary"}`}
                  onClick={onToggleWake}
                >
                  {wakeActive ? 'Disable "Hey Orchestra"' : 'Enable "Hey Orchestra"'}
                </button>
                {wakeActive && <span className="jiwa-tag info">Listening for wake word</span>}
                <span className={`jiwa-fsm-pill ${voiceFsm !== "IDLE" ? "active" : ""}`}>FSM: {voiceFsm}</span>
              </div>
            </section>

            {/* Card 2: Local phrases */}
            <section className="jiwa-card">
              <h2 className="jiwa-card-title">Local phrases</h2>
              <div className="jiwa-phrase-list">
                {LOCAL_PHRASES.map((p, i) => (
                  <React.Fragment key={p.label}>
                    <button
                      type="button"
                      className="jiwa-phrase-btn"
                      title={p.stageOnly ? "Click to draft in Home bar" : `Click to run "${p.command}"`}
                      onClick={() => {
                        if (p.stageOnly && p.command) onStagePhrase(p.command);
                        else if (p.command) onRunPhrase(p.command);
                      }}
                    >
                      {p.label}
                    </button>
                    {i < LOCAL_PHRASES.length - 1 && <span className="jiwa-phrase-dot">·</span>}
                  </React.Fragment>
                ))}
              </div>
              <p className="jiwa-card-hint">
                &ldquo;Go to sleep&rdquo; returns to standby. &ldquo;Stop&rdquo; switches the listener off. Hinglish
                and English phrases both work locally.
              </p>
            </section>

            {/* Card 3: Voice audio feedback checkboxes */}
            <section className="jiwa-card">
              <div className="jiwa-row" style={{ gap: 22, alignItems: "flex-start" }}>
                <label className="jiwa-checkbox-row">
                  <input
                    type="checkbox"
                    checked={prefs.play_gemini_voice_replies}
                    onChange={(e) => onUpdatePrefs({ play_gemini_voice_replies: e.target.checked })}
                  />
                  <span>Play live AI voice replies</span>
                </label>
                <label className="jiwa-checkbox-row">
                  <input
                    type="checkbox"
                    checked={prefs.play_chime}
                    onChange={(e) => onUpdatePrefs({ play_chime: e.target.checked })}
                  />
                  <span>Play a soft chime when Orchestra starts or stops listening and finishes a quick action</span>
                </label>
              </div>
            </section>

            {/* Card 4: Typed command speech */}
            <section className="jiwa-card">
              <label className="jiwa-checkbox-row">
                <input
                  type="checkbox"
                  checked={prefs.speak_typed_replies}
                  onChange={(e) => onUpdatePrefs({ speak_typed_replies: e.target.checked })}
                />
                <span>Speak replies to typed commands</span>
              </label>
              <p className="jiwa-card-hint">
                Muted while listening. Use the dashboard mic for one English voice draft when no live model is
                connected.
              </p>
            </section>
          </>
        )}

        {tab === "console" && (
          <>
            <section className="jiwa-card filled">
              <div className="jiwa-row-between">
                <div>
                  <h3 className="jiwa-card-title">Freefall Control Mode</h3>
                  <p className="jiwa-card-hint">Choose how Orchestra executes desktop automation commands.</p>
                </div>
                <div className="jiwa-tabs" style={{ paddingBottom: 0 }}>
                  {(["dry-run", "background", "drive", "guide"] as const).map((m) => (
                    <button
                      key={m}
                      type="button"
                      className={`jiwa-tab ${freefallMode === m ? "active" : ""}`}
                      onClick={() => onSetFreefallMode(m)}
                    >
                      {m}
                    </button>
                  ))}
                </div>
              </div>
            </section>

            <VoiceConsoleView
              listening={listening}
              interimText={interimText}
              handsFree={prefs.wake_word_enabled || listening}
              speakReplies={prefs.play_gemini_voice_replies}
              busy={busy}
              activeApp={activeApp}
              turns={turns}
              onToggleMic={onToggleMic}
              onToggleHandsFree={onToggleWake}
              onToggleSpeak={() => onUpdatePrefs({ play_gemini_voice_replies: !prefs.play_gemini_voice_replies })}
              onStopSpeech={onStopSpeech}
              onRunCommand={onRunPhrase}
            />

            {voiceDiags.length > 0 && (
              <section className="jiwa-card filled">
                <h3 className="jiwa-card-title">Voice Routing Diagnostics ({voiceDiags.length})</h3>
                <div className="jiwa-table-wrap">
                  <table className="jiwa-table">
                    <thead>
                      <tr>
                        <th>Input</th>
                        <th>Intent</th>
                        <th>Duration</th>
                        <th>Confidence</th>
                      </tr>
                    </thead>
                    <tbody>
                      {voiceDiags.slice(0, 12).map((d: any, i: number) => (
                        <tr key={i}>
                          <td style={{ color: "var(--text)" }}>{d.raw_command || d.command || "—"}</td>
                          <td className="mono">{d.intent || d.mode || "—"}</td>
                          <td className="mono">{d.duration_ms ?? "—"}ms</td>
                          <td className="mono">{d.stt_confidence ? `${Math.round(d.stt_confidence * 100)}%` : "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            )}
          </>
        )}

        {tab === "settings" && (
          <div className="stack">
            <VoiceSettingsView
              handsFree={prefs.wake_word_enabled}
              speakReplies={prefs.play_gemini_voice_replies}
              onToggleHandsFree={onToggleWake}
              onToggleSpeak={() => onUpdatePrefs({ play_gemini_voice_replies: !prefs.play_gemini_voice_replies })}
              toast={onNotify}
            />
            <ShortcutsView toast={onNotify} />
          </div>
        )}
      </div>
    </div>
  );
}
