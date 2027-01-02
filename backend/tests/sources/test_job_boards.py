from contracts import tables
from jhp.sources.entry_check import entry_problem
from jhp.sources.job_boards import JOB_BOARDS, JOBICY
from jhp.sources.store import SourcesStore
from tests.llm.helpers import FixedClock


def test_only_unchanged_legacy_board_entries_are_upgraded():
    from jhp.sources.job_boards import FOUR_DAY, HIMALAYAS, effective_entry

    for preset, old_pages in (
        (HIMALAYAS, {"in": "query", "path": "offset", "step": 20, "size": 20, "max": 4}),
        (FOUR_DAY, {"in": "query", "path": "page", "start": 1, "max": 3}),
    ):
        legacy = preset.model_copy(deep=True).entry
        legacy.pop("min_poll_minutes")
        legacy["json_api"]["pages"] = old_pages
        assert effective_entry(preset.provider, legacy) == preset.entry
        legacy["json_api"]["pages"]["max"] = 1
        assert effective_entry(preset.provider, legacy) == legacy


def test_board_catalog_and_jobicy_poll_interval(tmp_path):
    assert len({row.name for row in JOB_BOARDS}) == 50
    presets = [row.scan for row in JOB_BOARDS if row.scan]
    assert len(presets) == 10
    assert all(entry_problem(preset.entry) is None for preset in presets)
    engine = tables.create_test_engine(tmp_path / "jobs.db")
    clock = FixedClock()
    store = SourcesStore(engine, clock.now)
    source = store.add_custom(JOBICY)
    assert store.scannable()[0].source_id == source.id
    store.record_result(source.id, "reachable")
    assert store.scannable() == []
    clock.current = store.get(source.id).next_retry_at
    assert store.scannable()[0].source_id == source.id
    engine.dispose()
