import type { FactCard } from "@/api/generated/types";

/** A fact value as editable text. Lists become comma-separated; missing values stay empty. */
export function valueToText(value: unknown): string {
  if (value === null || value === undefined) return "";
  return Array.isArray(value) ? value.map(String).join(", ") : String(value);
}

/** Typed text back to the type the fact had, so editing one field never changes the others. */
export function textToValue(text: string, original: unknown): unknown {
  if (text === valueToText(original)) return original;
  const trimmed = text.trim();
  if (Array.isArray(original)) return trimmed.split(",").map((part) => part.trim()).filter(Boolean);
  if (typeof original === "number" && trimmed !== "" && Number.isFinite(Number(trimmed))) return Number(trimmed);
  if (original === null && trimmed === "") return null;
  return trimmed;
}

const KIND_LABEL: Record<FactCard["kind"], string> = {
  contact: "Contact detail", experience: "Work experience", education: "Education", project: "Project", skill: "Skill", certification: "Certification",
  award: "Award", metric: "Number or result", bullet: "CV bullet point", link: "Link", language: "Language",
};
export const kindLabel = (kind: FactCard["kind"]): string => KIND_LABEL[kind];
export const fieldLabel = (key: string): string => key.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());

/** Longest text of one fact value and longest single list item (FactValue and Keyword in backend/contracts/llm_outputs.py). */
export const MAX_FACT_CHARS = 1000;
export const MAX_LIST_ITEM_CHARS = 60;

/** Unicode direction overrides, embeddings and isolates: they make text read differently from how it is stored. */
const DIRECTION_CONTROLS = /[\u202A-\u202E\u2066-\u2069]/g;
export const hasDirectionControls = (text: string): boolean => new RegExp(DIRECTION_CONTROLS.source).test(text);
export const stripDirectionControls = (text: string): string => text.replace(DIRECTION_CONTROLS, "");

/** Characters the way the API counts them: code points, so one emoji is one. */
export const charCount = (text: string): number => [...text].length;

const plural = (n: number, word: string): string => `${n.toLocaleString("en-US")} ${word}${n === 1 ? "" : "s"}`;

/** Why a typed value would be refused by the API, in words, or null when it is fine. `original` tells whether it is a list. */
export function factTextProblem(text: string, original: unknown): string | null {
  if (Array.isArray(original)) {
    const long = text.split(",").map((part) => part.trim()).filter((part) => charCount(part) > MAX_LIST_ITEM_CHARS).length;
    return long ? `Each item in this list can have at most ${MAX_LIST_ITEM_CHARS} characters. ${plural(long, "item")} too long.` : null;
  }
  const over = charCount(text) - MAX_FACT_CHARS;
  return over > 0 ? `${plural(over, "character")} over the ${MAX_FACT_CHARS.toLocaleString("en-US")}-character limit. Shorten it.` : null;
}
