import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { navigate } from "../App";
import { OptionsPanel } from "../components";
import { DEFAULT_OPTIONS, type Health, type JobOptions, type OllamaStatus, isLlmReady, plural } from "../types";

// Server too old to report Ollama status (or health without it): treat deep scan as unavailable, not "checking".
const NO_OLLAMA: OllamaStatus = { url: null, model: null, reachable: false, model_present: false, models: [], error: null };

const ACCEPT = ".pdf,.jpg,.jpeg,.png,.webp,.heic,.heif,.tif,.tiff,.txt,.md,.csv,.tsv,.json,.html,.log,.docx,.xlsx,.pptx";

export function loadOptions(): JobOptions {
  try {
    const raw = localStorage.getItem("options");
    // use_llm is deliberately never restored: deep scan is a per-session opt-in
    if (raw) return { ...DEFAULT_OPTIONS, ...JSON.parse(raw), use_llm: false };
  } catch {
    /* ignore */
  }
  return DEFAULT_OPTIONS;
}

export function Drop({ health }: { health: Health | null }) {
  const [tab, setTab] = useState<"files" | "paste">("files");
  const [options, setOptions] = useState<JobOptions>(loadOptions);
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const llmReady = isLlmReady(health ? health.ollama ?? NO_OLLAMA : null);
  const effective = (): JobOptions => ({ ...options, use_llm: options.use_llm && llmReady });
  useEffect(() => {
    try {
      localStorage.setItem("options", JSON.stringify({ ...options, use_llm: false }));
    } catch {
      /* ignore */
    }
  }, [options]);

  const submit = async (files: File[]) => {
    if (!files.length) return;
    setBusy(true);
    setError(null);
    try {
      const { job_id } = await api.createJob(files, effective());
      navigate(`#/jobs/${job_id}`);
    } catch (e) {
      setError(String(e));
      setBusy(false);
    }
  };

  // paste mode
  const [text, setText] = useState("");
  const [out, setOut] = useState<{ text: string; map_id: string; n: number } | null>(null);
  const scrub = async () => {
    setBusy(true);
    setError(null);
    try {
      const r = await api.scrub(text, effective());
      setOut({ text: r.text, map_id: r.map_id, n: (r.findings as unknown[]).length });
    } catch (e) {
      setError(String(e));
    }
    setBusy(false);
  };

  return (
    <main className="container">
      <div className="hero">
        <h1>Scrub your documents before they go into an AI</h1>
        <p>Names, SSNs, account numbers, addresses, faces — found and removed on this Mac. Nothing is uploaded. The AI still gets a readable document.</p>
        <div className="tabs">
          <button className={tab === "files" ? "active" : ""} onClick={() => setTab("files")}>Files</button>
          <button className={tab === "paste" ? "active" : ""} onClick={() => setTab("paste")}>Paste text</button>
        </div>
      </div>

      {tab === "files" ? (
        <div
          className={"dropzone " + (over ? "over" : "")}
          onClick={() => input.current?.click()}
          onDragOver={(e) => {
            e.preventDefault();
            setOver(true);
          }}
          onDragLeave={() => setOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setOver(false);
            submit(Array.from(e.dataTransfer.files));
          }}
        >
          <input ref={input} type="file" multiple accept={ACCEPT} style={{ display: "none" }} onChange={(e) => submit(Array.from(e.target.files || []))} />
          <div className="big">{busy ? "Uploading to your own machine…" : "Drop files here, or click to choose"}</div>
          <div className="types">PDF (text or scanned) · JPG / PNG / HEIC / WEBP · DOCX / XLSX / PPTX · TXT / MD / CSV / JSON</div>
          <div className="types">Tax forms (W-2, 1040, 1099, 1098, K-1) are detected automatically.</div>
        </div>
      ) : (
        <div className="card">
          <label className="block muted small">Text to scrub (email, log, contract, chat transcript…)</label>
          <textarea value={text} onChange={(e) => setText(e.target.value)} placeholder="Paste anything here…" />
          <div className="row" style={{ marginTop: 10 }}>
            <button className="btn primary" disabled={busy || !text.trim()} onClick={scrub}>Scrub text</button>
            {out && (
              <>
                <span className="pill ok">{plural(out.n, "item")} replaced</span>
                <button className="btn" onClick={() => navigator.clipboard.writeText(out.text)}>Copy scrubbed text</button>
                <span className="muted small">
                  restore map <code>{out.map_id}</code> saved locally — <a href={`#/restore?map=${out.map_id}`}>restore the AI's answer</a>
                </span>
              </>
            )}
          </div>
          {out && <textarea style={{ marginTop: 10 }} readOnly value={out.text} />}
          {out && <div className="verify-note">It can still miss things it didn't find. Read the scrubbed text before you share it.</div>}
        </div>
      )}

      {error && <div className="banner bad" style={{ marginTop: 12 }}>{error}</div>}

      <details className="opts card">
        <summary>Options (the defaults work for most people)</summary>
        <OptionsPanel value={options} onChange={setOptions} mlAvailable={!!health?.gliner_loaded} ollama={health ? health.ollama ?? NO_OLLAMA : null} />
      </details>

      <div className="features">
        <div className="card"><h4>True redaction, not a sticker</h4><p>PDF text is deleted from the file and scanned pixels are blanked. Metadata, comments, attachments, scripts and hidden layers are stripped like Acrobat's Sanitize.</p></div>
        <div className="card"><h4>Still useful to the model</h4><p>Pseudonyms stay consistent ([PERSON_1] everywhere), the text layer survives, and "Copy text for AI" gives you clean text to paste into the chat.</p></div>
        <div className="card"><h4>Built for tax paperwork</h4><p>Reads W-2 / 1040 boxes by their labels: SSNs with or without dashes, EINs, routing and account numbers — never the dollar amounts.</p></div>
        <div className="card"><h4>Verified before download</h4><p>Every output is re-opened, re-searched and re-OCR'd. If anything slipped through, you see it before the file leaves this page.</p></div>
      </div>
    </main>
  );
}
