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
