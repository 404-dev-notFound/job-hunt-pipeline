"""master_tracker CLI – the scheduled run's only way to read or write the tracker.

Every command prints one JSON value on stdout. Exit code 0 = ok, 1 = error ({"error": ...}).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Callable

from cv_guard import tailor_or_fallback
from excel_io import export_workbook, read_all_user_edits
from launch_page import write_launch_page
from store import Store

DEFAULT_ROOT = Path(__file__).resolve().parent.parent
WORKBOOK = "Job_Applications_Tracker.xlsx"
BASE_CV = os.environ.get("JHP_BASE_CV", "Base_CV.tex")
SLUG_MAX = 40
JOB_SUMMARY_FIELDS = ("job_id", "company", "role", "location", "url", "apply_url", "domain",
                      "score", "score_career_ops", "score_ai_job_search", "fit_summary", "gaps", "sources")


class Paths:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.db = root / "pipeline" / "data" / "tracker.db"
        self.workbook = root / WORKBOOK
        self.applications = root / "applications"
        self.base_cv = root / BASE_CV


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:SLUG_MAX].strip("-") or "x"


def _load_json(path: str) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _summary(job: dict[str, Any]) -> dict[str, Any]:
    return {k: job.get(k) for k in JOB_SUMMARY_FIELDS}


def _job_folder(paths: Paths, job: dict[str, Any]) -> Path:
    if job.get("folder"):
        return Path(job["folder"])
    return paths.applications / f"{job['job_id']}_{_slug(job['company'])}_{_slug(job['role'])}"


def _require(store: Store, job_id: str) -> dict[str, Any]:
    job = store.get(job_id)
    if job is None:
        raise KeyError(f"unknown job {job_id}")
    return job


def _contacts_for(store: Store, job_id: str) -> list[dict[str, Any]]:
    return [c for c in store.contacts() if c["job_id"] == job_id]


def cmd_sync(store: Store, paths: Paths, args: argparse.Namespace) -> Any:
    return {"edits": store.apply_user_edits(read_all_user_edits(str(paths.workbook)))}


def cmd_ingest(store: Store, paths: Paths, args: argparse.Namespace) -> Any:
    data = _load_json(args.file)
    return store.ingest(data if isinstance(data, list) else [data])


def cmd_needs_scoring(store: Store, paths: Paths, args: argparse.Namespace) -> Any:
    return [_summary(j) for j in store.needs_scoring()]


def cmd_score(store: Store, paths: Paths, args: argparse.Namespace) -> Any:
    data = _load_json(args.file)
    items = data if isinstance(data, list) else [data]
    for item in items:
        _require(store, item["job_id"])
    store.set_scores(items)
    return {"scored": len(items)}


def cmd_queue(store: Store, paths: Paths, args: argparse.Namespace) -> Any:
    return [_summary(j) for j in store.queue(args.limit)]


def cmd_folder(store: Store, paths: Paths, args: argparse.Namespace) -> Any:
    folder = _job_folder(paths, _require(store, args.job))
    folder.mkdir(parents=True, exist_ok=True)
    return {"folder": str(folder)}


def cmd_prep(store: Store, paths: Paths, args: argparse.Namespace) -> Any:
    item = dict(_load_json(args.file))
    job = _require(store, item["job_id"])
    folder = _job_folder(paths, job)
    folder.mkdir(parents=True, exist_ok=True)
    base = paths.base_cv.read_text(encoding="utf-8")
    tailored_path = item.pop("tailored_tex_path", None)
    tailored = Path(tailored_path).read_text(encoding="utf-8") if tailored_path else base
    cv = tailor_or_fallback(base, tailored, str(folder))
    if not tailored_path:
        cv["cv_flag"] = "CV: base used – no tailored CV provided"
    answers = folder / "answers.md"
    item.update(folder=str(folder), cv_path=cv["cv_path"], cv_flag=cv["cv_flag"],
                answers_path=str(answers) if answers.exists() else "")
    store.save_prep(item)
    launch = write_launch_page(_require(store, job["job_id"]), _contacts_for(store, job["job_id"]), str(folder))
    return {"job_id": job["job_id"], "cv_path": cv["cv_path"], "cv_flag": cv["cv_flag"], "launch": launch}


def cmd_export(store: Store, paths: Paths, args: argparse.Namespace) -> Any:
    # Re-read edits right before rewriting, so a change the user saved mid-run (in Excel or the dashboard) survives.
    synced = store.apply_user_edits(read_all_user_edits(str(paths.workbook)))
    pages = 0
    for job in store.all_jobs():
        if job.get("folder") and Path(job["folder"]).is_dir():
            write_launch_page(job, _contacts_for(store, job["job_id"]), job["folder"])
            pages += 1
    written = export_workbook(store, str(paths.workbook))
    return {"workbook": written, "launch_pages": pages, "locked": written != str(paths.workbook),
            "synced_edits": synced}


def cmd_log_run(store: Store, paths: Paths, args: argparse.Namespace) -> Any:
    store.log_run(_load_json(args.file))
    return {"logged": True}


def cmd_seen(store: Store, paths: Paths, args: argparse.Namespace) -> Any:
    return store.seen_url_keys(args.since_hours)


COMMANDS: dict[str, Callable[[Store, Paths, argparse.Namespace], Any]] = {
    "sync": cmd_sync, "ingest": cmd_ingest, "needs-scoring": cmd_needs_scoring, "score": cmd_score,
    "queue": cmd_queue, "folder": cmd_folder, "prep": cmd_prep, "export": cmd_export,
    "log-run": cmd_log_run, "seen": cmd_seen,
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="master_tracker")
    parser.add_argument("--root", default=str(DEFAULT_ROOT), help="project root folder")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in COMMANDS:
        p = sub.add_parser(name)
        if name in ("ingest", "score", "prep", "log-run"):
            p.add_argument("--file", required=True)
        if name == "queue":
            p.add_argument("--limit", type=int, default=5)
        if name == "folder":
            p.add_argument("--job", required=True)
        if name == "seen":
            p.add_argument("--since-hours", type=int, default=24)
    return parser


def _emit(value: Any) -> None:
    sys.stdout.write(json.dumps(value, ensure_ascii=False, default=str) + "\n")


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    paths = Paths(Path(args.root))
    store = Store(str(paths.db))
    try:
        _emit(COMMANDS[args.cmd](store, paths, args))
        return 0
    except Exception as exc:  # noqa: BLE001 – the CLI contract is "always JSON"
        _emit({"error": f"{type(exc).__name__}: {exc}"})
        return 1
    finally:
        store.close()


if __name__ == "__main__":
    sys.exit(main())
