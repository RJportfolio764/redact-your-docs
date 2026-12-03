import { useEffect, useState } from "react";
import { api } from "./api";
import { isLlmReady, isOllamaDisabled, type Health } from "./types";
import { Drop } from "./pages/Drop";
import { Results } from "./pages/Results";
import { Review } from "./pages/Review";
import { Restore } from "./pages/Restore";

function useHash(): string {
  const [h, setH] = useState(window.location.hash || "#/");
  useEffect(() => {
    const on = () => setH(window.location.hash || "#/");
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return h;
}

export function navigate(to: string) {
  window.location.hash = to;
}

function useTheme() {
  const [theme, setTheme] = useState<string>(() => {
    try {
      return localStorage.getItem("theme") || "auto";
    } catch {
      return "auto";
    }
  });
  useEffect(() => {
    if (theme === "auto") document.documentElement.removeAttribute("data-theme");
    else document.documentElement.setAttribute("data-theme", theme);
    try {
      localStorage.setItem("theme", theme);
    } catch {
      /* ignore */
    }
  }, [theme]);
  return [theme, setTheme] as const;
}

/** One calm "Running on this Mac" badge; the engine details (OCR, name finder, deep scan) sit behind "Details". */
function StatusBadge({ health }: { health: Health | null }) {
  if (!health) return <span className="pill statuspill">Connecting…</span>;
  const ocr = health.ocr_engine === "vision" ? "Apple Vision" : health.ocr_engine || "not available";
  const names = health.gliner_loaded ? "ready" : health.warming ? "loading…" : "not loaded (patterns still work)";
  const o = health.ollama;
  const deep = isOllamaDisabled(o)
    ? "turned off when the server was started (--no-llm)"
    : isLlmReady(o)
      ? `available (${o?.model} via Ollama)`
      : o?.reachable
        ? `optional: Ollama is running, model ${o.model} not downloaded`
        : "optional: needs the free Ollama app (not set up)";
  return (
    <span className="status">
      <span className="pill ok statuspill" title="Redact Your Docs only listens on 127.0.0.1. Nothing is uploaded anywhere.">
        <span className="statusdot" aria-hidden="true" /> Running on this Mac
      </span>
      <details className="statusdetails">
        <summary className="small muted">Details</summary>
        <div className="statuspanel card small" role="status">
          <div><strong>Everything runs on this Mac, offline.</strong> Names, companies and addresses are found by GLiNER2 PII, a local AI model that runs on this Mac. The page talks only to 127.0.0.1; nothing is uploaded.</div>
          <dl>
            <dt>Text in scans (Apple Vision, on this Mac)</dt><dd>{ocr}</dd>
            <dt>Name finder (local AI model: GLiNER2 PII)</dt><dd>{names}</dd>
            <dt>Deep scan</dt><dd>{deep}</dd>
            <dt>Version</dt><dd>{health.version}</dd>
          </dl>
        </div>
      </details>
    </span>
  );
}

export function App() {
  const hash = useHash();
  const [health, setHealth] = useState<Health | null>(null);
  const [theme, setTheme] = useTheme();
  const [stopped, setStopped] = useState(false);
  const [quitStep, setQuitStep] = useState<"idle" | "confirm" | "quitting">("idle");
  const [quitError, setQuitError] = useState<string | null>(null);

  const quit = async () => {
    setQuitStep("quitting");
    setQuitError(null);
    try {
      await api.quit();
      setStopped(true);
    } catch (e) {
      setQuitStep("idle");
      setQuitError("Could not stop Redact Your Docs: " + (e instanceof Error ? e.message : String(e)));
    }
  };

  useEffect(() => {
    if (stopped) return;
    let alive = true;
    const tick = async () => {
      try {
        const h = await api.health();
        if (alive) setHealth(h);
        if (h.warming && alive) setTimeout(tick, 1500);
      } catch {
        if (alive) setTimeout(tick, 3000);
      }
    };
    tick();
    return () => {
      alive = false;
    };
  }, [stopped]);

  if (stopped) {
    return (
      <div className="app">
        <div className="stopped card" role="status">
          <h1>Redact Your Docs has stopped.</h1>
          <p>You can close this tab. Open the Redact Your Docs app to use it again.</p>
        </div>
      </div>
    );
  }

  let page: JSX.Element;
  const m = /^#\/jobs\/([a-f0-9]+)(?:\/files\/([\w-]+))?/.exec(hash);
  if (m && m[2]) page = <Review jobId={m[1]} fileId={m[2]} />;
  else if (m) page = <Results jobId={m[1]} />;
  else if (hash.startsWith("#/restore")) page = <Restore />;
  else page = <Drop health={health} />;

  const is = (p: string) => (hash === p || (p !== "#/" && hash.startsWith(p)) ? "active" : "");

  return (
    <div className="app">
      <header className="topbar">
        <a className="brand" href="#/">
          <span className="dot" /> Redact Your Docs
        </a>
        <nav className="nav">
          <a className={is("#/")} href="#/">Redact</a>
          <a className={is("#/restore")} href="#/restore">Restore</a>
        </nav>
        <div className="spacer" />
        <StatusBadge health={health} />
        <button className="themebtn" title="theme" onClick={() => setTheme(theme === "dark" ? "light" : theme === "light" ? "auto" : "dark")}>
          {theme === "dark" ? "🌙" : theme === "light" ? "☀️" : "◐"}
        </button>
        {quitStep === "idle" ? (
          <button className="btn small quitbtn" onClick={() => setQuitStep("confirm")} title={quitError || "Quit Redact Your Docs"} aria-label="Quit Redact Your Docs">
            Quit
          </button>
        ) : (
          <span className="quitconfirm" role="group" aria-label="Quit Redact Your Docs">
            <span className="small muted">Stop Redact Your Docs? Open files on this page are discarded.</span>
            <button className="btn small danger" onClick={quit} disabled={quitStep === "quitting"}>
              {quitStep === "quitting" ? "Quitting…" : "Quit"}
            </button>
            <button className="btn small" onClick={() => setQuitStep("idle")} disabled={quitStep === "quitting"}>
              Cancel
            </button>
          </span>
        )}
        {quitError && <span className="pill bad" role="alert">{quitError}</span>}
      </header>
      {page}
    </div>
  );
}
