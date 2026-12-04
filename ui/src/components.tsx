import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { CATEGORIES, STYLE_OPTIONS, plural, type Box, type Category, type Finding, type JobOptions, type OllamaStatus, type PageInfo, type Preset, isLlmReady, isOllamaDisabled } from "./types";

export function CategoryChips({ value, onChange }: { value: Category[]; onChange: (v: Category[]) => void }) {
  const on = new Set(value);
  return (
    <div className="chips">
      {CATEGORIES.map((c) => (
        <span
          key={c.key}
          className={"chip " + (on.has(c.key) ? "on" : "")}
          title={c.hint}
          onClick={() => {
            const next = new Set(on);
            if (next.has(c.key)) next.delete(c.key);
            else next.add(c.key);
            onChange(CATEGORIES.map((x) => x.key).filter((k) => next.has(k)));
          }}
        >
          {c.label}
        </span>
      ))}
    </div>
  );
}

export function TermChips({ value, onChange, placeholder }: { value: string[]; onChange: (v: string[]) => void; placeholder: string }) {
  const [draft, setDraft] = useState("");
  const commit = () => {
    const t = draft.trim();
    if (t && !value.includes(t)) onChange([...value, t]);
    setDraft("");
  };
  return (
    <div className="chipinput">
      {value.map((t) => (
        <span key={t} className="chip" onClick={() => onChange(value.filter((x) => x !== t))}>
          {t} <span className="x">×</span>
        </span>
      ))}
      <input
        value={draft}
        placeholder={placeholder}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === ",") {
            e.preventDefault();
            commit();
          }
        }}
        onBlur={commit}
      />
    </div>
  );
}

/** Named option sets stored on this Mac (plus the built-in "Tax return for AI"). Choosing one replaces the options. */
export function PresetBar({ value, onChange }: { value: JobOptions; onChange: (o: JobOptions) => void }) {
  const [presets, setPresets] = useState<Preset[]>([]);
  const [selected, setSelected] = useState("");
  const [error, setError] = useState<string | null>(null);
  const load = () => api.presets().then(setPresets).catch((e) => setError(String(e)));
  useEffect(() => {
    load();
  }, []);
  const current = presets.find((p) => p.name === selected);
  const choose = (name: string) => {
    setSelected(name);
    const p = presets.find((x) => x.name === name);
    if (p) onChange({ ...value, ...p.options, use_llm: value.use_llm && p.options.use_llm });
  };
  const save = async () => {
    const name = window.prompt("Name for this preset (the current options will be saved on this Mac):", current && !current.builtin ? current.name : "");
    if (!name || !name.trim()) return;
    setError(null);
    try {
      const saved = await api.savePreset(name.trim(), value);
      await load();
      setSelected(saved.name);
    } catch (e) {
      setError(String(e));
    }
  };
  const remove = async () => {
    if (!current || current.builtin || !confirm(`Delete preset "${current.name}"?`)) return;
    setError(null);
    try {
      await api.deletePreset(current.name);
      setSelected("");
      await load();
    } catch (e) {
      setError(String(e));
    }
  };
  return (
    <div className="presetbar">
      <label className="block muted small">Saved settings <span className="muted">(presets)</span></label>
      <div className="row">
        <select value={selected} onChange={(e) => choose(e.target.value)} style={{ maxWidth: 360 }}>
          <option value="">— current options —</option>
          {presets.map((p) => (
            <option key={p.name} value={p.name}>{p.name}{p.builtin ? " (built-in)" : ""}</option>
          ))}
        </select>
        <button className="btn small" type="button" onClick={save}>Save current as preset…</button>
        {current && !current.builtin && <button className="btn small" type="button" onClick={remove}>Delete preset</button>}
      </div>
      {error && <div className="banner bad" style={{ marginTop: 8 }}>{error}</div>}
    </div>
  );
}

/** Editor for ~/Library/Application Support/Redact Your Docs/custom_patterns.yaml (user-defined regex entities). */
export function CustomPatternsEditor() {
  const [yaml, setYaml] = useState<string>("");
  const [loaded, setLoaded] = useState(false);
  const [path, setPath] = useState("");
  const [count, setCount] = useState(0);
  const [errors, setErrors] = useState<string[]>([]);
  const [saved, setSaved] = useState<string | null>(null);
  const [dirty, setDirty] = useState(false);
  useEffect(() => {
    api.customPatterns().then((s) => {
      setYaml(s.yaml);
      setPath(s.path);
      setCount(s.patterns.length);
      setErrors(s.errors);
      setLoaded(true);
    }).catch((e) => setErrors([String(e)]));
  }, []);
  const save = async () => {
    setSaved(null);
    setErrors([]);
    try {
      const s = await api.saveCustomPatterns(yaml);
      setCount(s.patterns.length);
      setErrors(s.errors);
      setDirty(false);
      setSaved(`Saved — ${plural(s.patterns.length, "pattern")} active for new jobs.`);
    } catch (e) {
      setErrors(String(e).split("\n").filter(Boolean));
    }
  };
  return (
    <div className="custompatterns">
      <p className="muted small" style={{ marginTop: 4 }}>
        Your own entity patterns (regular expressions). Each entry: <code>name</code>, <code>regex</code>, optional <code>context_words</code> (a word within 40 characters adds 0.2 to the score),
        <code>score</code> (0–1) and <code>category</code>. Hits are redacted as <code>[NAME_1]</code> and restorable like any pseudonym.
        {path && <> Stored in <code>{path}</code>.</>}
      </p>
      <textarea
        value={yaml}
        spellCheck={false}
        placeholder={loaded ? "" : "loading…"}
        onChange={(e) => {
          setYaml(e.target.value);
          setDirty(true);
          setSaved(null);
        }}
        style={{ minHeight: 220 }}
      />
      <div className="row" style={{ marginTop: 8 }}>
        <button className="btn small primary" type="button" disabled={!loaded || !dirty} onClick={save}>Save patterns</button>
        <span className="muted small">{plural(count, "pattern")} active</span>
        {saved && <span className="pill ok">{saved}</span>}
      </div>
      {errors.length > 0 && (
        <div className="banner bad" style={{ marginTop: 8 }}>
          <strong>Not saved — fix these first:</strong>
          <ul style={{ margin: "6px 0 0 18px" }}>
            {errors.map((e, i) => <li key={i}>{e}</li>)}
          </ul>
        </div>
      )}
    </div>
  );
}

export function OptionsPanel({ value, onChange, mlAvailable, ollama }: {
  value: JobOptions; onChange: (o: JobOptions) => void; mlAvailable: boolean; ollama?: OllamaStatus | null;
}) {
  const set = (patch: Partial<JobOptions>) => onChange({ ...value, ...patch });
  const llmReady = isLlmReady(ollama);
  const llmDisabled = isOllamaDisabled(ollama);
  const llmHint = !ollama
    ? "checking for Ollama…"
    : llmDisabled
      ? "Deep scan is disabled on the server (--no-llm)."
      : !ollama.reachable
      ? "Optional. Ollama is not running on this Mac. Install it from ollama.com, start it, then run: ollama pull " + (ollama.model || "gemma4:e4b")
      : !ollama.model_present
        ? `Ollama is running but the model is not downloaded. Run: ollama pull ${ollama.model}`
        : `Sends each page to ${ollama.model} running locally via Ollama. Slower than the default scan (depends on the model and machine); nothing leaves this Mac.`;
  return (
    <div>
      <PresetBar value={value} onChange={onChange} />
      <label className="block muted small" style={{ marginTop: 12 }}>What to hide</label>
      <CategoryChips value={value.categories} onChange={(categories) => set({ categories })} />
      <div className="optgrid">
        <div>
          <label className="block">What the AI sees instead <span className="muted small">(replacement style)</span></label>
          <select value={value.replacement_style} onChange={(e) => set({ replacement_style: e.target.value as JobOptions["replacement_style"] })}>
            {STYLE_OPTIONS.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
          </select>
          <div className="muted small" style={{ marginTop: 6 }}>{STYLE_OPTIONS.find((s) => s.value === value.replacement_style)?.hint}</div>
        </div>
        <div>
          <label className="block">Document type <span className="muted small">(profile)</span></label>
          <select value={value.profile} onChange={(e) => set({ profile: e.target.value as JobOptions["profile"] })}>
            <option value="auto">Detect automatically (recommended)</option>
            <option value="tax">Tax forms (W-2, 1040, 1099…)</option>
            <option value="general">Other documents (not tax forms)</option>
          </select>
          <div className="muted small" style={{ marginTop: 6 }}>Tax forms are read box by box: SSNs, EINs and bank numbers are hidden, dollar amounts are kept.</div>
        </div>
        <div>
          <label className="block">Always keep these words</label>
          <TermChips value={value.allow_terms} onChange={(allow_terms) => set({ allow_terms })} placeholder="e.g. your company name, Enter to add" />
        </div>
        <div>
          <label className="block">Always hide these words</label>
          <TermChips value={value.deny_terms} onChange={(deny_terms) => set({ deny_terms })} placeholder="e.g. a project codename" />
        </div>
        <div className="row">
          <label className="toggle"><input type="checkbox" checked={value.propagate} onChange={(e) => set({ propagate: e.target.checked })} /> Also hide every other place the same name or number appears</label>
        </div>
        <div className="row">
          <label className="toggle"><input type="checkbox" checked={value.faces} onChange={(e) => set({ faces: e.target.checked })} /> Black out faces in photos</label>
        </div>
        <div className="row">
          <label className="toggle" title={mlAvailable ? "Uses the GLiNER model, which runs on this Mac" : "The name finder is still loading or not installed"}>
            <input type="checkbox" checked={value.use_ml} onChange={(e) => set({ use_ml: e.target.checked })} /> Find names and addresses with the built-in AI model <span className="muted small">(runs on this Mac)</span>
          </label>
        </div>
        <div className="row">
          <label className={"toggle" + (llmReady ? "" : " disabled")} title={llmHint}>
            <input type="checkbox" disabled={!llmReady} checked={llmReady && value.use_llm} onChange={(e) => set({ use_llm: e.target.checked })} />{" "}
            Extra-careful deep scan <span className="muted small">(local LLM via Ollama)</span>
            {llmReady ? <span className="muted small"> — {ollama?.model}, slower</span> : <span className="muted small"> — {llmDisabled ? "turned off when the server was started" : ollama && !ollama.reachable ? "optional, needs the free Ollama app" : ollama && !ollama.model_present ? "optional, needs an Ollama model" : "checking…"}</span>}
          </label>
        </div>
        <div className="row">
          <label className="toggle"><input type="checkbox" checked={value.export_markdown} onChange={(e) => set({ export_markdown: e.target.checked })} /> Make a plain-text copy for AI chats <span className="muted small">(used by "Copy text for AI", also in the download)</span></label>
        </div>
        <details style={{ gridColumn: "1 / -1" }}>
          <summary className="muted small">Advanced</summary>
          <div className="optgrid">
            <div className="row">
              <label className="toggle"><input type="checkbox" checked={value.flatten_pdf} onChange={(e) => set({ flatten_pdf: e.target.checked })} /> Turn PDF pages into pictures <span className="muted small">(safest, but the text can no longer be selected)</span></label>
            </div>
            <div className="row">
              <label className="toggle"><input type="checkbox" checked={value.remove_hidden_text} onChange={(e) => set({ remove_hidden_text: e.target.checked })} /> Remove hidden text <span className="muted small">(like Acrobat's Sanitize)</span></label>
            </div>
            <div>
              <label className="block">Picture format of redacted images</label>
              <select value={value.image_format} onChange={(e) => set({ image_format: e.target.value as JobOptions["image_format"] })}>
                <option value="same">Same as input (HEIC/WEBP → PNG)</option>
                <option value="png">PNG</option>
                <option value="jpeg">JPEG</option>
              </select>
            </div>
          </div>
        </details>
        <details style={{ gridColumn: "1 / -1" }}>
          <summary className="muted small">Custom patterns (for advanced users: your own regular expressions)</summary>
          <CustomPatternsEditor />
        </details>
      </div>
    </div>
  );
}

export function usePreview(url: string | null): string | null {
  const [src, setSrc] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    let obj: string | null = null;
    if (url) {
      api.fetchPreview(url).then((u) => {
        obj = u;
        if (alive) setSrc(u);
        else URL.revokeObjectURL(u);
      }).catch(() => undefined);
    }
    return () => {
      alive = false;
      if (obj) URL.revokeObjectURL(obj);
    };
  }, [url]);
  return src;
}

export function drawBoxes(canvas: HTMLCanvasElement, img: HTMLImageElement, page: PageInfo, findings: Finding[], highlight?: string | null) {
  const w = img.clientWidth;
  const h = img.clientHeight;
  if (!w || !h) return;
  canvas.width = w * devicePixelRatio;
  canvas.height = h * devicePixelRatio;
  canvas.style.width = w + "px";
  canvas.style.height = h + "px";
  const ctx = canvas.getContext("2d")!;
  ctx.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
  ctx.clearRect(0, 0, w, h);
  const sx = w / page.width_pt;
  const sy = h / page.height_pt;
  for (const f of findings) {
    for (const b of f.boxes) {
      if (b.page !== page.index) continue;
      const x = b.x0 * sx, y = b.y0 * sy, bw = (b.x1 - b.x0) * sx, bh = (b.y1 - b.y0) * sy;
      ctx.fillStyle = f.enabled ? "rgba(207,34,46,0.35)" : "rgba(107,107,115,0.22)";
      ctx.fillRect(x, y, bw, bh);
      ctx.lineWidth = f.id === highlight ? 2.5 : 1;
      ctx.strokeStyle = f.id === highlight ? "#1f6feb" : f.enabled ? "rgba(207,34,46,0.9)" : "rgba(107,107,115,0.7)";
      ctx.strokeRect(x, y, bw, bh);
    }
  }
}

export function PageCanvas({ page, findings, highlight, onClickBox, onDraw, drawMode }: {
  page: PageInfo; findings: Finding[]; highlight?: string | null; onClickBox?: (f: Finding) => void;
  onDraw?: (box: Box) => void; drawMode?: boolean;
}) {
  const src = usePreview(page.preview_url);
  const imgRef = useRef<HTMLImageElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const drag = useRef<{ x: number; y: number } | null>(null);
  const redraw = () => {
    if (imgRef.current && canvasRef.current) drawBoxes(canvasRef.current, imgRef.current, page, findings, highlight);
  };
  useEffect(() => {
    redraw();
    const ro = new ResizeObserver(redraw);
    if (imgRef.current) ro.observe(imgRef.current);
    return () => ro.disconnect();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [src, findings, highlight]);

  const toPt = (e: React.MouseEvent) => {
    const r = canvasRef.current!.getBoundingClientRect();
    return { x: ((e.clientX - r.left) / r.width) * page.width_pt, y: ((e.clientY - r.top) / r.height) * page.height_pt };
  };
  return (
    <div className="page">
      {src ? <img ref={imgRef} src={src} onLoad={redraw} alt={`page ${page.index + 1}`} /> : <div style={{ height: 300 }} />}
      <canvas
        ref={canvasRef}
        style={{ cursor: drawMode ? "crosshair" : "pointer" }}
        onMouseDown={(e) => {
          if (drawMode) drag.current = toPt(e);
        }}
        onMouseUp={(e) => {
          const p = toPt(e);
          if (drawMode && drag.current && onDraw) {
            const a = drag.current;
            drag.current = null;
            const box = { page: page.index, x0: Math.min(a.x, p.x), y0: Math.min(a.y, p.y), x1: Math.max(a.x, p.x), y1: Math.max(a.y, p.y) };
            if (box.x1 - box.x0 > 3 && box.y1 - box.y0 > 3) onDraw(box);
            return;
          }
          if (onClickBox) {
            const hit = findings.find((f) => f.boxes.some((b) => b.page === page.index && p.x >= b.x0 && p.x <= b.x1 && p.y >= b.y0 && p.y <= b.y1));
            if (hit) onClickBox(hit);
          }
        }}
      />
      <span className="num">{page.index + 1}{page.is_scanned ? " · OCR" : ""}</span>
    </div>
  );
}

export function countsByCategory(findings: Finding[]) {
  const m = new Map<string, number>();
  for (const f of findings) if (f.enabled) m.set(f.category, (m.get(f.category) || 0) + 1);
  return CATEGORIES.filter((c) => m.has(c.key)).map((c) => ({ ...c, n: m.get(c.key)! }));
}

export function VerifyBadge({ status, verify }: { status: string; verify: { errors: string[]; leftovers: Finding[] } | null }) {
  if (status === "verified")
    return (
      <>
        <div className="verify ok">✓ verified — none of the removed data remains in the output</div>
        <div className="verify-note">It can still miss things it didn't find. Look over the file or text before you share it.</div>
      </>
    );
  if (status === "needs_review")
    return <div className="verify warn">⚠ Check before sharing: {plural(verify?.leftovers.length || 0, "possible leftover")}: {verify?.leftovers.slice(0, 3).map((l) => l.text).join(", ")}</div>;
  if (status === "failed") return <div className="verify bad">✗ verification failed — output withheld{verify?.errors?.length ? ": " + verify.errors[0] : ""}</div>;
  return null;
}
