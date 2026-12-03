export type Category =
  | "names" | "emails" | "phones" | "ids" | "addresses" | "dates" | "financial" | "credentials" | "network" | "faces" | "custom";

export const CATEGORIES: { key: Category; label: string; hint: string }[] = [
  { key: "names", label: "Names & orgs", hint: "people and company names" },
  { key: "ids", label: "SSN / IDs", hint: "SSN, EIN, ITIN, passport, licence, control numbers" },
  { key: "financial", label: "Bank & cards", hint: "routing, account, card, IBAN" },
  { key: "addresses", label: "Addresses", hint: "street, city, ZIP" },
  { key: "emails", label: "Emails", hint: "" },
  { key: "phones", label: "Phones", hint: "" },
  { key: "dates", label: "Dates", hint: "full dates and dates of birth (never bare years)" },
  { key: "credentials", label: "Secrets", hint: "API keys, passwords, tokens" },
  { key: "network", label: "IP / URL", hint: "IP, MAC, URLs" },
  { key: "faces", label: "Faces", hint: "faces in photos and scans" },
  { key: "custom", label: "Custom terms", hint: "your always-redact list" },
];

export interface Box { page: number; x0: number; y0: number; x1: number; y1: number }

export interface Finding {
  id: string;
  type: string;
  category: Category;
  text: string;
  score: number;
  sources: string[];
  page: number | null;
  boxes: Box[];
  span: [number, number] | null;
  location: string | null;
  enabled: boolean;
  reasons: string[];
}

export interface PageInfo {
  index: number; width_pt: number; height_pt: number; is_scanned: boolean; ocr_engine: string | null; preview_url: string | null;
}

export interface VerifyResult { ok: boolean; status: string; checks: string[]; errors: string[]; leftovers: Finding[] }

export interface FilePlan {
  file_id: string; name: string; kind: string; pages: PageInfo[]; findings: Finding[]; is_tax_form: boolean;
  tax_form_kinds: string[]; warnings: string[]; status: string; output_name: string | null; verify: VerifyResult | null;
  text_preview: string | null;
  /** Set when the text for "Copy text for AI" failed the leak check and is not offered. */
  text_withheld?: string | null;
}

export type ReplacementStyle = "pseudonym" | "label" | "black" | "fake" | "mask";

/** label: plain words for the Options list; short: the compact select on the results page; hint: technical detail. */
export const STYLE_OPTIONS: { value: ReplacementStyle; label: string; short: string; hint: string }[] = [
  { value: "pseudonym", label: "Placeholders like [PERSON_1] (recommended)", short: "Placeholders [PERSON_1]",
    hint: "Technical name: pseudonyms. The same value gets the same placeholder everywhere, so the AI can follow the document; Restore puts the real values back." },
  { value: "fake", label: "Realistic fake values", short: "Fake values",
    hint: "Invented values that look real: SSNs in the never-issued 9xx range, 555-01xx phones, example.com emails, card numbers no bank issues. Same real value → same fake everywhere; Restore swaps them back." },
  { value: "mask", label: "Partial mask (keeps last 4 digits)", short: "Partial mask",
    hint: "Keeps the last 4 characters of SSNs, cards, accounts and phones (***-**-6789); names, addresses and emails become type labels. Restore cannot put these back." },
  { value: "label", label: "Type label only", short: "Type label",
    hint: "Every value becomes its type, like [PERSON] or [SSN], without a number. Restore cannot put these back." },
  { value: "black", label: "Black box", short: "Black box",
    hint: "Values are covered by a solid black box (████ in text). Restore cannot put these back." },
];

export interface Preset { name: string; options: JobOptions; builtin: boolean }

export interface CustomPattern { name: string; regex: string; context_words: string[]; score: number; category: string }

export interface CustomPatternsState { yaml: string; patterns: CustomPattern[]; errors: string[]; path: string }

export interface JobOptions {
  categories: Category[];
  profile: "auto" | "tax" | "general";
  replacement_style: ReplacementStyle;
  allow_terms: string[];
  deny_terms: string[];
  propagate: boolean;
  faces: boolean;
  use_ml: boolean;
  use_llm: boolean;
  image_format: "same" | "png" | "jpeg";
  flatten_pdf: boolean;
  remove_hidden_text: boolean;
  export_markdown: boolean;
}

export interface Plan {
  job_id: string; status: string; files: FilePlan[]; options: JobOptions; pseudonyms: Record<string, string>;
  progress: { stage?: string; file?: string; file_idx?: number; files?: number; page?: number; pages?: number };
  error: string | null;
}

export interface Health {
  version: string; ocr_engine: string | null; ocr_status?: { engine: string | null; error: string | null };
  gliner_loaded: boolean; gliner_error: string | null; faces: boolean; warming: boolean; model: string;
  ollama?: OllamaStatus;
}

export interface OllamaStatus {
  url: string | null; model: string | null; reachable: boolean; model_present: boolean; models: string[]; error: string | null;
}

/** The server was started with --no-llm. */
export const isOllamaDisabled = (o?: OllamaStatus | null): boolean => !!o && o.error === "disabled";

/** Deep scan can be used only when Ollama is reachable and the model is pulled; missing status counts as unavailable. */
export const isLlmReady = (o?: OllamaStatus | null): boolean => !!(o && o.reachable && o.model_present);

export const DEFAULT_OPTIONS: JobOptions = {
  categories: CATEGORIES.map((c) => c.key),
  profile: "auto",
  replacement_style: "pseudonym",
  allow_terms: [],
  deny_terms: [],
  propagate: true,
  faces: true,
  use_ml: true,
  use_llm: false,
  image_format: "same",
  flatten_pdf: false,
  remove_hidden_text: true,
  export_markdown: true,
};

/** "1 item", "3 items" */
export function plural(n: number, word: string): string {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}
