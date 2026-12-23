// Minimal JSON Schema (2020-12 subset) validator for the contract file backend/contracts/scanner.schema.json.
// It throws on any keyword it does not implement, so a schema change cannot silently weaken the tests.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const SCHEMA_PATH = fileURLToPath(new URL("../../../backend/contracts/scanner.schema.json", import.meta.url));
export const schema = JSON.parse(readFileSync(SCHEMA_PATH, "utf8"));

const KNOWN = new Set(["$ref", "$defs", "$id", "$schema", "title", "description", "type", "properties", "required", "additionalProperties",
  "enum", "const", "pattern", "minLength", "maxLength", "minimum", "maximum", "items", "minItems", "maxItems", "anyOf", "oneOf",
  "format", "default", "discriminator", "x-contract-version", "x-max-ndjson-line-bytes"]);

const typeOk = (t, v) => ({
  string: typeof v === "string", integer: Number.isInteger(v), number: typeof v === "number" && Number.isFinite(v),
  boolean: typeof v === "boolean", object: v !== null && typeof v === "object" && !Array.isArray(v), array: Array.isArray(v), null: v === null,
}[t]);

const codePoints = (s) => [...s].length;

export function validate(value, node, path = "$", root = schema) {
  const errors = [];
  for (const k of Object.keys(node)) if (!KNOWN.has(k)) throw new Error(`unsupported schema keyword ${k} at ${path}`);
  if (node.$ref) {
    const target = root.$defs[node.$ref.replace("#/$defs/", "")];
    if (!target) throw new Error(`unresolved ref ${node.$ref}`);
    return validate(value, target, path, root);
  }
  if (node.anyOf || node.oneOf) {
    const alts = node.anyOf ?? node.oneOf;
    let candidates = alts;
    if (node.discriminator && value && typeof value === "object") {
      const tag = value[node.discriminator.propertyName];
      candidates = alts.filter((a) => root.$defs[a.$ref.replace("#/$defs/", "")]?.properties?.[node.discriminator.propertyName]?.const === tag);
      if (!candidates.length) return [`${path}: unknown discriminator ${JSON.stringify(tag)}`];
    }
    const results = candidates.map((a) => validate(value, a, path, root));
    const passing = results.filter((r) => r.length === 0).length;
    if (node.oneOf && passing === 1) return [];
    if (node.anyOf && passing >= 1) return [];
    return [`${path}: no alternative matched (${results.map((r) => r[0]).join(" | ")})`];
  }
  if (node.type !== undefined && !typeOk(node.type, value)) return [`${path}: expected ${node.type}`];
  if (node.const !== undefined && value !== node.const) errors.push(`${path}: expected const ${JSON.stringify(node.const)}`);
  if (node.enum && !node.enum.includes(value)) errors.push(`${path}: ${JSON.stringify(value)} not in enum`);
  if (typeof value === "string") {
    if (node.pattern && !new RegExp(node.pattern, "u").test(value)) errors.push(`${path}: does not match ${node.pattern}`);
    if (node.minLength !== undefined && codePoints(value) < node.minLength) errors.push(`${path}: shorter than ${node.minLength}`);
    if (node.maxLength !== undefined && codePoints(value) > node.maxLength) errors.push(`${path}: longer than ${node.maxLength}`);
    if (node.format === "date-time" && !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(value)) errors.push(`${path}: not a date-time`);
    if (node.format === "uuid" && !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value)) errors.push(`${path}: not a uuid`);
  }
  if (typeof value === "number") {
    if (node.minimum !== undefined && value < node.minimum) errors.push(`${path}: below minimum`);
    if (node.maximum !== undefined && value > node.maximum) errors.push(`${path}: above maximum`);
  }
  if (Array.isArray(value)) {
    if (node.minItems !== undefined && value.length < node.minItems) errors.push(`${path}: too few items`);
    if (node.maxItems !== undefined && value.length > node.maxItems) errors.push(`${path}: too many items`);
    if (node.items) value.forEach((v, i) => errors.push(...validate(v, node.items, `${path}[${i}]`, root)));
  }
  if (value && typeof value === "object" && !Array.isArray(value)) {
    for (const r of node.required ?? []) if (!(r in value)) errors.push(`${path}: missing ${r}`);
    for (const [k, v] of Object.entries(value)) {
      if (node.properties?.[k]) errors.push(...validate(v, node.properties[k], `${path}.${k}`, root));
      else if (node.additionalProperties === false) errors.push(`${path}: unexpected property ${k}`);
    }
  }
  return errors;
}

export const validateDef = (name, value) => validate(value, { $ref: `#/$defs/${name}` });
/** One NDJSON line (parsed) against the ScannerLine union. */
export const validateLine = (line) => validate(line, schema.$defs.ScannerLine, "$line");
