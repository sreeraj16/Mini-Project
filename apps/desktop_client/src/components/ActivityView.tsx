import React, { useMemo, useState } from "react";
import { ShieldCheck } from "lucide-react";
import { apiFetch } from "../api";
import { ActivityEvent, JiwaPrefs } from "../types";
import { HorizontalBars, StatusDonut } from "./Charts";

type ActTab = "recent" | "analytics" | "audit" | "diagnostics";

export function ActivityView({
  events,
  prefs,
  summary,
  agentExecs,
  audit,
  arch,
  onUpdatePrefs,
  onClear,
  onNotify,
}: {
  events: ActivityEvent[];
  prefs: JiwaPrefs;
  summary: any;
  agentExecs: any[];
  audit: any[];
  arch: any;
  onUpdatePrefs: (patch: Partial<JiwaPrefs>) => void;
  onClear: () => void;
  onNotify: (msg: string) => void;
}) {
  const [tab, setTab] = useState<ActTab>("recent");
  const [auditFilter, setAuditFilter] = useState("");
  const [auditVerify, setAuditVerify] = useState<any>(null);

  const filteredAudit = useMemo(
    () => audit.filter((a) => !auditFilter || (a.event_type || "").toLowerCase().includes(auditFilter.toLowerCase())),
    [audit, auditFilter]
  );

  const latencyBars = useMemo(() => {
    const map: Record<string, { s: number; c: number }> = {};
    for (const e of agentExecs) {
      map[e.agent_code] ||= { s: 0, c: 0 };
      map[e.agent_code].s += e.duration_ms || 0;
      map[e.agent_code].c += 1;
    }
    return Object.entries(map)
      .map(([label, v]) => ({ label, value: Math.round(v.s / v.c) }))
      .sort((a, b) => b.value - a.value);
  }, [agentExecs]);

  return (
    <div className="jiwa-page">
      <div className={`jiwa-page-inner ${tab !== "recent" ? "full" : ""}`}>
        <div className="jiwa-row-between">
          <h1 className="jiwa-page-title">Activity</h1>
          <div className="jiwa-tabs" style={{ paddingBottom: 0 }}>
            <button type="button" className={`jiwa-tab ${tab === "recent" ? "active" : ""}`} onClick={() => setTab("recent")}>Recent</button>
            <button type="button" className={`jiwa-tab ${tab === "analytics" ? "active" : ""}`} onClick={() => setTab("analytics")}>Analytics</button>
            <button type="button" className={`jiwa-tab ${tab === "audit" ? "active" : ""}`} onClick={() => setTab("audit")}>Audit Logs</button>
            <button type="button" className={`jiwa-tab ${tab === "diagnostics" ? "active" : ""}`} onClick={() => setTab("diagnostics")}>Diagnostics</button>
          </div>
        </div>

        {tab === "recent" && (
          <>
            <section className="jiwa-card">
              <label className="jiwa-checkbox-row">
                <input
                  type="checkbox"
                  checked={prefs.send_anonymous_diagnostics}
                  onChange={(e) => onUpdatePrefs({ send_anonymous_diagnostics: e.target.checked })}
                />
                <span>Share anonymous diagnostics to help improve Orchestra</span>
              </label>
              <p className="jiwa-card-hint" style={{ paddingLeft: 26 }}>
                Optional crash reports include app version, OS, device and network information only. Never includes
                commands, recordings, screenshots or API keys.
              </p>
            </section>

            <div className="jiwa-row-between" style={{ marginTop: 4 }}>
              <span style={{ fontSize: 13.5, fontWeight: 500, color: "var(--text-2)" }}>Recent events</span>
            </div>

            <div>
              <button type="button" className="jiwa-btn jiwa-btn-sm" onClick={onClear}>Clear</button>
            </div>

            <div className="jiwa-activity-list">
              {events.length === 0 ? (
                <div className="jiwa-card-hint" style={{ padding: "18px 4px" }}>No recent events yet.</div>
              ) : (
                events.map((ev) => (
                  <div key={ev.id} className="jiwa-activity-row">
                    <span className={`jiwa-activity-msg ${ev.tone || "default"}`}>
                      {ev.message}
                      {ev.detail ? (
                        <span className="muted" style={{ fontWeight: 400, marginLeft: 8, fontSize: 12 }}>
                          {ev.detail}
                        </span>
                      ) : null}
                    </span>
                    <span className="jiwa-activity-time">{ev.time}</span>
                  </div>
                ))
              )}
            </div>
          </>
        )}

        {tab === "analytics" && (
          <>
            <div className="grid-4">
              <div className="kpi-card"><div className="kpi-lbl">Total Workflows</div><div className="kpi-val">{summary?.total_workflows ?? 0}</div></div>
              <div className="kpi-card"><div className="kpi-lbl">Agent Executions</div><div className="kpi-val">{agentExecs.length}</div></div>
              <div className="kpi-card"><div className="kpi-lbl">Audit Events</div><div className="kpi-val">{audit.length}</div></div>
              <div className="kpi-card"><div className="kpi-lbl">Avg Latency</div><div className="kpi-val">{latencyBars.length ? `${Math.round(latencyBars.reduce((s, b) => s + b.value, 0) / latencyBars.length)}ms` : "—"}</div></div>
            </div>
            <div className="grid-2">
              <section className="jiwa-card filled">
                <h3 className="jiwa-card-title">Workflow Status</h3>
                <StatusDonut counts={summary?.workflow_status_counts || {}} />
              </section>
              <section className="jiwa-card filled">
                <h3 className="jiwa-card-title">Avg Agent Latency</h3>
                <HorizontalBars items={latencyBars.slice(0, 8)} unit="ms" />
              </section>
            </div>
          </>
        )}

        {tab === "audit" && (
          <>
            <div className="jiwa-row-between">
              <input className="jiwa-input" style={{ maxWidth: 320 }} placeholder="Filter by event type..." value={auditFilter} onChange={(e) => setAuditFilter(e.target.value)} />
              <div className="jiwa-row">
                {auditVerify && (
                  <span className={`jiwa-tag ${auditVerify.valid ? "ok" : "bad"}`}>
                    {auditVerify.valid ? `Hash chain verified (${auditVerify.checked_count})` : "Chain mismatch!"}
                  </span>
                )}
                <button
                  type="button"
                  className="jiwa-btn jiwa-btn-primary jiwa-btn-sm"
                  onClick={async () => {
                    try {
                      const res = await apiFetch("/api/v1/audit/verify");
                      setAuditVerify(res);
                      onNotify(res.valid ? "Tamper-evident hash chain verified." : "Integrity check failed!");
                    } catch (e: any) {
                      onNotify(e.message);
                    }
                  }}
                >
                  <ShieldCheck size={13} /> Verify Hash Chain
                </button>
              </div>
            </div>
            <section className="jiwa-card filled">
              <div className="jiwa-table-wrap">
                <table className="jiwa-table">
                  <thead><tr><th>Event</th><th>Actor</th><th>Resource</th><th>Outcome</th><th>Hash</th></tr></thead>
                  <tbody>
                    {filteredAudit.slice(0, 40).map((ev) => (
                      <tr key={ev.id}>
                        <td className="mono" style={{ color: "var(--text)" }}>{ev.event_type}</td>
                        <td>{ev.actor_type}</td>
                        <td className="mono">{ev.resource_id || ev.resource_type}</td>
                        <td><span className={`jiwa-tag ${ev.outcome === "SUCCESS" ? "ok" : "warn"}`}>{ev.outcome}</span></td>
                        <td className="mono">{String(ev.entry_hash || "").slice(0, 10)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          </>
        )}

        {tab === "diagnostics" && (
          <>
            <div className="grid-3">
              <div className="kpi-card"><div className="kpi-lbl">Database</div><div className="kpi-val" style={{ fontSize: 18 }}>{arch?.database_healthy ? "Healthy" : "Degraded"}</div></div>
              <div className="kpi-card"><div className="kpi-lbl">Broker Events Seen</div><div className="kpi-val">{arch?.broker_events_seen ?? 0}</div></div>
              <div className="kpi-card"><div className="kpi-lbl">Dead Letter Queue</div><div className="kpi-val">{arch?.broker_dlq ?? 0}</div></div>
            </div>
            <section className="jiwa-card filled">
              <h3 className="jiwa-card-title">15-Service Microservices Topology</h3>
              <div className="jiwa-table-wrap">
                <table className="jiwa-table">
                  <thead><tr><th>Code</th><th>Service</th><th>Layer</th><th>Port</th><th>Status</th><th>Owns</th><th>Records</th></tr></thead>
                  <tbody>
                    {(arch?.services || []).map((svc: any) => (
                      <tr key={svc.code}>
                        <td className="mono" style={{ fontWeight: 700 }}>{svc.code}</td>
                        <td style={{ color: "var(--text)", fontWeight: 500 }}>{svc.name}</td>
                        <td>{svc.layer}</td>
                        <td className="mono">{svc.port}</td>
                        <td><span className={`jiwa-tag ${svc.status === "ONLINE" ? "ok" : "warn"}`}>{svc.status}</span></td>
                        <td>{svc.owns}</td>
                        <td className="mono">{svc.records}</td>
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
