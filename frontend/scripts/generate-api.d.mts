export const OPENAPI_PATH: string;
export const OUT_DIR: string;
export function readOpenapi(path?: string): unknown;
export function generate(openapi: unknown): Record<"types.ts" | "operations.ts", string>;
