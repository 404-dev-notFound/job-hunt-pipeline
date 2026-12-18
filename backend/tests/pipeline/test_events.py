import asyncio
import json
from datetime import datetime, timezone

import pytest

from contracts.api_models import SseFrame, SseHeartbeat, SseRunFinished, SseRunStarted, SseRunStep
from jhp.pipeline.events import DbEventSink, EventReader, encode_frame

UTC = timezone.utc
NOW = datetime(2026, 12, 9, 6, 0, tzinfo=UTC)


@pytest.fixture
def sink(engine):
    return DbEventSink(engine, lambda: NOW)


def test_events_round_trip_through_event_log_with_increasing_ids(engine, sink):
    sink.emit(SseRunStarted(type="run_started", run_id=1, trigger="manual"))
    sink.emit(SseRunStep(type="run_step", run_id=1, step="scan", status="running"))
    frames = EventReader(engine).read_after(0)
    assert [f.event.type for f in frames] == ["run_started", "run_step"]
    assert frames[0].id < frames[1].id
    assert EventReader(engine).read_after(frames[0].id)[0].event.type == "run_step"


def test_reader_ignores_other_event_log_rows(engine, sink):
    from sqlalchemy import insert

    from contracts import tables

    with engine.begin() as conn:
        conn.execute(insert(tables.event_log).values(ts="x", action="job.status", object_type="job", object_id="J-1",
                                                     meta=json.dumps({"type": "run_started"})))
    sink.emit(SseRunFinished(type="run_finished", run_id=1, status="succeeded"))
    assert [f.event.type for f in EventReader(engine).read_after(0)] == ["run_finished"]


def test_latest_id_is_zero_when_empty_then_tracks_the_newest(engine, sink):
    reader = EventReader(engine)
    assert reader.latest_id() == 0
    sink.emit(SseRunFinished(type="run_finished", run_id=1, status="succeeded"))
    assert reader.latest_id() >= 1


def test_encode_frame_is_valid_sse():
    frame = SseFrame(id=7, event=SseHeartbeat(type="heartbeat", at=NOW))
    text = encode_frame(frame)
    assert text.startswith("id: 7\nevent: heartbeat\ndata: ") and text.endswith("\n\n")
    data = json.loads(text.split("data: ", 1)[1])
    assert SseFrame.model_validate(data) == frame


def test_old_sse_rows_are_pruned_but_other_rows_stay(engine, sink):
    from sqlalchemy import insert, select

    from contracts import tables

    with engine.begin() as conn:
        conn.execute(insert(tables.event_log).values(ts="2020-01-01T00:00:00Z", action="audit", object_type="x",
                                                     object_id="1", meta="{}"))
        conn.execute(insert(tables.event_log).values(ts="2020-01-01T00:00:00Z", action="sse", object_type="x",
                                                     object_id="1", meta="{}"))
    sink.emit(SseRunFinished(type="run_finished", run_id=1, status="succeeded"))
    assert sink.prune(NOW, keep_days=7) == 1
    with engine.connect() as conn:
        actions = sorted(r.action for r in conn.execute(select(tables.event_log.c.action)))
    assert actions == ["audit", "sse"]


def test_stream_replays_after_last_event_id_and_heartbeats_when_idle(engine, sink):
    from jhp.pipeline.events import stream_frames

    sink.emit(SseRunStarted(type="run_started", run_id=1, trigger="manual"))
    sink.emit(SseRunFinished(type="run_finished", run_id=1, status="succeeded"))
    reader = EventReader(engine)
    sleeps = []

    async def sleep(seconds):
        sleeps.append(seconds)

    async def collect(after):
        out = []
        async for text in stream_frames(reader, after, lambda: NOW, sleep=sleep, poll_s=0.5, heartbeat_s=1.0,
                                        max_loops=4):
            out.append(text)
        return out

    first = asyncio.run(collect(0))
    assert [t.split("\n")[1] for t in first[:2]] == ["event: run_started", "event: run_finished"]
    assert any("event: heartbeat" in t for t in first)
    after_first = asyncio.run(collect(reader.latest_id()))
    assert all("event: heartbeat" in t for t in after_first)
