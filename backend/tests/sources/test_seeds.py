"""The shipped seed: it is found, valid, imported once and idempotently, and the user's choices survive (WP11)."""
import json
import shutil

from sqlalchemy import func, select

from contracts import tables
from contracts.models import Settings, WizardState
from jhp.sources.seeds import JsonSeedLoader, apply_wizard_choices, find_seed_file, import_default_seed
from jhp.sources.store import SourcesStore


def count(engine, *where):
    with engine.connect() as conn:
        return conn.execute(select(func.count()).select_from(tables.sources).where(*where)).scalar()


def test_the_shipped_seed_is_found_and_has_the_documented_shape():
    path = find_seed_file()
    assert path is not None and path.parts[-3:-1] == ("uae", "2026-12-08")
    rows = json.loads(path.read_text(encoding="utf-8"))["sources"]
    assert len(rows) == 241 and sum(1 for r in rows if r["enabled"]) == 147
    assert len({r["seed_id"] for r in rows}) == 241 and all(r["config"]["entry"] is not None for r in rows)


def test_the_loader_lists_every_employer_for_the_wizard():
    entries = JsonSeedLoader().load()
    assert len(entries) == 241 and all(e.seed_id and e.name for e in entries)


def test_no_seed_means_an_empty_list_and_no_import(engine, tmp_path):
    assert JsonSeedLoader(path=tmp_path / "nope.json")._path is not None  # an explicit path is used as given
    loader = JsonSeedLoader.__new__(JsonSeedLoader)
    loader._path = None
    assert loader.load() == []
    assert import_default_seed(engine, tmp_path / "missing.json") is None and count(engine) == 0


def test_import_on_first_run_is_complete_and_idempotent(engine):
    first = import_default_seed(engine)
    assert (first.inserted, first.unchanged) == (241, 0)
    assert count(engine) == 241 and count(engine, tables.sources.c.enabled == 1) == 147
    second = import_default_seed(engine)
    assert (second.inserted, second.updated, second.unchanged) == (0, 0, 241)


def test_a_users_choice_survives_a_reimport(engine):
    import_default_seed(engine)
    ids = [s.id for s in SourcesStore(engine).list() if s.enabled][:3]
    SourcesStore(engine).set_enabled(ids, False)
    import_default_seed(engine)
    assert count(engine, tables.sources.c.enabled == 1) == 144


def test_a_broken_seed_file_is_refused_without_touching_the_table(engine, tmp_path):
    broken = tmp_path / "sources.json"
    shutil.copy(find_seed_file(), broken)
    doc = json.loads(broken.read_text(encoding="utf-8"))
    doc["sources"][5]["kind"] = "carrier_pigeon"
    broken.write_text(json.dumps(doc), encoding="utf-8")
    assert import_default_seed(engine, broken) is None and count(engine) == 0


class FakeSettings:
    def __init__(self, disabled):
        self.disabled = disabled

    def get(self):
        return Settings(wizard=WizardState(step=6, completed_steps=[0, 1, 4, 5], data={"sources": {"disabled_seed_ids": self.disabled}}))


def test_wizard_choices_switch_seed_employers_off_once_and_never_override_the_user_later(engine):
    import_default_seed(engine)
    with engine.connect() as conn:
        a, b = [r.seed_id for r in conn.execute(select(tables.sources.c.seed_id).where(tables.sources.c.enabled == 1).limit(2))]
    assert apply_wizard_choices(engine, FakeSettings([a, b, "unknown-seed"])) == 2
    assert apply_wizard_choices(engine, FakeSettings([a, b])) == 0  # already user-owned now
    SourcesStore(engine).set_enabled([s.id for s in SourcesStore(engine).list() if s.seed_id == a], True)
    assert apply_wizard_choices(engine, FakeSettings([a, b])) == 0  # the user's later enable stands
    assert count(engine, tables.sources.c.seed_id == a, tables.sources.c.enabled == 1) == 1
    assert apply_wizard_choices(engine, FakeSettings([])) == 0 and apply_wizard_choices(engine, FakeSettings(["x"] * 3)) == 0


def test_an_auto_disabled_source_stays_off_across_restarts(engine):
    from jhp.sources.store import AUTO_DISABLE_AFTER

    import_default_seed(engine)
    store = SourcesStore(engine)
    target = next(s for s in store.list() if s.enabled and s.provider)
    for _ in range(AUTO_DISABLE_AFTER):
        store.record_result(target.id, "slug_gone")
    assert not store.get(target.id).enabled
    before = _events(engine)
    for _ in range(3):  # every api and worker start imports the seed again
        import_default_seed(engine)
    after = store.get(target.id)
    assert not after.enabled and after.fail_count == AUTO_DISABLE_AFTER
    assert _events(engine) == before == 1
    store.set_enabled([target.id], True)  # the user's choice still wins, and forgives the streak
    import_default_seed(engine)
    assert store.get(target.id).enabled and store.get(target.id).fail_count == 0


def _events(engine):
    with engine.connect() as conn:
        return conn.execute(select(func.count()).select_from(tables.event_log).where(tables.event_log.c.action == "source.auto_disabled")).scalar()
