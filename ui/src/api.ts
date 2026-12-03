import type { CustomPatternsState, Health, JobOptions, Plan, Preset } from "./types";

function token(): string {
  const meta = document.querySelector('meta[name="redactyourdocs-token"]') as HTMLMetaElement | null;
  return meta?.content || (import.meta as any).env?.VITE_REDACTYOURDOCS_TOKEN || "dev";
}

async function req<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers || {});
  headers.set("X-RedactYourDocs-Token", token());
  const res = await fetch(path, { ...init, headers });
  if (!res.ok) {
    let msg = `${res.status}`;
    try {
      const j = await res.json();
      const d = j.detail;
      msg = Array.isArray(d) ? d.map((x) => (typeof x === "string" ? x : x.msg || JSON.stringify(x))).join("\n") : d || JSON.stringify(j);
    } catch {
      /* ignore */
    }
    throw new Error(msg);
  }
  const ct = res.headers.get("content-type") || "";
  return (ct.includes("application/json") ? res.json() : res.text()) as Promise<T>;
}

export const api = {
  health: () => req<Health>("/api/health"),
  quit: () => req<{ stopping: boolean }>("/api/quit", { method: "POST" }),
  createJob: (files: File[], options: JobOptions) => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f, f.name));
    fd.append("options", JSON.stringify(options));
    return req<{ job_id: string }>("/api/jobs", { method: "POST", body: fd });
  },
  getJob: (id: string) => req<Plan>(`/api/jobs/${id}`),
  patch: (id: string, body: Record<string, unknown>) =>
    req<Plan>(`/api/jobs/${id}/findings`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  apply: (id: string) => req<{ status: string }>(`/api/jobs/${id}/apply`, { method: "POST" }),
  markdown: (id: string, fid: string) => req<string>(`/api/jobs/${id}/files/${fid}/markdown`),
  /** The text for "Copy text for AI": with withNote the server puts the note for the AI (PASTE-INTO-YOUR-AI.md) first. */
  textForAi: async (id: string, fid: string, withNote: boolean): Promise<{ text: string; noteMissing: boolean }> => {
    const res = await fetch(`/api/jobs/${id}/files/${fid}/markdown${withNote ? "?with_ai_note=1" : ""}`, {
      headers: { "X-RedactYourDocs-Token": token() },
    });
    if (!res.ok) throw new Error(`copy failed (${res.status})`);
    return { text: await res.text(), noteMissing: withNote && res.headers.get("X-RedactYourDocs-AI-Note") !== "included" };
  },
  aiNote: () => req<string>("/api/ai-note"),
  deleteJob: (id: string) => req<{ deleted: boolean }>(`/api/jobs/${id}`, { method: "DELETE" }),
  download: async (id: string, fid?: string) => {
    const url = fid ? `/api/jobs/${id}/download?file_id=${encodeURIComponent(fid)}` : `/api/jobs/${id}/download`;
    const res = await fetch(url, { headers: { "X-RedactYourDocs-Token": token() } });
    if (!res.ok) throw new Error(`download failed (${res.status})`);
    const blob = await res.blob();
    const cd = res.headers.get("content-disposition") || "";
    const m = /filename\*?=(?:UTF-8'')?"?([^";]+)/i.exec(cd);
    const name = m ? decodeURIComponent(m[1]) : fid ? "redacted" : "redacted.zip";
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  },
  previewUrl: (url: string) => url,
  fetchPreview: async (url: string): Promise<string> => {
    const res = await fetch(url, { headers: { "X-RedactYourDocs-Token": token() } });
    if (!res.ok) throw new Error("preview failed");
    return URL.createObjectURL(await res.blob());
  },
  scrub: (text: string, options: JobOptions, map_id?: string) =>
    req<{ text: string; findings: unknown[]; map_id: string; pseudonyms: Record<string, string> }>("/api/scrub", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, options, map_id }),
    }),
  restore: (text: string, map_id: string) =>
    req<{ text: string }>("/api/restore", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, map_id }) }),
  maps: () => req<{ map_id: string; name: string; created: number; count: number; fakes?: number }[]>("/api/maps"),
  deleteMap: (id: string) => req<{ deleted: boolean }>(`/api/maps/${id}`, { method: "DELETE" }),
  presets: () => req<Preset[]>("/api/presets"),
  savePreset: (name: string, options: JobOptions) =>
    req<Preset>("/api/presets", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, options }) }),
  deletePreset: (name: string) => req<{ deleted: boolean }>(`/api/presets/${encodeURIComponent(name)}`, { method: "DELETE" }),
  customPatterns: () => req<CustomPatternsState>("/api/custom-patterns"),
  saveCustomPatterns: (yaml: string) =>
    req<CustomPatternsState>("/api/custom-patterns", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ yaml }) }),
};
