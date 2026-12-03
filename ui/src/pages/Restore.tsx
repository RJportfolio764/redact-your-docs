import { useEffect, useState } from "react";
import { api } from "../api";
import { plural } from "../types";

export function Restore() {
  const [maps, setMaps] = useState<{ map_id: string; name: string; created: number; count: number }[]>([]);
  const [mapId, setMapId] = useState<string>(() => new URLSearchParams(window.location.hash.split("?")[1] || "").get("map") || "");
  const [text, setText] = useState("");
  const [out, setOut] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [forgetStep, setForgetStep] = useState<"idle" | "confirm" | "busy">("idle");
  const forget = async () => {
    setForgetStep("busy");
    setError(null);
    try {
      await api.deleteMap(mapId);
      setMapId("");
      setOut("");
      await load();
    } catch (e) {
      setError(String(e));
    }
    setForgetStep("idle");
  };
  const load = () => api.maps().then((m) => {
    setMaps(m);
    setMapId((cur) => (cur && m.some((x) => x.map_id === cur) ? cur : m[0]?.map_id || ""));
  }).catch((e) => setError(String(e)));
  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <main className="container">
      <div className="hero">
        <h1>Put the real names back</h1>
        <p>Paste the AI's answer. Every [PERSON_1], [SSN_1]… and every invented "fake" name or number is swapped back, using the real values saved only on this Mac.</p>
      </div>
      <div className="card">
        <label className="block muted small">Which document / paste was this answer about?</label>
        <div className="row">
          <select value={mapId} onChange={(e) => { setMapId(e.target.value); setForgetStep("idle"); }}>
            {maps.map((m) => (
              <option key={m.map_id} value={m.map_id}>
                {m.name || m.map_id} — {plural(m.count, "replaced value")} — {new Date((m.created || 0) * 1000).toLocaleString()}
              </option>
            ))}
            {maps.length === 0 && <option value="">Nothing saved yet: redact a document first</option>}
          </select>
          {mapId && forgetStep === "idle" && (
            <button className="btn small" onClick={() => setForgetStep("confirm")}>
              Forget real values for this document
            </button>
          )}
        </div>
        {mapId && forgetStep !== "idle" && (
          <div className="forgetconfirm banner" role="group" aria-label="Forget real values for this document">
            <span className="small">After this, Restore can't put the real values back for this document.</span>
            <button className="btn small danger" onClick={forget} disabled={forgetStep === "busy"}>
              {forgetStep === "busy" ? "Forgetting…" : "Forget real values"}
            </button>
            <button className="btn small" onClick={() => setForgetStep("idle")} disabled={forgetStep === "busy"}>
              Cancel
            </button>
          </div>
        )}
        <label className="block muted small" style={{ marginTop: 12 }}>The AI's answer</label>
        <textarea value={text} onChange={(e) => setText(e.target.value)} placeholder="Paste the answer containing [PERSON_1] etc." />
        <div className="row" style={{ marginTop: 10 }}>
          <button
            className="btn primary"
            disabled={!mapId || !text.trim()}
            onClick={async () => {
              setError(null);
              try {
                setOut((await api.restore(text, mapId)).text);
              } catch (e) {
                setError(String(e));
              }
            }}
          >
            Restore
          </button>
          {out && <button className="btn" onClick={() => navigator.clipboard.writeText(out)}>Copy restored text</button>}
        </div>
        {error && <div className="banner bad" style={{ marginTop: 10 }}>{error}</div>}
        {out && <textarea style={{ marginTop: 10 }} readOnly value={out} />}
      </div>
    </main>
  );
}
