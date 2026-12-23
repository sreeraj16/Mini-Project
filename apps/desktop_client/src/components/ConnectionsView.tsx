import React, { useEffect, useState } from "react";
import { Check, Copy, Sparkles, X } from "lucide-react";
import { apiFetch } from "../api";
import { ApprovalMode, approvalLongLabel, ConnectionStatus } from "../types";
import { DesktopConnectionView, ProvidersView } from "./OperatorViews";

const PROVIDER_OPTIONS = [
  { id: "auto", name: "Auto-detect", defaultBase: "", placeholder: "Paste any API key (AIza..., sk-..., sk-or-..., gsk_..., sk-ant-...)" },
  { id: "gemini", name: "Google Gemini", defaultBase: "https://generativelanguage.googleapis.com", placeholder: "AIza..." },
  { id: "openai", name: "OpenAI", defaultBase: "https://api.openai.com/v1", placeholder: "sk-..." },
  { id: "openrouter", name: "OpenRouter", defaultBase: "https://openrouter.ai/api/v1", placeholder: "sk-or-..." },
  { id: "groq", name: "Groq", defaultBase: "https://api.groq.com/openai/v1", placeholder: "gsk_..." },
  { id: "anthropic", name: "Anthropic", defaultBase: "https://api.anthropic.com", placeholder: "sk-ant-..." },
];

type ConnTab = "models" | "desktop" | "env";

export function ConnectionsView({
  connection,
  approvalMode,
  onChangeApprovalMode,
  onRefreshConnection,
  onNotify,
  onLogActivity,
}: {
  connection: ConnectionStatus | null;
  approvalMode: ApprovalMode;
  onChangeApprovalMode: (mode: ApprovalMode) => void;
  onRefreshConnection: () => Promise<void>;
  onNotify: (msg: string) => void;
  onLogActivity: (msg: string, tone?: "accent" | "muted" | "default") => void;
}) {
  const [tab, setTab] = useState<ConnTab>("models");
  const [modal, setModal] = useState<null | "api_key" | "custom" | "model" | "approvals">(null);

  const [provider, setProvider] = useState("auto");
  const [apiKey, setApiKey] = useState("");
  const [modelInput, setModelInput] = useState("");
  const [detectedInfo, setDetectedInfo] = useState<{
    provider: string;
    display_name: string;
    model: string;
    models: string[];
    base_url: string;
    ok: boolean;
    message: string;
  } | null>(null);
  const [detecting, setDetecting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; message: string } | null>(null);

  const [customUrl, setCustomUrl] = useState("http://127.0.0.1:11434/v1");
  const [customKey, setCustomKey] = useState("");
  const [customModel, setCustomModel] = useState("");

  const [modelsList, setModelsList] = useState<string[]>([]);
  const [loadingModels, setLoadingModels] = useState(false);
  const [chosenModel, setChosenModel] = useState("");

  const activeLabel = connection?.label_with_model || connection?.display_name || "Local commands";
  const activeName = connection?.display_name || "Local commands";
  const isLocal = !connection || connection.provider === "none";

  // Automatically detect provider & live available model as soon as user pastes an API key
  useEffect(() => {
    if (modal !== "api_key") return;
    const trimmed = apiKey.trim();
    if (trimmed.length < 10) {
      setDetectedInfo(null);
      return;
    }
    const timer = setTimeout(async () => {
      setDetecting(true);
      try {
        const res = await apiFetch<any>("/api/v1/connections/detect", {
          method: "POST",
          body: JSON.stringify({
            api_key: trimmed,
            provider: provider === "auto" ? undefined : provider,
          }),
        });
        setDetectedInfo(res);
        if (res.model) setModelInput(res.model);
      } catch {
        /* user can still save manually */
      } finally {
        setDetecting(false);
      }
    }, 550);
    return () => clearTimeout(timer);
  }, [apiKey, modal, provider]);

  const openModelChooser = async () => {
    setModal("model");
    setChosenModel(connection?.model || "");
    setLoadingModels(true);
    try {
      const res = await apiFetch<{ models: string[] }>(`/api/v1/connections/models`);
      setModelsList(res.models || []);
    } catch {
      setModelsList(["local-commands"]);
    } finally {
      setLoadingModels(false);
    }
  };

  const handleSaveApiKey = async () => {
    if (!apiKey.trim()) {
      setTestResult({ ok: false, message: "Paste your API key first." });
      return;
    }
    setSaving(true);
    setTestResult(null);
    try {
      const targetProvider = provider === "auto" ? (detectedInfo?.provider || "auto") : provider;
      if (targetProvider === "unknown") {
        setTestResult({
          ok: false,
          message: "Select your provider tab above (Google Gemini, OpenAI, OpenRouter, Groq, or Anthropic) before saving.",
        });
        setSaving(false);
        return;
      }
      if (targetProvider === "custom" && !detectedInfo?.base_url) {
        setTestResult({
          ok: false,
          message: "For a custom OpenAI-compatible server, use 'Connect server' and provide the full http:// or https:// Base URL.",
        });
        setSaving(false);
        return;
      }
      const targetModel = modelInput.trim() || detectedInfo?.model || undefined;
      const targetBase = detectedInfo?.base_url || PROVIDER_OPTIONS.find((p) => p.id === targetProvider)?.defaultBase || undefined;
      const saved = await apiFetch<ConnectionStatus>("/api/v1/connections/configure", {
        method: "POST",
        body: JSON.stringify({
          provider: targetProvider,
          api_key: apiKey.trim(),
          model: targetModel,
          base_url: targetBase,
        }),
      });
      const check = await apiFetch<{ ok: boolean; message: string }>("/api/v1/connections/test", {
        method: "POST",
        body: JSON.stringify({
          provider: saved.provider,
          api_key: apiKey.trim(),
          model: saved.model,
          base_url: saved.base_url || undefined,
        }),
      });
      setTestResult({
        ok: check.ok,
        message: check.ok
          ? `Connected ${saved.display_name} · using model ${saved.model}`
          : check.message,
      });
      await onRefreshConnection();
      onLogActivity(`Connected ${saved.display_name} (${saved.model})`, "accent");
      onNotify(check.ok ? `Connected: ${saved.display_name} · ${saved.model}` : `Saved (${check.message})`);
      if (check.ok) {
        setApiKey("");
        setDetectedInfo(null);
        setTimeout(() => setModal(null), 850);
      }
    } catch (e: any) {
      setTestResult({ ok: false, message: e.message });
    } finally {
      setSaving(false);
    }
  };

  const handleConnectCustom = async () => {
    if (!customUrl.trim()) {
      setTestResult({ ok: false, message: "Enter an OpenAI-compatible server URL." });
      return;
    }
    setSaving(true);
    setTestResult(null);
    try {
      const isOllama = customUrl.includes("11434");
      const res = await apiFetch<{ ok: boolean; message: string; model?: string }>("/api/v1/connections/test", {
        method: "POST",
        body: JSON.stringify({
          provider: isOllama ? "ollama" : "custom",
          base_url: customUrl.trim(),
          api_key: customKey.trim() || undefined,
          model: customModel.trim() || undefined,
          test_vision: Boolean(customModel.trim()),
        }),
      });
      setTestResult(res);
      if (res.ok) {
        await apiFetch("/api/v1/connections/configure", {
          method: "POST",
          body: JSON.stringify({
            provider: isOllama ? "ollama" : "custom",
            base_url: customUrl.trim(),
            api_key: customKey.trim() || undefined,
            model: customModel.trim() || res.model || undefined,
          }),
        });
        await onRefreshConnection();
        onLogActivity("Connected custom API server", "accent");
        onNotify(res.message);
        setTimeout(() => setModal(null), 700);
      }
    } catch (e: any) {
      setTestResult({ ok: false, message: e.message });
    } finally {
      setSaving(false);
    }
  };

  const handleSaveModel = async () => {
    setSaving(true);
    try {
      await apiFetch("/api/v1/connections/configure", {
        method: "POST",
        body: JSON.stringify({
          provider: connection?.provider || "none",
          model: chosenModel.trim() || "local-commands",
        }),
      });
      await onRefreshConnection();
      onNotify(`Model updated to ${chosenModel.trim() || "local-commands"}`);
      setModal(null);
    } catch (e: any) {
      onNotify(e.message);
    } finally {
      setSaving(false);
    }
  };

  const handleDisconnectToLocal = async () => {
    try {
      await apiFetch("/api/v1/connections/disconnect", { method: "POST" });
      await onRefreshConnection();
      onLogActivity("Switched to Local commands", "muted");
      onNotify("Switched back to Local commands.");
    } catch (e: any) {
      onNotify(e.message);
    }
  };

  const handleCopyOllama = async () => {
    const url = "http://127.0.0.1:11434/v1";
    try {
      await navigator.clipboard.writeText(url);
      onNotify(`Copied ${url}`);
    } catch {
      onNotify(url);
    }
  };

  return (
    <div className="jiwa-page">
      <div className={`jiwa-page-inner ${tab !== "models" ? "wide" : ""}`}>
        <div className="jiwa-tabs">
          <button type="button" className={`jiwa-tab ${tab === "models" ? "active" : ""}`} onClick={() => setTab("models")}>
            AI Models
          </button>
          <button type="button" className={`jiwa-tab ${tab === "desktop" ? "active" : ""}`} onClick={() => setTab("desktop")}>
            Desktop Pairing
          </button>
          <button type="button" className={`jiwa-tab ${tab === "env" ? "active" : ""}`} onClick={() => setTab("env")}>
            Provider & SMTP Status
          </button>
        </div>

        {tab === "models" && (
          <>
            <p className="jiwa-card-desc" style={{ marginBottom: 2 }}>
              Choose how Orchestra understands your screen.
            </p>

            {/* Card 1: Current connection */}
            <section className="jiwa-card">
              <div className="jiwa-card-kicker">Current connection</div>
              <div className="jiwa-row-between">
                <h2 className="jiwa-card-title" style={{ fontSize: 19 }}>
                  {activeLabel}
                </h2>
                {!isLocal && (
                  <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={handleDisconnectToLocal}>
                    Use Local commands
                  </button>
                )}
              </div>
              <p className="jiwa-card-desc">
                {isLocal
                  ? "No API key required for built-in commands."
                  : `Provider: ${activeName} · Active model: ${connection?.model || "auto"} · ${
                      connection?.configured ? "Connected" : "Needs key"
                    }${connection?.key_hint ? ` (${connection.key_hint})` : ""}`}
              </p>
              <div className="jiwa-row" style={{ marginTop: 4 }}>
                <button type="button" className="jiwa-btn" onClick={openModelChooser}>
                  Choose model
                </button>
                <button type="button" className="jiwa-btn" onClick={() => setModal("approvals")}>
                  {approvalLongLabel(approvalMode)}
                </button>
              </div>
            </section>

            {/* Card 2: Provider API key */}
            <section className="jiwa-card">
              <h2 className="jiwa-card-title">Provider API key</h2>
              <p className="jiwa-card-desc">
                OpenAI, Google Gemini, OpenRouter and more. Paste your key in the secure setup window and select a Live
                model for streaming.
              </p>
              <div className="jiwa-row" style={{ marginTop: 2 }}>
                <button
                  type="button"
                  className="jiwa-btn jiwa-btn-primary"
                  onClick={() => {
                    setTestResult(null);
                    setModal("api_key");
                  }}
                >
                  Add API key
                </button>
              </div>
            </section>

            {/* Card 3: Custom API */}
            <section className="jiwa-card">
              <h2 className="jiwa-card-title">Custom API</h2>
              <p className="jiwa-card-desc">
                Use an OpenAI-compatible vision server with /models and /chat/completions. Orchestra tests a sample
                picture first.
              </p>
              <div className="jiwa-row" style={{ marginTop: 2 }}>
                <button
                  type="button"
                  className="jiwa-btn"
                  onClick={() => {
                    setTestResult(null);
                    setModal("custom");
                  }}
                >
                  Connect server
                </button>
                <button type="button" className="jiwa-btn" onClick={handleCopyOllama}>
                  <Copy size={14} />
                  Copy Ollama URL
                </button>
              </div>
            </section>

            <p className="jiwa-card-hint" style={{ paddingLeft: 4 }}>
              AI requests may share the primary display, voice and text with your provider. Check pricing and close
              sensitive windows first.
            </p>
          </>
        )}

        {tab === "desktop" && <DesktopConnectionView toast={onNotify} />}
        {tab === "env" && <ProvidersView />}
      </div>

      {/* Modals */}
      {modal === "api_key" && (
        <div className="jiwa-modal-backdrop" onClick={() => setModal(null)}>
          <div className="jiwa-modal" onClick={(e) => e.stopPropagation()}>
            <div className="jiwa-row-between">
              <h3 className="jiwa-card-title">Add Provider API key</h3>
              <button type="button" className="jiwa-floating-logo-btn" onClick={() => setModal(null)}>
                <X size={18} />
              </button>
            </div>
            <div className="jiwa-tabs">
              {PROVIDER_OPTIONS.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  className={`jiwa-tab ${provider === p.id ? "active" : ""}`}
                  onClick={() => {
                    setProvider(p.id);
                    setTestResult(null);
                  }}
                >
                  {p.name}
                </button>
              ))}
            </div>
            <div>
              <label className="jiwa-label">API key (auto-detects provider & exact available model)</label>
              <input
                type="password"
                className="jiwa-input"
                placeholder={PROVIDER_OPTIONS.find((p) => p.id === provider)?.placeholder}
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                autoFocus
              />
            </div>
            {detecting && (
              <div className="jiwa-tag info" style={{ padding: "7px 12px", borderRadius: 10 }}>
                <Sparkles size={13} style={{ marginRight: 6 }} /> Detecting provider & live models from your key...
              </div>
            )}
            {detectedInfo && !detecting && (
              <div className={`jiwa-tag ${detectedInfo.ok ? "ok" : "warn"}`} style={{ padding: "8px 12px", borderRadius: 10 }}>
                <Sparkles size={13} style={{ marginRight: 6 }} /> {detectedInfo.message}
              </div>
            )}
            <div>
              <label className="jiwa-label">Model (auto-selected from your key, or pick another)</label>
              {detectedInfo?.models && detectedInfo.models.length > 0 ? (
                <select
                  className="jiwa-select"
                  style={{ width: "100%" }}
                  value={modelInput}
                  onChange={(e) => setModelInput(e.target.value)}
                >
                  {detectedInfo.models.map((m) => (
                    <option key={m} value={m}>{m}</option>
                  ))}
                </select>
              ) : (
                <input
                  className="jiwa-input"
                  placeholder="Auto-selected when you paste your API key"
                  value={modelInput}
                  onChange={(e) => setModelInput(e.target.value)}
                />
              )}
            </div>
            {testResult && (
              <div className={`jiwa-tag ${testResult.ok ? "ok" : "bad"}`} style={{ padding: "8px 12px", borderRadius: 10 }}>
                {testResult.message}
              </div>
            )}
            <div className="jiwa-row" style={{ justifyContent: "flex-end" }}>
              <button type="button" className="jiwa-btn" onClick={() => setModal(null)}>Cancel</button>
              <button type="button" className="jiwa-btn jiwa-btn-primary" disabled={saving} onClick={handleSaveApiKey}>
                {saving ? "Verifying..." : "Save & Connect"}
              </button>
            </div>
          </div>
        </div>
      )}

      {modal === "custom" && (
        <div className="jiwa-modal-backdrop" onClick={() => setModal(null)}>
          <div className="jiwa-modal" onClick={(e) => e.stopPropagation()}>
            <div className="jiwa-row-between">
              <h3 className="jiwa-card-title">Connect Custom API Server</h3>
              <button type="button" className="jiwa-floating-logo-btn" onClick={() => setModal(null)}>
                <X size={18} />
              </button>
            </div>
            <div>
              <label className="jiwa-label">Base URL</label>
              <input className="jiwa-input" value={customUrl} onChange={(e) => setCustomUrl(e.target.value)} />
            </div>
            <div>
              <label className="jiwa-label">Model name (optional)</label>
              <input className="jiwa-input" value={customModel} onChange={(e) => setCustomModel(e.target.value)} placeholder="llama3.2-vision" />
            </div>
            <div>
              <label className="jiwa-label">Bearer API key (optional)</label>
              <input type="password" className="jiwa-input" value={customKey} onChange={(e) => setCustomKey(e.target.value)} />
            </div>
            {testResult && (
              <div className={`jiwa-tag ${testResult.ok ? "ok" : "bad"}`} style={{ padding: "8px 12px", borderRadius: 10 }}>
                {testResult.message}
              </div>
            )}
            <div className="jiwa-row" style={{ justifyContent: "flex-end" }}>
              <button type="button" className="jiwa-btn" onClick={() => setModal(null)}>Cancel</button>
              <button type="button" className="jiwa-btn jiwa-btn-primary" disabled={saving} onClick={handleConnectCustom}>
                {saving ? "Testing server..." : "Test & Connect"}
              </button>
            </div>
          </div>
        </div>
      )}

      {modal === "model" && (
        <div className="jiwa-modal-backdrop" onClick={() => setModal(null)}>
          <div className="jiwa-modal" onClick={(e) => e.stopPropagation()}>
            <div className="jiwa-row-between">
              <h3 className="jiwa-card-title">Choose model</h3>
              <button type="button" className="jiwa-floating-logo-btn" onClick={() => setModal(null)}>
                <X size={18} />
              </button>
            </div>
            {loadingModels ? (
              <p className="jiwa-card-desc">Loading models...</p>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 6, maxHeight: 260, overflowY: "auto" }}>
                {modelsList.map((m) => (
                  <button
                    key={m}
                    type="button"
                    className={`jiwa-dropdown-item ${chosenModel === m ? "active" : ""}`}
                    onClick={() => setChosenModel(m)}
                  >
                    <span className="mono" style={{ fontSize: 12.5 }}>{m}</span>
                    {chosenModel === m && <Check size={15} />}
                  </button>
                ))}
              </div>
            )}
            <div>
              <label className="jiwa-label">Or enter custom model ID</label>
              <input className="jiwa-input" value={chosenModel} onChange={(e) => setChosenModel(e.target.value)} />
            </div>
            <div className="jiwa-row" style={{ justifyContent: "flex-end" }}>
              <button type="button" className="jiwa-btn" onClick={() => setModal(null)}>Cancel</button>
              <button type="button" className="jiwa-btn jiwa-btn-primary" disabled={saving} onClick={handleSaveModel}>
                Save model
              </button>
            </div>
          </div>
        </div>
      )}

      {modal === "approvals" && (
        <div className="jiwa-modal-backdrop" onClick={() => setModal(null)}>
          <div className="jiwa-modal" onClick={(e) => e.stopPropagation()}>
            <div className="jiwa-row-between">
              <h3 className="jiwa-card-title">Ask before running actions</h3>
              <button type="button" className="jiwa-floating-logo-btn" onClick={() => setModal(null)}>
                <X size={18} />
              </button>
            </div>
            {(
              [
                ["hands-free", "Never (hands-free)", "Run voice and typed commands immediately. High-risk emails and shutdowns stay protected."],
                ["sensitive", "Sensitive actions only", "Ask before closing windows, sending files/emails, or changing settings."],
                ["always", "Always ask", "Confirm every automated task before running."],
              ] as [ApprovalMode, string, string][]
            ).map(([id, title, desc]) => (
              <button
                key={id}
                type="button"
                className="jiwa-card filled"
                style={{
                  textAlign: "left",
                  cursor: "pointer",
                  borderColor: approvalMode === id ? "var(--accent-blue)" : "var(--border)",
                  padding: "14px 16px",
                }}
                onClick={() => {
                  onChangeApprovalMode(id);
                  setModal(null);
                }}
              >
                <div className="jiwa-row-between">
                  <strong style={{ fontSize: 14 }}>{title}</strong>
                  {approvalMode === id && <Check size={16} color="var(--accent-blue)" />}
                </div>
                <span className="jiwa-card-hint">{desc}</span>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
