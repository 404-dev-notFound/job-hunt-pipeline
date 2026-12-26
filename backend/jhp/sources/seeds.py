"""The shipped seed of sources (seeds/<region>/<version>/sources.json): find it, show it to the wizard, import it.

Import-pure (stdlib, SQLAlchemy and contracts): the api imports the seed at start and the worker again before a scan; both
are idempotent and take the write lock for the whole import, so they cannot interleave. The image carries the seed at
/app/seeds; a development checkout finds it at <repo>/seeds. No seed found means no seed sources (the product still works
with custom sources, pasted postings and alerts).
"""
from __future__ import annotations

import logging
from pathlib import Path

from sqlalchemy import Engine, update

from contracts import tables
from contracts.ports import SettingsRepo
from jhp.onboarding.ports import SeedEntry
from jhp.sources.recover import recover
from jhp.sources.seed_import import ImportResult, import_seed, load_seed_file

log = logging.getLogger("jhp.sources")
REGION = "uae"
PACKAGE_ROOT = Path(__file__).resolve().parent.parent  # backend/jhp (the image: /app/jhp)
SEED_ROOTS = (PACKAGE_ROOT.parent / "seeds", PACKAGE_ROOT.parent.parent / "seeds")


def find_seed_file(region: str = REGION, roots: tuple[Path, ...] = SEED_ROOTS) -> Path | None:
    """The newest `<root>/<region>/<YYYY-MM-DD>/sources.json`."""
    for root in roots:
        versions = sorted((root / region).glob("????-??-??/sources.json")) if (root / region).is_dir() else []
        if versions:
            return versions[-1]
    return None


class JsonSeedLoader:
    """The wizard's SeedLoader over the seed file; an empty list when there is none."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path if path is not None else find_seed_file()

    def load(self) -> list[SeedEntry]:
        if self._path is None:
            return []
        rows = load_seed_file(self._path).get("sources", [])
        return [SeedEntry(seed_id=r["seed_id"], name=r["name"], sector=r.get("sector"), region=r.get("region"),
                          ats=r.get("provider"), is_agency=bool(r.get("is_agency"))) for r in rows]


def shipped_enabled(path: Path | None = None) -> dict[str, bool]:
    """{seed id: switched on in the shipped seed?}; empty without a readable seed."""
    seed = path if path is not None else find_seed_file()
    if seed is None:
        return {}
    try:
        return {row["seed_id"]: bool(row["enabled"]) for row in load_seed_file(seed)["sources"]}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def import_default_seed(engine: Engine, path: Path | None = None) -> ImportResult | None:
    """Import the shipped seed (idempotent; the user's choices win). None when there is no seed or it is unreadable."""
    seed = path if path is not None else find_seed_file()
    if seed is None:
        log.info("no seed file found; no seed sources imported")
        return None
    recovered = recover(engine, shipped_enabled(seed))
    if recovered.enabled:
        log.info("%d source(s) an older version had switched off for a passing problem are on again", len(recovered.enabled))
    raw = engine.raw_connection()
    db = raw.driver_connection
    try:
        document = load_seed_file(seed)
        db.execute("BEGIN IMMEDIATE")  # one transaction for the whole import; import_seed commits or rolls back
        result = import_seed(db, document)
        log.info("seed imported: %s", result)
        return result
    except (OSError, ValueError) as error:
        log.error("seed import failed: %s", type(error).__name__)
        return None
    finally:
        raw.close()


def apply_wizard_choices(engine: Engine, settings: SettingsRepo) -> int:
    """Seed employers the user switched off in the wizard's sources step. Only rows the user has not touched since
    (user_modified = 0) are changed, so a later enable through PATCH /api/sources is never undone. Returns rows changed."""
    sources = settings.get().wizard.data.get("sources")
    ids = sources.get("disabled_seed_ids", []) if isinstance(sources, dict) else []
    wanted = [i for i in ids if isinstance(i, str)][:1000]
    if not wanted:
        return 0
    stmt = (update(tables.sources).where(tables.sources.c.seed_id.in_(wanted), tables.sources.c.user_modified == 0)
            .values(enabled=0, user_modified=1))
    with engine.begin() as conn:
        return conn.execute(stmt).rowcount
