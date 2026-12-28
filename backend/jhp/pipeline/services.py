"""The ports one pipeline run needs, bundled. jhp/wiring.py (Wave 2) builds the real one; tests build fakes."""
from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import Engine

from contracts.ports import (
    AlertsSource,
    ApolloClient,
    Clock,
    CvBuilder,
    DocumentsRepo,
    Drafts,
    IngestService,
    JobsRepo,
    ProfileRepo,
    Scorer,
    SettingsRepo,
)
from jhp.pipeline.events import EventSink, NullEventSink
from jhp.pipeline.ports import BudgetPort, DailyCallsPort, Describer, Exporter, LivenessStage, PipelineReads, Refilter, ScanStage


@dataclass
class Services:
    engine: Engine
    clock: Clock
    reads: PipelineReads
    jobs: JobsRepo
    scorer: Scorer
    ingest: IngestService
    cv: CvBuilder
    drafts: Drafts
    documents: DocumentsRepo
    settings: SettingsRepo
    profile: ProfileRepo
    workspace: Path
    events: EventSink = field(default_factory=NullEventSink)
    scan: ScanStage | None = None
    alerts: AlertsSource | None = None
    describer: Describer | None = None
    refilter: Refilter | None = None
    apollo: ApolloClient | None = None
    budget: BudgetPort | None = None
    daily_calls: DailyCallsPort | None = None
    liveness: LivenessStage | None = None
    exporter: Exporter | None = None
    # Read by task handlers (ctx.services): WP9's HandlerContext and WP5's CvParser, bound by jhp/wiring.py.
    integrations: Any = None
    cv_parser: Any = None
    followups: Any = None


async def acall(fn: Any, *args: Any, **kwargs: Any) -> Any:
    """Call a port method: coroutine functions are awaited, blocking ones run in a thread (context is copied)."""
    if inspect.iscoroutinefunction(fn):
        return await fn(*args, **kwargs)
    result = await asyncio.to_thread(fn, *args, **kwargs)
    if inspect.isawaitable(result):
        return await result
    return result
