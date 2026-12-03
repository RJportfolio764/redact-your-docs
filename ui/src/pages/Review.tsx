import { useMemo, useState } from "react";
import { api } from "../api";
import { PageCanvas } from "../components";
import { CATEGORIES, type Box, type Finding } from "../types";
import { useJob } from "./Results";

function TextWithMarks({ text, findings, highlight, onToggle }: { text: string; findings: Finding[]; highlight: string | null; onToggle: (f: Finding) => void }) {
  const spans = findings.filter((f) => f.span && f.location === "text").sort((a, b) => a.span![0] - b.span![0]);
  const parts: JSX.Element[] = [];
  let pos = 0;
  spans.forEach((f, i) => {
    const [s, e] = f.span!;
    if (s < pos) return;
    parts.push(<span key={"t" + i}>{text.slice(pos, s)}</span>);
    parts.push(
      <mark key={f.id} className={(f.enabled ? "" : "off ") + (f.id === highlight ? "hl" : "")} title={`${f.type} · ${f.reasons.join("; ")}`} onClick={() => onToggle(f)}>
        {text.slice(s, e)}
      </mark>,
    );
    pos = e;
  });
  parts.push(<span key="end">{text.slice(pos)}</span>);
  return <div className="textpreview">{parts}</div>;
}

export function Review({ jobId, fileId }: { jobId: string; fileId: string }) {
  const { plan, setPlan, error } = useJob(jobId);
  const [highlight, setHighlight] = useState<string | null>(null);
  const [drawMode, setDrawMode] = useState(false);
  const [hideOff, setHideOff] = useState(false);
  const [busy, setBusy] = useState(false);
  const file = plan?.files.find((f) => f.file_id === fileId);

  const groups = useMemo(() => {
    const m = new Map<string, Finding[]>();
    for (const f of file?.findings || []) m.set(f.category, [...(m.get(f.category) || []), f]);
    return CATEGORIES.filter((c) => m.has(c.key)).map((c) => ({ ...c, items: m.get(c.key)! }));
  }, [file]);

  if (error) return <main className="container"><div className="banner bad">{error}</div></main>;
  if (!plan || !file) return <main className="container"><div className="muted">Loading…</div></main>;
  const locked = plan.status === "done" || plan.status === "applying";

  const patch = async (body: Record<string, unknown>) => {
    setBusy(true);
    try {
      setPlan(await api.patch(jobId, body));
    } catch (e) {
      alert(String(e));
    } finally {
      setBusy(false);
    }
  };
  const toggle = (f: Finding) => !locked && patch({ set: [{ id: f.id, enabled: !f.enabled }] });
  const setAll = (items: Finding[], enabled: boolean) => !locked && patch({ set: items.map((f) => ({ id: f.id, enabled })) });
  const addBox = (box: Box) => patch({ add: [{ file_id: fileId, type: "CUSTOM", text: "manual box", boxes: [box] }] });

  return (
    <main className="container">
      <div className="row" style={{ justifyContent: "space-between", marginBottom: 12 }}>
        <div className="row">
          <a className="btn small" href={`#/jobs/${jobId}`}>← Back</a>
          <strong>{file.name}</strong>
          {file.is_tax_form && <span className="pill warn">Tax form</span>}
          <span className="muted small">{file.findings.filter((f) => f.enabled).length} of {file.findings.length} items selected</span>
        </div>
        <div className="row">
          {file.pages.length > 0 && (
            <label className="toggle"><input type="checkbox" checked={drawMode} onChange={(e) => setDrawMode(e.target.checked)} disabled={locked} /> Draw a box</label>
          )}
          <label className="toggle"><input type="checkbox" checked={hideOff} onChange={(e) => setHideOff(e.target.checked)} /> Hide unticked</label>
          {!locked && (
            <button
              className="btn primary small"
              disabled={busy}
              onClick={async () => {
                await api.apply(jobId);
                window.location.hash = `#/jobs/${jobId}`;
              }}
            >
              Redact & verify
            </button>
          )}
        </div>
      </div>
      {locked && <div className="banner" style={{ marginBottom: 12 }}>This job has been applied; findings are read-only. Download from the results page.</div>}

      <div className="review">
        <div className="pages">
          {file.pages.length > 0 ? (
            file.pages.map((p) => (
              <PageCanvas
                key={p.index}
                page={p}
                findings={file.findings.filter((f) => !hideOff || f.enabled)}
                highlight={highlight}
                onClickBox={toggle}
                onDraw={addBox}
                drawMode={drawMode}
              />
            ))
          ) : file.kind === "text" && file.text_preview ? (
            <TextWithMarks text={file.text_preview} findings={file.findings} highlight={highlight} onToggle={toggle} />
          ) : (
            <div className="textpreview">{file.text_preview || "(no preview available)"}</div>
          )}
        </div>
        <aside className="findings">
          {groups.length === 0 && <div className="card muted">Nothing was found in this file. Use "Draw a box" or an always-redact term if something should be hidden.</div>}
          {groups.map((g) => (
            <div className="fgroup card" key={g.key}>
              <h4>
                <span>{g.label} ({g.items.filter((f) => f.enabled).length}/{g.items.length})</span>
                {!locked && (
                  <span>
                    <a href="#" onClick={(e) => { e.preventDefault(); setAll(g.items, true); }}>all</a> · <a href="#" onClick={(e) => { e.preventDefault(); setAll(g.items, false); }}>none</a>
                  </span>
                )}
              </h4>
              {g.items.filter((f) => !hideOff || f.enabled).map((f) => (
                <div
                  key={f.id}
                  className={"fitem " + (f.enabled ? "" : "off ") + (f.id === highlight ? "hl" : "")}
                  onMouseEnter={() => setHighlight(f.id)}
                  onMouseLeave={() => setHighlight(null)}
                  onClick={() => toggle(f)}
                >
                  <input type="checkbox" checked={f.enabled} readOnly disabled={locked} />
                  <div className="t">
                    <div className="txt">{f.type === "FACE" ? "face" : f.text}</div>
                    <div className="meta" title={f.reasons.join("\n")}>
                      {f.type} · {Math.round(f.score * 100)}% · {f.page !== null ? `p${f.page + 1}` : f.location} · {f.reasons[0] || f.sources[0]}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          ))}
        </aside>
      </div>
    </main>
  );
}
