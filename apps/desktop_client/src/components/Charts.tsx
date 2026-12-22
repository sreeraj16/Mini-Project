import React from "react";

export function StatusDonut({ counts }: { counts: Record<string, number> }) {
  const entries = Object.entries(counts || {}).filter(([, v]) => v > 0);
  const total = entries.reduce((s, [, v]) => s + v, 0);
  if (!total) return <div className="empty-state">No workflow status data yet.</div>;

  const colorMap: Record<string, string> = {
    COMPLETED: "#10b981",
    WAITING_FOR_APPROVAL: "#f59e0b",
    RUNNING: "#38bdf8",
    PAUSED: "#a78bfa",
    FAILED: "#f43f5e",
    CANCELLED: "#64748b",
  };

  let offset = 0;
  const radius = 56;
  const circ = 2 * Math.PI * radius;

  return (
    <div className="row" style={{ gap: 22, alignItems: "center" }}>
      <svg width={148} height={148} viewBox="0 0 148 148">
        <circle cx={74} cy={74} r={radius} fill="none" stroke="rgba(148,163,184,0.14)" strokeWidth={18} />
        {entries.map(([k, v]) => {
          const frac = v / total;
          const dash = frac * circ;
          const seg = (
            <circle
              key={k}
              cx={74}
              cy={74}
              r={radius}
              fill="none"
              stroke={colorMap[k] || "#38bdf8"}
              strokeWidth={18}
              strokeDasharray={`${dash} ${circ - dash}`}
              strokeDashoffset={-offset}
              transform="rotate(-90 74 74)"
            />
          );
          offset += dash;
          return seg;
        })}
        <text x={74} y={71} textAnchor="middle" fill="#eef2ff" fontSize={22} fontWeight={800}>
          {total}
        </text>
        <text x={74} y={88} textAnchor="middle" fill="#94a3b8" fontSize={10}>
          WORKFLOWS
        </text>
      </svg>
      <div className="stack" style={{ gap: 7, flex: 1 }}>
        {entries.map(([k, v]) => (
          <div key={k} className="row" style={{ justifyContent: "space-between" }}>
            <span className="row" style={{ gap: 7 }}>
              <span style={{ width: 9, height: 9, borderRadius: 999, background: colorMap[k] || "#38bdf8" }} />
              <span className="small">{k}</span>
            </span>
            <span className="mono small">
              {v} ({Math.round((v / total) * 100)}%)
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

export function HorizontalBars({ items, unit = "" }: { items: { label: string; value: number; color?: string }[]; unit?: string }) {
  if (!items.length) return <div className="empty-state">No metrics recorded yet.</div>;
  const max = Math.max(...items.map((i) => i.value), 1);
  return (
    <div className="stack" style={{ gap: 10 }}>
      {items.map((item) => (
        <div key={item.label}>
          <div className="row" style={{ justifyContent: "space-between", marginBottom: 4 }}>
            <span className="small mono">{item.label}</span>
            <span className="small mono muted">
              {item.value}
              {unit}
            </span>
          </div>
          <div className="bar-track">
            <div
              className="bar-fill"
              style={{
                width: `${Math.max(4, (item.value / max) * 100)}%`,
                background: item.color,
              }}
            />
          </div>
        </div>
      ))}
    </div>
  );
}

export function WorkflowDAG({ graph }: { graph: any }) {
  if (!graph?.nodes?.length) return <div className="empty-state">No workflow graph nodes yet.</div>;
  const groups: Record<number, any[]> = {};
  for (const n of graph.nodes) {
    const g = n.parallel_group ?? 0;
    (groups[g] ||= []).push(n);
  }
  const groupKeys = Object.keys(groups).map(Number).sort((a, b) => a - b);
  const colW = 236;
  const nodeW = 198;
  const nodeH = 78;
  const pos: Record<string, { x: number; y: number }> = {};
  let maxRows = 1;
  groupKeys.forEach((g, ci) => {
    maxRows = Math.max(maxRows, groups[g].length);
    groups[g].forEach((n, ri) => {
      pos[n.id] = { x: 24 + ci * colW, y: 24 + ri * 106 };
    });
  });
  const width = Math.max(720, groupKeys.length * colW + 40);
  const height = Math.max(210, maxRows * 112 + 24);
  const strokeFor = (st: string) =>
    st === "COMPLETED" ? "#10b981" : st === "WAITING_FOR_APPROVAL" ? "#f59e0b" : st === "FAILED" ? "#f43f5e" : "#38bdf8";

  return (
    <div className="dag-wrap">
      <svg width={width} height={height} style={{ display: "block" }}>
        <defs>
          <marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
            <path d="M0,0 L8,4 L0,8 Z" fill="#64748b" />
          </marker>
        </defs>
        {(graph.edges || []).map((e: any, idx: number) => {
          const a = pos[e.from];
          const b = pos[e.to];
          if (!a || !b) return null;
          return (
            <path
              key={idx}
              d={`M ${a.x + nodeW} ${a.y + nodeH / 2} C ${a.x + nodeW + 22} ${a.y + nodeH / 2}, ${b.x - 22} ${b.y + nodeH / 2}, ${b.x} ${b.y + nodeH / 2}`}
              fill="none"
              stroke="#64748b"
              strokeWidth={1.6}
              markerEnd="url(#arrow)"
            />
          );
        })}
        {graph.nodes.map((n: any) => {
          const p = pos[n.id];
          const col = strokeFor(n.status);
          return (
            <g key={n.id} transform={`translate(${p.x},${p.y})`}>
              <rect width={nodeW} height={nodeH} rx={11} fill="#0b111d" stroke={col} strokeWidth={1.8} />
              <text x={12} y={24} fill="#eef2ff" fontSize={11.5} fontWeight={700}>
                {n.title.length > 26 ? n.title.slice(0, 25) + "…" : n.title}
              </text>
              <text x={12} y={42} fill="#94a3b8" fontSize={10}>
                {n.agent} · {n.risk_level}
              </text>
              <text x={12} y={62} fill={col} fontSize={10} fontWeight={700}>
                {n.status} ({n.verification_status})
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
