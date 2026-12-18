from __future__ import annotations

import asyncio
from dataclasses import dataclass

from contracts.models import ApolloSettings, Settings
from jhp.pipeline.events import DbEventSink
from jhp.pipeline.reads import SqlPipelineReads
from jhp.pipeline.runner import PipelineRunner
from jhp.pipeline.services import Services
from jhp.pipeline.store import RunStore
from tests.pipeline.fakes import (
    FakeApollo,
    FakeBudget,
    FakeCv,
    FakeDocumentsRepo,
    FakeDrafts,
    FakeIngest,
    FakeJobsRepo,
    FakeProfileRepo,
    FakeScanStage,
    FakeScorer,
    FakeSettingsRepo,
    InboxSink,
)


@dataclass
class Harness:
    svc: Services
    store: RunStore
    jobs: FakeJobsRepo
    scorer: FakeScorer
    ingest: FakeIngest
    cv: FakeCv
    drafts: FakeDrafts
    documents: FakeDocumentsRepo
    budget: FakeBudget
    scan: FakeScanStage
    apollo: FakeApollo
    inbox: InboxSink
    profile: FakeProfileRepo
    workspace: object

    def new_run(self, dry_run=False, trigger="manual"):
        run_id = self.store.create_run(trigger, dry_run, self.svc.clock.now())
        return self.store.claim_queued_run(self.svc.clock.now()) if run_id else None

    def execute(self, run):
        return asyncio.run(PipelineRunner(self.svc, self.store).execute(run))


def make_harness(engine, clock, tmp_path, apollo_enabled=False, **profile_kw) -> Harness:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    jobs = FakeJobsRepo(engine, clock)
    documents = FakeDocumentsRepo(engine, clock)
    scorer = FakeScorer(jobs, engine)
    ingest = FakeIngest(engine, jobs)
    cv = FakeCv(workspace, documents)
    drafts = FakeDrafts(workspace, engine)
    budget = FakeBudget()
    scan = FakeScanStage()
    apollo = FakeApollo(engine, clock)
    profile = FakeProfileRepo(**profile_kw)
    settings = Settings(apollo=ApolloSettings(enabled=apollo_enabled))
    svc = Services(
        engine=engine, clock=clock, reads=SqlPipelineReads(engine), jobs=jobs, scorer=scorer, ingest=ingest, cv=cv,
        drafts=drafts, documents=documents, settings=FakeSettingsRepo(settings), profile=profile, workspace=workspace,
        events=DbEventSink(engine, clock.now), scan=scan, apollo=apollo if apollo_enabled else None, budget=budget)
    return Harness(svc, RunStore(engine), jobs, scorer, ingest, cv, drafts, documents, budget, scan, apollo,
                   InboxSink(engine, clock), profile, workspace)
