import React, { useMemo, useState } from "react";
import { Download, Edit3, FolderOpen, Pause, Play, RefreshCw, Search, SkipForward, Trash2, X } from "lucide-react";
import { apiFetch, downloadAuthenticatedFile } from "../api";
import { WorkflowDAG } from "./Charts";
import { GeneratedFilesView } from "./OperatorViews";

type TaskTab = "quick" | "workflows" | "approvals" | "files" | "agents" | "knowledge" | "memory" | "tools";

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

const AUTOMATION_RECIPES = [
  { title: "Side-by-side workspace", desc: "Tile Chrome and Notepad neatly across your screen.", command: "arrange chrome and notepad side by side" },
  { title: "Take & inspect screen", desc: "Capture a screenshot and read active window controls.", command: "take screenshot and read screen" },
  { title: "Open Calculator & Notes", desc: "Launch Calculator and Notepad ready for work.", command: "open calculator and then open notepad" },
  { title: "Show clickable numbers", desc: "Label visible controls so you can say 'click 3'.", command: "show numbers" },
  { title: "System health snapshot", desc: "Report CPU, RAM, and disk usage instantly.", command: "system info" },
  { title: "Open YouTube search", desc: "Jump directly to lo-fi focus music on YouTube.", command: "youtube lofi focus music" },
];

export function TasksView({
  workflows,
  approvals,
  artifacts,
  agents,
  agentExecs,
  tools,
  toolExecs,
  memory,
  ragDocs,
  scopes,
  onRunCommand,
  onRefreshAll,
  onNotify,
  onLogActivity,
}: {
  workflows: any[];
  approvals: any[];
  artifacts: any[];
  agents: any[];
  agentExecs: any[];
  tools: any[];
  toolExecs: any[];
  memory: any[];
  ragDocs: { total_documents: number; total_chunks: number; documents: any[] };
  scopes: any[];
  onRunCommand: (cmd: string) => void;
  onRefreshAll: () => Promise<void>;
  onNotify: (msg: string) => void;
  onLogActivity: (msg: string, tone?: "accent" | "muted" | "default") => void;
}) {
  const [tab, setTab] = useState<TaskTab>("quick");
  const [title, setTitle] = useState("CSV Analysis & Report");
  const [instruction, setInstruction] = useState(
    "Find the CSV files in my selected folder, analyze them, create an Excel workbook with charts, and write a Word summary."
  );
  const [folderScope, setFolderScope] = useState(scopes[0]?.path || "");
  const [recipientEmail, setRecipientEmail] = useState("");
  const [openExplorer, setOpenExplorer] = useState(true);
  const [useRagContext, setUseRagContext] = useState(true);
  const [running, setRunning] = useState(false);

  // Workflows detail & DAG
  const [wfSearch, setWfSearch] = useState("");
  const [selectedWfDetail, setSelectedWfDetail] = useState<any | null>(null);

  // Approval modify modal
  const [editingApproval, setEditingApproval] = useState<any | null>(null);
  const [editTo, setEditTo] = useState("");
  const [editSubj, setEditSubj] = useState("");
  const [editBody, setEditBody] = useState("");

  // Agents
  const [agentCat, setAgentCat] = useState<"All" | "Core" | "Desktop" | "Data">("All");
  const [editingAgent, setEditingAgent] = useState<any | null>(null);
  const [agentModel, setAgentModel] = useState("");
  const [agentBudget, setAgentBudget] = useState("1.0");
  const [agentMaxIter, setAgentMaxIter] = useState("8");

  // Knowledge (RAG)
  const [ragFolder, setRagFolder] = useState(scopes[0]?.path || "");
  const [ragQuestion, setRagQuestion] = useState("");
  const [ragAnswer, setRagAnswer] = useState<any>(null);
  const [noteTitle, setNoteTitle] = useState("");
  const [noteBody, setNoteBody] = useState("");

  // Memory
  const [memQuery, setMemQuery] = useState("");
  const [memContent, setMemContent] = useState("");
  const [memLayer, setMemLayer] = useState("LONG_TERM");
  const [memResults, setMemResults] = useState<any[] | null>(null);

  // Tools
  const [toolCat, setToolCat] = useState("ALL");

  const pendingApprovals = approvals.filter((a) => a.status === "PENDING");
  const filteredWfs = useMemo(
    () => workflows.filter((w) => !wfSearch || (w.title || "").toLowerCase().includes(wfSearch.toLowerCase())),
    [workflows, wfSearch]
  );
  const filteredAgents = useMemo(
    () => agents.filter((a) => agentCat === "All" || (AGENT_CATEGORY[a.code] || "Core") === agentCat),
    [agents, agentCat]
  );
  const toolCats = useMemo(() => ["ALL", ...Array.from(new Set(tools.map((t) => t.category).filter(Boolean)))], [tools]);
  const filteredTools = useMemo(() => tools.filter((t) => toolCat === "ALL" || t.category === toolCat), [tools, toolCat]);

  const handlePickFolder = async (setter: (v: string) => void) => {
    if (window.orchestraDesktop?.selectFolder) {
      const p = await window.orchestraDesktop.selectFolder();
      if (p) setter(p);
    } else onNotify("Paste a full Windows folder path.");
  };

  const handleRunWorkflow = async () => {
    setRunning(true);
    try {
      let prompt = instruction;
      if (useRagContext && ragDocs.total_chunks > 0) {
        const r = await apiFetch("/api/v1/rag/query", { method: "POST", body: JSON.stringify({ question: instruction, top_k: 3 }) }).catch(() => null);
        if (r?.citations?.length) prompt += `\n\n[RAG References: ${r.citations.map((c: any) => c.file_name).join(", ")}]`;
      }
      const res = await apiFetch<any>("/api/v1/orchestrate/execute", {
        method: "POST",
        body: JSON.stringify({
          title,
          instruction: prompt,
          authorized_folder_scope: folderScope || null,
          recipient_email: recipientEmail || null,
          open_explorer: openExplorer,
        }),
      });
      onLogActivity(`Started workflow: ${title}`, "accent");
      onNotify(`Workflow ${res.status}`);
      await onRefreshAll();
      if (res.workflow_id) {
        const det = await apiFetch(`/api/v1/workflows/${res.workflow_id}`).catch(() => null);
        setSelectedWfDetail(det);
      }
      setTab(res.status === "WAITING_FOR_APPROVAL" ? "approvals" : "workflows");
    } catch (e: any) {
      onNotify(e.message);
    } finally {
      setRunning(false);
    }
  };

  const openWorkflowDetail = async (id: string) => {
    try {
      const det = await apiFetch(`/api/v1/workflows/${id}`);
      setSelectedWfDetail(det);
    } catch (e: any) {
      onNotify(e.message);
    }
  };

  const handleWorkflowAction = async (id: string, action: "pause" | "resume" | "cancel" | "replay" | "skip") => {
    try {
      await apiFetch(`/api/v1/workflows/${id}/${action}`, { method: "POST" });
      onNotify(`Workflow ${action} completed.`);
      await onRefreshAll();
      if (selectedWfDetail?.id === id) await openWorkflowDetail(id);
    } catch (e: any) {
      onNotify(e.message);
    }
  };

  const handleApproval = async (id: string, decision: "APPROVED" | "REJECTED" | "MODIFIED", mod?: any) => {
    try {
      const r = await apiFetch<any>(`/api/v1/approvals/${id}/decide`, {
        method: "POST",
        body: JSON.stringify({ decision, comment: `Operator ${decision}`, modified_payload: mod }),
      });
      setEditingApproval(null);
      onLogActivity(`Approval ${decision.toLowerCase()}`, "accent");
      onNotify(r.note || `Decision saved: ${decision}`);
      await onRefreshAll();
    } catch (e: any) {
      onNotify(e.message);
    }
  };

  const saveAgentConfig = async () => {
    if (!editingAgent) return;
    try {
      await apiFetch(`/api/v1/agents/${editingAgent.code}/config`, {
        method: "PATCH",
        body: JSON.stringify({
          model_name: agentModel || undefined,
          budget_usd: Number(agentBudget) || 1.0,
          max_iterations: Number(agentMaxIter) || 8,
        }),
      });
      setEditingAgent(null);
      onNotify(`Updated ${editingAgent.code} configuration.`);
      await onRefreshAll();
    } catch (e: any) {
      onNotify(e.message);
    }
  };

  return (
    <div className="jiwa-page">
      <div className="jiwa-page-inner full">
        <div className="jiwa-row-between">
          <div>
            <h1 className="jiwa-page-title">Tasks</h1>
            <p className="jiwa-page-sub" style={{ marginTop: 4 }}>
              Automations, DAG workflows, approvals, generated files, 15 agents, RAG knowledge, memory, and tools.
            </p>
          </div>
          <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={() => void onRefreshAll()}>
            <RefreshCw size={13} /> Refresh
          </button>
        </div>

        <div className="jiwa-tabs">
          <button type="button" className={`jiwa-tab ${tab === "quick" ? "active" : ""}`} onClick={() => setTab("quick")}>Quick Automate</button>
          <button type="button" className={`jiwa-tab ${tab === "workflows" ? "active" : ""}`} onClick={() => setTab("workflows")}>Workflows ({workflows.length})</button>
          <button type="button" className={`jiwa-tab ${tab === "approvals" ? "active" : ""}`} onClick={() => setTab("approvals")}>Approvals{pendingApprovals.length > 0 ? ` (${pendingApprovals.length})` : ""}</button>
          <button type="button" className={`jiwa-tab ${tab === "files" ? "active" : ""}`} onClick={() => setTab("files")}>Files ({artifacts.length})</button>
          <button type="button" className={`jiwa-tab ${tab === "agents" ? "active" : ""}`} onClick={() => setTab("agents")}>Agents ({agents.length})</button>
          <button type="button" className={`jiwa-tab ${tab === "knowledge" ? "active" : ""}`} onClick={() => setTab("knowledge")}>RAG ({ragDocs.total_documents})</button>
          <button type="button" className={`jiwa-tab ${tab === "memory" ? "active" : ""}`} onClick={() => setTab("memory")}>Memory ({memory.length})</button>
          <button type="button" className={`jiwa-tab ${tab === "tools" ? "active" : ""}`} onClick={() => setTab("tools")}>Tools ({tools.length})</button>
        </div>

        {tab === "quick" && (
          <>
            <div className="jiwa-recipe-grid">
              {AUTOMATION_RECIPES.map((r) => (
                <button key={r.title} type="button" className="jiwa-recipe-card" onClick={() => onRunCommand(r.command)}>
                  <strong style={{ fontSize: 14, color: "var(--text)" }}>{r.title}</strong>
                  <span style={{ fontSize: 12.5, color: "var(--muted)" }}>{r.desc}</span>
                  <span className="mono" style={{ fontSize: 11, color: "var(--accent-blue)", marginTop: 4 }}>{r.command}</span>
                </button>
              ))}
            </div>

            <section className="jiwa-card">
              <h2 className="jiwa-card-title">Run a multi-step workflow</h2>
              <div className="grid-2">
                <div>
                  <label className="jiwa-label">Task title</label>
                  <input className="jiwa-input" value={title} onChange={(e) => setTitle(e.target.value)} />
                </div>
                <div>
                  <label className="jiwa-label">Draft email recipient (optional — triggers approval gate)</label>
                  <input className="jiwa-input" value={recipientEmail} onChange={(e) => setRecipientEmail(e.target.value)} placeholder="team@company.com" />
                </div>
              </div>
              <div>
                <label className="jiwa-label">Authorized folder scope</label>
                <div className="jiwa-row">
                  <input className="jiwa-input" style={{ flex: 1 }} value={folderScope} onChange={(e) => setFolderScope(e.target.value)} placeholder="C:\Users\...\Documents\Project" />
                  <button type="button" className="jiwa-btn" onClick={() => handlePickFolder(setFolderScope)}>
                    <FolderOpen size={15} /> Browse
                  </button>
                </div>
              </div>
              <div>
                <label className="jiwa-label">Instructions</label>
                <textarea className="jiwa-textarea" value={instruction} onChange={(e) => setInstruction(e.target.value)} />
              </div>
              <div className="jiwa-row-between">
                <div className="jiwa-row" style={{ gap: 18 }}>
                  <label className="jiwa-checkbox-row">
                    <input type="checkbox" checked={openExplorer} onChange={(e) => setOpenExplorer(e.target.checked)} />
                    <span>Open output folder when done</span>
                  </label>
                  <label className="jiwa-checkbox-row">
                    <input type="checkbox" checked={useRagContext} onChange={(e) => setUseRagContext(e.target.checked)} />
                    <span>Use RAG context</span>
                  </label>
                </div>
                <button type="button" className="jiwa-btn jiwa-btn-primary" disabled={running} onClick={handleRunWorkflow}>
                  <Play size={14} /> {running ? "Running..." : "Run workflow"}
                </button>
              </div>
            </section>
          </>
        )}

        {tab === "workflows" && (
          <>
            <div className="jiwa-row">
              <div style={{ position: "relative", flex: 1, maxWidth: 360 }}>
                <Search size={14} style={{ position: "absolute", left: 11, top: 12, color: "var(--muted)" }} />
                <input className="jiwa-input" style={{ paddingLeft: 32 }} placeholder="Search workflows..." value={wfSearch} onChange={(e) => setWfSearch(e.target.value)} />
              </div>
            </div>

            <section className="jiwa-card filled">
              {filteredWfs.length === 0 ? (
                <p className="jiwa-card-hint">No workflows found.</p>
              ) : (
                filteredWfs.map((wf) => {
                  const st = (wf.status || "").toUpperCase();
                  const tone = st === "COMPLETED" ? "ok" : st === "FAILED" || st === "CANCELLED" ? "bad" : st.includes("WAIT") || st === "PAUSED" ? "warn" : "info";
                  return (
                    <div key={wf.id} className="jiwa-activity-row" style={{ alignItems: "flex-start" }}>
                      <div style={{ flex: 1, cursor: "pointer" }} onClick={() => void openWorkflowDetail(wf.id)}>
                        <div className="jiwa-row" style={{ gap: 8 }}>
                          <strong style={{ fontSize: 14 }}>{wf.title}</strong>
                          <span className={`jiwa-tag ${tone}`}>{wf.status}</span>
                          {wf.duration_ms ? <span className="mono small muted">{wf.duration_ms}ms</span> : null}
                        </div>
                        <div className="jiwa-card-hint" style={{ marginTop: 3 }}>{wf.instruction?.slice(0, 140)}</div>
                      </div>
                      <div className="jiwa-row" style={{ gap: 6 }}>
                        <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={() => void openWorkflowDetail(wf.id)}>DAG</button>
                        {st === "PAUSED" && (
                          <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={() => handleWorkflowAction(wf.id, "resume")}><Play size={12} /> Resume</button>
                        )}
                        {st === "RUNNING" && (
                          <>
                            <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={() => handleWorkflowAction(wf.id, "pause")}><Pause size={12} /></button>
                            <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={() => handleWorkflowAction(wf.id, "skip")}><SkipForward size={12} /></button>
                          </>
                        )}
                        {st !== "COMPLETED" && st !== "CANCELLED" && (
                          <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={() => handleWorkflowAction(wf.id, "cancel")}><X size={12} /></button>
                        )}
                        <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={() => handleWorkflowAction(wf.id, "replay")}>Replay</button>
                      </div>
                    </div>
                  );
                })
              )}
            </section>

            {selectedWfDetail && (
              <section className="jiwa-card filled">
                <div className="jiwa-row-between">
                  <div>
                    <h3 className="jiwa-card-title">Execution Graph — {selectedWfDetail.title}</h3>
                    <span className="jiwa-card-hint">{selectedWfDetail.status} · {selectedWfDetail.artifacts?.length ?? 0} artifact(s) · {selectedWfDetail.a2a_messages?.length ?? 0} A2A message(s)</span>
                  </div>
                  <button type="button" className="jiwa-floating-logo-btn" onClick={() => setSelectedWfDetail(null)}><X size={16} /></button>
                </div>
                <WorkflowDAG graph={selectedWfDetail.graph} />
                {selectedWfDetail.artifacts?.length > 0 && (
                  <div className="jiwa-row">
                    {selectedWfDetail.artifacts.map((art: any) => (
                      <button
                        key={art.id}
                        type="button"
                        className="jiwa-btn jiwa-btn-sm"
                        onClick={() => downloadAuthenticatedFile(`/api/v1/artifacts/${art.id}/download`, art.file_name)}
                      >
                        <Download size={12} /> {art.file_name}
                      </button>
                    ))}
                  </div>
                )}
                {selectedWfDetail.a2a_messages?.length > 0 && (
                  <div className="jiwa-trace-box">
                    <strong style={{ fontSize: 11.5, color: "var(--muted)" }}>Agent-to-Agent Messages</strong>
                    {selectedWfDetail.a2a_messages.slice(0, 10).map((m: any) => (
                      <div key={m.id} className="mono" style={{ fontSize: 11.5 }}>
                        <span style={{ color: "var(--accent-blue)" }}>{m.from_agent}</span> → <span style={{ color: "var(--ok)" }}>{m.to_agent}</span>: {m.summary}
                      </div>
                    ))}
                  </div>
                )}
              </section>
            )}
          </>
        )}

        {tab === "approvals" && (
          <section className="jiwa-card filled">
            {approvals.length === 0 ? (
              <p className="jiwa-card-hint">No approval requests. High-risk actions like sending email pause here for review.</p>
            ) : (
              approvals.map((a) => (
                <div key={a.id} className="jiwa-activity-row" style={{ alignItems: "flex-start" }}>
                  <div style={{ flex: 1 }}>
                    <div className="jiwa-row" style={{ gap: 8 }}>
                      <strong>{a.action_type}</strong>
                      <span className={`jiwa-tag ${a.status === "APPROVED" || a.status === "MODIFIED" ? "ok" : a.status === "REJECTED" ? "bad" : "warn"}`}>{a.status}</span>
                      <span className="jiwa-tag">{a.risk_level}</span>
                    </div>
                    <div className="jiwa-card-hint" style={{ marginTop: 4 }}>{a.reason}</div>
                    {a.affected_resource && <div className="mono small muted" style={{ marginTop: 2 }}>{a.affected_resource}</div>}
                  </div>
                  {a.status === "PENDING" && (
                    <div className="jiwa-row" style={{ gap: 6 }}>
                      <button type="button" className="jiwa-btn jiwa-btn-primary jiwa-btn-sm" onClick={() => handleApproval(a.id, "APPROVED")}>Approve</button>
                      <button
                        type="button"
                        className="jiwa-btn jiwa-btn-sm"
                        onClick={() => {
                          setEditingApproval(a);
                          setEditTo(a.proposed_payload?.to || "");
                          setEditSubj(a.proposed_payload?.subject || "");
                          setEditBody(a.proposed_payload?.body || "");
                        }}
                      >
                        <Edit3 size={12} /> Modify
                      </button>
                      <button type="button" className="jiwa-btn jiwa-btn-danger jiwa-btn-sm" onClick={() => handleApproval(a.id, "REJECTED")}>Reject</button>
                    </div>
                  )}
                </div>
              ))
            )}
          </section>
        )}

        {tab === "files" && (
          <div className="stack">
            <GeneratedFilesView toast={onNotify} />
          </div>
        )}

        {tab === "agents" && (
          <>
            <div className="jiwa-tabs">
              {(["All", "Core", "Desktop", "Data"] as const).map((cat) => (
                <button key={cat} type="button" className={`jiwa-tab ${agentCat === cat ? "active" : ""}`} onClick={() => setAgentCat(cat)}>
                  {cat}
                </button>
              ))}
            </div>
            <div className="grid-3">
              {filteredAgents.map((ag) => (
                <div key={ag.code} className="jiwa-card filled" style={{ padding: 15, gap: 6 }}>
                  <div className="jiwa-row-between">
                    <strong style={{ fontSize: 13.5 }}>{ag.display_name || ag.code}</strong>
                    <span className={`jiwa-tag ${ag.is_enabled === false ? "bad" : "ok"}`}>
                      {AGENT_CATEGORY[ag.code] || "Core"}
                    </span>
                  </div>
                  <div className="jiwa-card-hint" style={{ fontSize: 12 }}>{ag.description || ag.role}</div>
                  <div className="jiwa-row-between" style={{ marginTop: 6 }}>
                    <span className="mono small muted">${ag.budget_usd ?? 1} · {ag.max_iterations ?? 8} iters</span>
                    <button
                      type="button"
                      className="jiwa-btn jiwa-btn-sm"
                      onClick={() => {
                        setEditingAgent(ag);
                        setAgentModel(ag.model_name || "");
                        setAgentBudget(String(ag.budget_usd ?? 1.0));
                        setAgentMaxIter(String(ag.max_iterations ?? 8));
                      }}
                    >
                      Configure
                    </button>
                  </div>
                </div>
              ))}
            </div>
            {agentExecs.length > 0 && (
              <section className="jiwa-card filled">
                <h3 className="jiwa-card-title">Recent Agent Executions</h3>
                <div className="jiwa-table-wrap">
                  <table className="jiwa-table">
                    <thead><tr><th>Agent</th><th>Status</th><th>Summary</th><th>Latency</th></tr></thead>
                    <tbody>
                      {agentExecs.slice(0, 15).map((e) => (
                        <tr key={e.id}>
                          <td className="mono">{e.agent_code}</td>
                          <td><span className={`jiwa-tag ${e.status === "COMPLETED" ? "ok" : "warn"}`}>{e.status}</span></td>
                          <td>{(e.output_summary || e.input_summary || "").slice(0, 90)}</td>
                          <td className="mono">{e.duration_ms}ms</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            )}
          </>
        )}

        {tab === "knowledge" && (
          <>
            <section className="jiwa-card filled">
              <h2 className="jiwa-card-title">Quick note</h2>
              <input className="jiwa-input" placeholder="Note title" value={noteTitle} onChange={(e) => setNoteTitle(e.target.value)} />
              <textarea className="jiwa-textarea" placeholder="Write something Orchestra should remember..." value={noteBody} onChange={(e) => setNoteBody(e.target.value)} />
              <div>
                <button
                  type="button"
                  className="jiwa-btn jiwa-btn-primary jiwa-btn-sm"
                  onClick={async () => {
                    if (!noteTitle.trim() || !noteBody.trim()) return onNotify("Enter title and content.");
                    await apiFetch("/api/v1/rag/notes", { method: "POST", body: JSON.stringify({ title: noteTitle.trim(), content: noteBody.trim() }) });
                    setNoteTitle(""); setNoteBody("");
                    onLogActivity("Saved note to RAG knowledge", "accent");
                    onNotify("Note saved.");
                    await onRefreshAll();
                  }}
                >
                  Save note
                </button>
              </div>
            </section>

            <section className="jiwa-card filled">
              <h2 className="jiwa-card-title">Index folder & query ({ragDocs.total_chunks} chunks)</h2>
              <div className="jiwa-row">
                <input className="jiwa-input" style={{ flex: 1 }} placeholder="Folder path to index" value={ragFolder} onChange={(e) => setRagFolder(e.target.value)} />
                <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={() => handlePickFolder(setRagFolder)}><FolderOpen size={14} /></button>
                <button
                  type="button"
                  className="jiwa-btn jiwa-btn-sm"
                  onClick={async () => {
                    if (!ragFolder.trim()) return;
                    const r = await apiFetch<any>("/api/v1/rag/index-folder", { method: "POST", body: JSON.stringify({ folder_path: ragFolder.trim() }) });
                    onNotify(`Indexed ${r.indexed_files ?? 0} file(s).`);
                    await onRefreshAll();
                  }}
                >
                  Index
                </button>
              </div>
              <div className="jiwa-row">
                <input className="jiwa-input" style={{ flex: 1 }} placeholder="Ask a question about your documents..." value={ragQuestion} onChange={(e) => setRagQuestion(e.target.value)} onKeyDown={async (e) => {
                  if (e.key === "Enter" && ragQuestion.trim()) {
                    const r = await apiFetch("/api/v1/rag/query", { method: "POST", body: JSON.stringify({ question: ragQuestion.trim(), top_k: 5 }) });
                    setRagAnswer(r);
                  }
                }} />
                <button
                  type="button"
                  className="jiwa-btn jiwa-btn-sm"
                  onClick={async () => {
                    if (!ragQuestion.trim()) return;
                    const r = await apiFetch("/api/v1/rag/query", { method: "POST", body: JSON.stringify({ question: ragQuestion.trim(), top_k: 5 }) });
                    setRagAnswer(r);
                  }}
                >
                  Ask
                </button>
              </div>
              {ragAnswer && <div className="jiwa-card" style={{ padding: 14, fontSize: 13.5 }}>{ragAnswer.answer}</div>}
              {ragDocs.documents?.map((doc: any) => (
                <div key={doc.id} className="jiwa-activity-row">
                  <span>{doc.file_name}</span>
                  <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={async () => { await apiFetch(`/api/v1/rag/documents/${doc.id}`, { method: "DELETE" }); await onRefreshAll(); }}>
                    <Trash2 size={12} />
                  </button>
                </div>
              ))}
            </section>
          </>
        )}

        {tab === "memory" && (
          <>
            <section className="jiwa-card filled">
              <h3 className="jiwa-card-title">Add persistent memory</h3>
              <div className="jiwa-row">
                <select className="jiwa-select" style={{ minWidth: 160 }} value={memLayer} onChange={(e) => setMemLayer(e.target.value)}>
                  <option value="WORKING">Working</option>
                  <option value="SHORT_TERM">Short-term</option>
                  <option value="LONG_TERM">Long-term</option>
                  <option value="EPISODIC">Episodic</option>
                  <option value="SEMANTIC">Semantic</option>
                </select>
                <input className="jiwa-input" style={{ flex: 1 }} placeholder="Remember a preference or fact..." value={memContent} onChange={(e) => setMemContent(e.target.value)} />
                <button
                  type="button"
                  className="jiwa-btn jiwa-btn-primary jiwa-btn-sm"
                  onClick={async () => {
                    if (!memContent.trim()) return;
                    await apiFetch("/api/v1/memory", { method: "POST", body: JSON.stringify({ layer: memLayer, content: memContent.trim() }) });
                    setMemContent("");
                    onNotify("Memory stored.");
                    await onRefreshAll();
                  }}
                >
                  Save
                </button>
              </div>
              <div className="jiwa-row">
                <input className="jiwa-input" style={{ flex: 1 }} placeholder="Semantic search memory..." value={memQuery} onChange={(e) => setMemQuery(e.target.value)} />
                <button
                  type="button"
                  className="jiwa-btn jiwa-btn-sm"
                  onClick={async () => {
                    if (!memQuery.trim()) return setMemResults(null);
                    const r = await apiFetch<any[]>("/api/v1/memory/search", { method: "POST", body: JSON.stringify({ query: memQuery.trim() }) });
                    setMemResults(r);
                  }}
                >
                  Search
                </button>
                {memResults && <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={() => setMemResults(null)}>Clear</button>}
              </div>
            </section>
            <section className="jiwa-card filled">
              {(memResults || memory).length === 0 ? (
                <p className="jiwa-card-hint">No memory records yet.</p>
              ) : (
                (memResults || memory).map((m: any) => (
                  <div key={m.id} className="jiwa-activity-row">
                    <div>
                      <span className="jiwa-tag info" style={{ marginRight: 8 }}>{m.layer}</span>
                      <span>{m.content}</span>
                    </div>
                    <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={async () => { await apiFetch(`/api/v1/memory/${m.id}`, { method: "DELETE" }); await onRefreshAll(); }}>
                      <Trash2 size={12} />
                    </button>
                  </div>
                ))
              )}
            </section>
          </>
        )}

        {tab === "tools" && (
          <>
            <div className="jiwa-tabs">
              {toolCats.map((c) => (
                <button key={c} type="button" className={`jiwa-tab ${toolCat === c ? "active" : ""}`} onClick={() => setToolCat(c)}>
                  {c}
                </button>
              ))}
            </div>
            <section className="jiwa-card filled">
              <div className="jiwa-table-wrap">
                <table className="jiwa-table">
                  <thead><tr><th>Tool</th><th>Category</th><th>Risk</th><th>Description</th></tr></thead>
                  <tbody>
                    {filteredTools.map((t) => (
                      <tr key={t.id}>
                        <td className="mono" style={{ color: "var(--text)" }}>{t.tool_id}</td>
                        <td>{t.category}</td>
                        <td><span className={`jiwa-tag ${t.risk_level === "HIGH" ? "bad" : t.risk_level === "MEDIUM" ? "warn" : "ok"}`}>{t.risk_level}</span></td>
                        <td>{t.description}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
            {toolExecs.length > 0 && (
              <section className="jiwa-card filled">
                <h3 className="jiwa-card-title">Tool Executions ({toolExecs.length})</h3>
                <div className="jiwa-table-wrap">
                  <table className="jiwa-table">
                    <thead><tr><th>Tool</th><th>Agent</th><th>Status</th><th>Duration</th></tr></thead>
                    <tbody>
                      {toolExecs.slice(0, 12).map((ex) => (
                        <tr key={ex.id}>
                          <td className="mono">{ex.tool_id}</td>
                          <td className="mono">{ex.agent_code}</td>
                          <td><span className={`jiwa-tag ${ex.status === "SUCCESS" || ex.status === "COMPLETED" ? "ok" : "warn"}`}>{ex.status}</span></td>
                          <td className="mono">{ex.duration_ms}ms</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            )}
          </>
        )}
      </div>

      {/* Approval Modify Modal */}
      {editingApproval && (
        <div className="jiwa-modal-backdrop" onClick={() => setEditingApproval(null)}>
          <div className="jiwa-modal" onClick={(e) => e.stopPropagation()}>
            <h3 className="jiwa-card-title">Modify & Approve</h3>
            <div><label className="jiwa-label">To</label><input className="jiwa-input" value={editTo} onChange={(e) => setEditTo(e.target.value)} /></div>
            <div><label className="jiwa-label">Subject</label><input className="jiwa-input" value={editSubj} onChange={(e) => setEditSubj(e.target.value)} /></div>
            <div><label className="jiwa-label">Body</label><textarea className="jiwa-textarea" value={editBody} onChange={(e) => setEditBody(e.target.value)} /></div>
            <div className="jiwa-row" style={{ justifyContent: "flex-end" }}>
              <button type="button" className="jiwa-btn" onClick={() => setEditingApproval(null)}>Cancel</button>
              <button type="button" className="jiwa-btn jiwa-btn-primary" onClick={() => handleApproval(editingApproval.id, "MODIFIED", { to: editTo, subject: editSubj, body: editBody })}>
                Save & Approve
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Agent Config Modal */}
      {editingAgent && (
        <div className="jiwa-modal-backdrop" onClick={() => setEditingAgent(null)}>
          <div className="jiwa-modal" onClick={(e) => e.stopPropagation()}>
            <h3 className="jiwa-card-title">Configure {editingAgent.display_name || editingAgent.code}</h3>
            <div><label className="jiwa-label">Model Override</label><input className="jiwa-input" value={agentModel} onChange={(e) => setAgentModel(e.target.value)} placeholder="Default provider model" /></div>
            <div className="grid-2">
              <div><label className="jiwa-label">Budget (USD)</label><input className="jiwa-input" type="number" step="0.1" value={agentBudget} onChange={(e) => setAgentBudget(e.target.value)} /></div>
              <div><label className="jiwa-label">Max Iterations</label><input className="jiwa-input" type="number" value={agentMaxIter} onChange={(e) => setAgentMaxIter(e.target.value)} /></div>
            </div>
            <div className="jiwa-row" style={{ justifyContent: "flex-end" }}>
              <button type="button" className="jiwa-btn" onClick={() => setEditingAgent(null)}>Cancel</button>
              <button type="button" className="jiwa-btn jiwa-btn-primary" onClick={saveAgentConfig}>Save</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
