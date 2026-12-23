"""WP9 source integrations: T0 paste/import, T1 alerts and Gmail, ingest API for T2-T4, Apollo.

Rules every module here follows:
- postings leave this package only as contracts.models.NormalizedPosting rows in `inbox` (never straight into jobs);
- every byte from a feed, mail, page or request is untrusted data: bounded, parsed with hardened stdlib parsers,
  HTML reduced to text, never executed, never used as an instruction;
- the API process makes no outbound call: network work lives in the worker handlers (jhp.worker.handlers.integrations);
- secrets go through the SecretStore port and are never logged, returned or stored in clear text.
"""
