"""End to end on fakes: scanner NDJSON fixture -> inbox -> ingest -> scored -> prepared (Ready to review)."""
from pathlib import Path

import httpx
from sqlalchemy import select

from contracts import tables
from contracts.models import ScanSource
from jhp.pipeline.scan_stage import ScannerScanStage
from jhp.pipeline.scanner_http import HttpScannerClient
from tests.pipeline.harness import make_harness

FIXTURE = Path(__file__).resolve().parents[2] / "contracts" / "fixtures" / "scanner_stream.ndjson"


def test_scanner_stream_to_ready_to_review_with_launch_pack(engine, clock, tmp_path):
    token = tmp_path / "scanner.token"
    token.write_text("b" * 64, encoding="ascii")
    transport = httpx.MockTransport(lambda req: httpx.Response(200, content=FIXTURE.read_bytes()))
    client = HttpScannerClient("http://scanner:8080", token, transport=transport)
    h = make_harness(engine, clock, tmp_path, max_prepare_per_run=3)
    h.svc.scan = ScannerScanStage(client, lambda: [ScanSource(source_id=7, provider="greenhouse", entry={}),
                                                   ScanSource(source_id=9, provider="lever", entry={})], h.inbox)
    run = h.new_run()
    assert h.execute(run) == "succeeded"
    stored = h.store.get_run(run.id)
    assert stored.counts["scanned"] == 5 and stored.counts["new"] == 5
    assert stored.counts["triaged"] == 5 and stored.counts["prepared"] == 3 and stored.counts["qualified"] == 3
    with engine.connect() as conn:
        ready = conn.execute(select(tables.jobs).where(tables.jobs.c.status == "Ready to review")).all()
        queued = conn.execute(select(tables.jobs).where(tables.jobs.c.status == "Queued")).all()
        inbox = conn.execute(select(tables.inbox)).all()
    assert len(ready) == 3 and len(queued) == 2 and len(inbox) == 5 and all(r.processed_at for r in inbox)
    for job in ready:
        launch = h.workspace / job.folder / "launch.html"
        text = launch.read_text(encoding="utf-8")
        assert "Open application" in text and job.job_id in text
        assert (h.workspace / job.folder / "answers.md").is_file()
