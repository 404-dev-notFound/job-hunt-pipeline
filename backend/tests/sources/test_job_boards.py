from contracts import tables
from jhp.sources.entry_check import entry_problem
from jhp.sources.job_boards import JOB_BOARDS, JOBICY
from jhp.sources.store import SourcesStore
from tests.llm.helpers import FixedClock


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
