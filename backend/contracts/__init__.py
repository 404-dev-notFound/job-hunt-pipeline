"""Shared contracts of the local-first build (plan section A). Frozen for Wave 1.

Modules:
    models       pydantic models (A3) and wire formats (A5 scanner, A6 ingest, A7 render spool)
    ports        Protocols between packages (A4 AI provider layer, A9 service ports)
    tables       SQLAlchemy Core tables reflected from schema.sql (A2), with TABLE_OWNERS
    env          env var and secret-name registry, crypto parameters (A1)
    endpoints    HTTP endpoint list (A8); api_stub turns it into openapi.json
    jsonschemas  generates scanner/ingest/render-spool JSON Schemas from the models
    fixtures     sample JSON for every contract, for fakes and tests

Change rule: a Wave 1 package that needs a contract change opens a small
`contracts:` pull request; contracts are never edited inside a package PR.
"""

CONTRACT_VERSION = "1.0.0"
