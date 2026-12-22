"""Which tables an export contains. Every table must be classified (a test enforces it)."""
from __future__ import annotations

from contracts.tables import TABLE_OWNERS

# secrets: ciphertext of the user's API keys and tokens. ingest_tokens: hashes of credentials.
# llm_cache: derived provider responses (can embed posting and CV text) that are rebuilt on demand.
EXPORT_EXCLUDED: frozenset[str] = frozenset({"secrets", "ingest_tokens", "llm_cache"})
EXPORT_TABLES: tuple[str, ...] = tuple(name for name in TABLE_OWNERS if name not in EXPORT_EXCLUDED)
