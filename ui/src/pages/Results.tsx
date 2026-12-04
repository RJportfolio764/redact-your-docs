import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { navigate } from "../App";
import { CategoryChips, PageCanvas, TermChips, VerifyBadge, countsByCategory } from "../components";
import { STYLE_OPTIONS, plural, type Category, type FilePlan, type JobOptions, type Plan } from "../types";

export function useJob(jobId: string) {
  const [plan, setPlan] = useState<Plan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const timer = useRef<number | null>(null);
  const refresh = async () => {
    try {
      const p = await api.getJob(jobId);
      setPlan(p);
      setError(null);
      if (p.status === "analyzing" || p.status === "applying" || p.status === "queued") timer.current = window.setTimeout(refresh, 700);
    } catch (e) {
      setError(String(e));
    }
  };
  useEffect(() => {
    refresh();
    return () => {
      if (timer.current) clearTimeout(timer.current);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId]);
  return { plan, setPlan, error, refresh };
}

const copiedResetMs = 2500;
const INCLUDE_NOTE_KEY = "copyIncludeAiNote";

/** "Include instructions for the AI" next to "Copy text for AI": on by default, remembered in this browser. */
function useIncludeNote() {
  const [on, setOn] = useState<boolean>(() => {
    try {
      return localStorage.getItem(INCLUDE_NOTE_KEY) !== "0";
    } catch {
      return true;
    }
  });
  const set = (v: boolean) => {
    setOn(v);
    try {
      localStorage.setItem(INCLUDE_NOTE_KEY, v ? "1" : "0");
    } catch {
      /* ignore */
    }
  };
  return [on, set] as const;
}

function FileCard({ jobId, file, done, includeNote, setIncludeNote }: {
  jobId: string; file: FilePlan; done: boolean; includeNote: boolean; setIncludeNote: (v: boolean) => void;
}) {
  const counts = countsByCategory(file.findings);
  const enabled = file.findings.filter((f) => f.enabled);
  const [copied, setCopied] = useState<"idle" | "ok" | "nonote" | "failed">("idle");
  const copy = () => {
    // Start the clipboard write inside the click itself: Safari refuses navigator.clipboard.writeText once the click
    // has been "used up" by awaiting the text first. ClipboardItem accepts a promise of the content instead.
    // With "Include instructions for the AI" the server puts the note from PASTE-INTO-YOUR-AI.md first.
    const result = api.textForAi(jobId, file.file_id, includeNote);
    const text = result.then((r) => r.text);
    let done: Promise<void>;
    if (typeof ClipboardItem !== "undefined" && navigator.clipboard?.write) {
      done = navigator.clipboard.write([new ClipboardItem({ "text/plain": text.then((t) => new Blob([t], { type: "text/plain" })) })]);
    } else {
      done = text.then((t) => navigator.clipboard.writeText(t));
    }
    done.then(
      () => result.then((r) => setCopied(r.noteMissing ? "nonote" : "ok")),
      () => setCopied("failed"),
    ).finally(() => setTimeout(() => setCopied("idle"), copiedResetMs));
  };
  return (
    <div className="card filecard">
      <h3>{file.name}</h3>
      <div className="row small">
        <span className="pill">{file.kind.toUpperCase()}{file.pages.length > 1 ? ` · ${file.pages.length} pages` : ""}</span>
        {file.is_tax_form && <span className="pill warn">Tax form: {file.tax_form_kinds.join(", ") || "yes"}</span>}
        {file.pages.some((p) => p.is_scanned) && <span className="pill">scanned · {file.pages.find((p) => p.is_scanned)?.ocr_engine}</span>}
      </div>
      <div className="thumb">
        {file.pages[0]?.preview_url ? (
          <PageCanvas page={file.pages[0]} findings={file.findings} />
        ) : (
          <pre>{file.text_preview?.slice(0, 1200) || "(no preview)"}</pre>
        )}
      </div>
      {file.status === "failed" ? (
        <div className="verify bad">✗ {file.warnings.join("; ")}</div>
      ) : (
        <>
          <div className="counts">
            {counts.length ? counts.map((c) => <span key={c.key}>{c.label}: {c.n}</span>) : <span>nothing found</span>}
          </div>
          {file.warnings.length > 0 && <div className="warnings">{file.warnings.slice(0, 3).join(" · ")}</div>}
          <VerifyBadge status={file.status} verify={file.verify} />
          <div className="row">
            <a className="btn small" href={`#/jobs/${jobId}/files/${file.file_id}`}>Review {plural(enabled.length, "item")}</a>
            {done && file.output_name && (
              <>
                <button className="btn small" onClick={() => api.download(jobId, file.file_id)}>Download {file.output_name}</button>
                {file.text_withheld ? (
                  <div className="verify warn" role="status">{file.text_withheld}</div>
                ) : (
                <span className="copyai">
                  <button className="btn small" onClick={copy} title={copied === "failed" ? "The browser did not allow copying. Download the file instead, or try again." : "Copies the redacted text, ready to paste into ChatGPT, Claude or another AI."}>
                    {copied === "ok" ? "Copied ✓" : copied === "nonote" ? "Copied ✓ (without instructions)" : copied === "failed" ? "Could not copy — try again" : "Copy text for AI"}
                  </button>
                  <label className="toggle small" title="Puts a short note first that tells the AI what [PERSON_1] and the other placeholders mean, so you do not need to paste it separately.">
                    <input type="checkbox" checked={includeNote} onChange={(e) => setIncludeNote(e.target.checked)} /> Include instructions for the AI
                  </label>
                </span>
                )}
              </>
            )}
          </div>
        </>
      )}
    </div>
  );
}

export function Results({ jobId }: { jobId: string }) {
  const { plan, setPlan, error } = useJob(jobId);
  const [busy, setBusy] = useState(false);
  const [includeNote, setIncludeNote] = useIncludeNote();
  if (error) return <main className="container"><div className="banner bad">{error} — <a href="#/">start over</a></div></main>;
  if (!plan) return <main className="container"><div className="muted">Loading…</div></main>;

  const analyzing = plan.status === "analyzing" || plan.status === "queued";
  const applying = plan.status === "applying";
  const done = plan.status === "done";
  const total = plan.files.reduce((n, f) => n + f.findings.filter((x) => x.enabled).length, 0);
  // Restore lists the different values it can put back; the same name found twice is 2 items but 1 value.
  const values = Object.keys(plan.pseudonyms || {}).length;
  const pg = plan.progress || {};
  const pct = pg.pages ? Math.round((((pg.file_idx || 0) + (pg.page || 0) / pg.pages) / (pg.files || 1)) * 100) : 0;

  const patch = async (body: Record<string, unknown>) => {
    setBusy(true);
    try {
      setPlan(await api.patch(jobId, body));
    } finally {
      setBusy(false);
    }
  };
  const apply = async () => {
    setBusy(true);
    try {
      await api.apply(jobId);
      setPlan({ ...plan, status: "applying" });
      const poll = async () => {
        const p = await api.getJob(jobId);
        setPlan(p);
        if (p.status === "applying") setTimeout(poll, 700);
        else setBusy(false);
      };
      setTimeout(poll, 500);
    } catch (e) {
      alert(String(e));
      setBusy(false);
    }
  };
  const opts: JobOptions = plan.options;

  return (
    <main className="container">
      {(analyzing || applying) && (
        <div className="card" style={{ marginBottom: 14 }}>
          <div className="row">
            <strong>{applying ? "Redacting and verifying…" : "Reading your files…"}</strong>
            <span className="muted small">{pg.stage === "extract" ? "OCR" : pg.stage === "detect" ? "detecting" : ""} {pg.file ? `${pg.file}` : ""}{pg.pages ? ` — page ${pg.page}/${pg.pages}` : ""}</span>
          </div>
          <div className="progress"><div style={{ width: `${applying ? 100 : Math.max(5, pct)}%` }} /></div>
        </div>
      )}
      {plan.error && <div className="banner bad">{plan.error}</div>}

      {!analyzing && (
        <div className="card" style={{ marginBottom: 14 }}>
          <div className="row" style={{ justifyContent: "space-between" }}>
            <div>
              {done ? (
                <>
                  <strong>{plural(total, "item")} {total === 1 ? "was" : "were"} redacted</strong> in {plural(plan.files.length, "file")}
                  {values > 0 && values !== total && (
                    <span className="muted"> ({plural(values, "different value")}: some appear more than once. Restore shows {plural(values, "replaced value")}.)</span>
                  )}
                  <div className="muted small">Download the redacted files below. Each file shows whether its check passed. Look over each one before you share it.</div>
                </>
              ) : (
                <>
                  <strong>{plural(total, "item")} will be redacted</strong> in {plural(plan.files.length, "file")}
                  <div className="muted small">Untick categories, add terms to keep, or open Review to toggle single items. Then redact.</div>
                </>
              )}
            </div>
            <div className="row">
              <select value={opts.replacement_style} disabled={busy || done} onChange={(e) => patch({ replacement_style: e.target.value })}>
                {STYLE_OPTIONS.map((s) => <option key={s.value} value={s.value}>{s.short}</option>)}
              </select>
              {done ? (
                <button className="btn primary" onClick={() => api.download(jobId)}>Download all (.zip)</button>
              ) : (
                <button className="btn primary" disabled={busy || applying} onClick={apply}>Redact everything found</button>
              )}
            </div>
          </div>
          <div style={{ marginTop: 12 }}>
            <CategoryChips value={opts.categories} onChange={(categories: Category[]) => patch({ categories })} />
          </div>
          <div className="optgrid">
            <div>
              <label className="block muted small">Always keep</label>
              <TermChips value={opts.allow_terms} onChange={(allow_terms) => patch({ allow_terms })} placeholder="term to keep…" />
            </div>
            <div>
              <label className="block muted small">Always redact</label>
              <TermChips value={opts.deny_terms} onChange={(deny_terms) => patch({ deny_terms })} placeholder="term to always redact…" />
            </div>
          </div>
          {done && (
            <div className="banner" style={{ marginTop: 12 }}>
              The real values are saved on this Mac only (never in the downloads). When the AI answers, paste its answer into <a href="#/restore">Restore</a> to put the real values back.
            </div>
          )}
        </div>
      )}

      <div className="grid">
        {plan.files.map((f) => (
          <FileCard key={f.file_id} jobId={jobId} file={f} done={done} includeNote={includeNote} setIncludeNote={setIncludeNote} />
        ))}
      </div>
      <div className="row" style={{ marginTop: 20 }}>
        <button
          className="btn small"
          onClick={async () => {
            await api.deleteJob(jobId);
            navigate("#/");
          }}
        >
          Delete these files from the temp folder
        </button>
        <span className="muted small">Files are kept in a private temp folder for 30 minutes and then purged.</span>
      </div>
    </main>
  );
}
