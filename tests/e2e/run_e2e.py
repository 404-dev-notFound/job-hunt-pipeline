"""End-to-end smoke of the whole local product through its real HTTP API (stage 3 of WP11).

    python tests/e2e/run_e2e.py                 # build + start the stack, run the scenario, tear it down
    python tests/e2e/run_e2e.py --keep          # leave the stack running afterwards (project jhp-e2e)

Scenario: first-run wizard -> AI key -> key test -> upload the user's own LaTeX CV -> parse + confirm facts -> paste a
posting -> run -> the job reaches 'Ready to review' with a tailored CV PDF and drafts. Then it proves the safety claims:
the product only PREPARED (nothing marked emailed/applied/contacted, no outbound mail or apply call), no key, access token,
CV line or posting line in any container log, the api has no route out and only worker and scanner sit on the egress network.

The model is the scripted fake (tests/e2e/fakes) and the scanner is the fake scanner: both are selected only by
tests/e2e/compose.e2e.yaml. Docker is required; the project `jhp-e2e`, its volumes and the image tag `e2e` are the only things touched.
Exit code 0 only when every assertion held. Uses the standard library only.
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
PROJECT = "jhp-e2e"
COMPOSE = ["docker", "compose", "-p", PROJECT, "-f", str(ROOT / "compose.yaml"), "-f", str(ROOT / "tests/e2e/compose.e2e.yaml")]
# Own image tag, so a test build never replaces the `latest` images of a stack you really use.
COMPOSE_ENV = {**os.environ, "JHP_VERSION": "e2e"}
PORT = int(os.environ.get("JHP_E2E_PORT", "18765"))
PUBLIC = "http://127.0.0.1:8765"  # what the browser would send; the stack is reached on PORT
KEY_CANARY = "sk-ant-api03-E2ECANARY" + uuid.uuid4().hex
CV_FILE = ROOT / "backend/tests/fixtures/base_cv.tex"
POSTING = (ROOT / "tests/e2e/posting.txt").read_text(encoding="utf-8")
POLL_S, TASK_TIMEOUT_S, RUN_TIMEOUT_S = 2.0, 120, 600


class Failure(AssertionError):
    pass


def check(condition: bool, message: str) -> None:
    if not condition:
        raise Failure(message)
    print(f"ok   {message}")


def compose(*args: str, capture: bool = True, check_rc: bool = True) -> str:
    done = subprocess.run([*COMPOSE, *args], capture_output=capture, encoding="utf-8", errors="replace", cwd=ROOT, env=COMPOSE_ENV, check=False)
    if check_rc and done.returncode != 0:
        raise Failure(f"docker compose {' '.join(args)} failed: {done.stderr[-800:]}")
    return (done.stdout or "") + (done.stderr or "")


class Api:
    """The stack's HTTP API exactly as the browser calls it: public Host/Origin, X-App, access token."""

    def __init__(self, token: str) -> None:
        self.token = token

    def call(self, method: str, path: str, body: object = None, raw: bytes | None = None, content_type: str | None = None):
        headers = {"Host": PUBLIC.split("//")[1], "X-App": "1", "Origin": PUBLIC, "X-Access-Token": self.token}
        data = raw
        if body is not None:
            data, content_type = json.dumps(body).encode(), "application/json"
        if content_type:
            headers["Content-Type"] = content_type
        conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=60)
        conn.request(method, path, body=data, headers=headers)
        response = conn.getresponse()
        payload = response.read()
        conn.close()
        try:
            parsed = json.loads(payload) if payload else None
        except ValueError:
            parsed = None
        return response.status, parsed

    def ok(self, method: str, path: str, body: object = None, expect: tuple[int, ...] = (200, 201, 202, 204), **kw):
        status, parsed = self.call(method, path, body, **kw)
        if status not in expect:
            raise Failure(f"{method} {path} -> {status} {json.dumps(parsed)[:300]}")
        return parsed

    def wait_task(self, task_id: int) -> dict:
        deadline = time.monotonic() + TASK_TIMEOUT_S
        while time.monotonic() < deadline:
            task = self.ok("GET", f"/api/tasks/{task_id}")
            if task["status"] in ("succeeded", "failed"):
                return task
            time.sleep(POLL_S)
        raise Failure(f"task {task_id} did not finish in {TASK_TIMEOUT_S}s")


def multipart(name: str, filename: str, data: bytes) -> tuple[bytes, str]:
    boundary = "----jhpe2e" + uuid.uuid4().hex
    head = f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n'
    return head.encode() + data + f"\r\n--{boundary}--\r\n".encode(), f"multipart/form-data; boundary={boundary}"


# ----------------------------------------------------------------------------------------------- scenario steps

def login_token() -> str:
    out = compose("exec", "-T", "api", "python", "-m", "jhp.access_main")
    match = re.search(r"#access=(\S+)", out)
    if not match:
        raise Failure("could not read the access link from the api container")
    return match.group(1)


def first_run_wizard(api: Api) -> None:
    """Steps 0 (privacy), 1 (AI, key in the secret store), 4 (hunt template), 5 (schedule). Payload details follow
    jhp/onboarding/steps.py; the template id comes from GET /api/templates."""
    check(api.ok("GET", "/api/wizard") == {"step": 0, "completed_steps": [], "data": {}}, "a fresh install starts the wizard at step 0")
    notice = api.ok("GET", "/api/templates")
    template = next(t for t in notice if t["id"] != "other")["id"]
    from_privacy = {"step": 1, "completed_steps": [0], "data": {"privacy": {"acknowledged": True, "version": privacy_version()}}}
    api.ok("PUT", "/api/wizard", from_privacy)
    api.ok("PUT", "/api/secrets/ai:anthropic", {"value": KEY_CANARY})
    ai = {"provider": "anthropic"}
    api.ok("PUT", "/api/wizard", {**from_privacy, "step": 1, "data": {**from_privacy["data"], "ai": ai}})
    task = api.wait_task(api.ok("POST", "/api/wizard/test-ai")["task_id"])
    check(task["status"] == "succeeded" and "sk-ant" not in json.dumps(task), "the AI key test passes against the fake model and never echoes the key")
    # The hunt step may only be completed once the profile for that job type is saved (titles and locations).
    profile = api.ok("GET", "/api/profile")
    api.ok("PUT", "/api/profile", {**{k: v for k, v in profile.items() if k not in ("version", "base_cv_document_id")},
                                   "template_id": template, "target_titles": ["Machine Learning Engineer"],
                                   "target_locations": ["Dubai"], "languages": ["English (C1)"]})
    data = {**from_privacy["data"], "ai": ai, "hunt": {"template_id": template}, "schedule": {"slot_times": ["07:00"], "tz": "UTC"}}
    api.ok("PUT", "/api/wizard", {"step": 5, "completed_steps": [0, 1, 4, 5], "data": data})
    check(api.ok("GET", "/api/wizard")["completed_steps"] == [0, 1, 4, 5], "the required wizard steps are saved")


def privacy_version() -> str:
    text = (ROOT / "backend/jhp/onboarding/privacy.py").read_text(encoding="utf-8")
    return re.search(r'PRIVACY_VERSION\s*=\s*"([^"]+)"', text).group(1)


def upload_and_confirm_cv(api: Api) -> None:
    body, content_type = multipart("file", "cv.tex", CV_FILE.read_bytes())
    accepted = api.ok("POST", "/api/cv/upload", raw=body, content_type=content_type)
    check(api.wait_task(accepted["task_id"])["status"] == "succeeded", "the CV is parsed into unverified fact cards")
    confirmed = api.ok("POST", "/api/facts/confirm-all", {})
    check(confirmed["confirmed"] >= 1, "the user confirms the fact cards")


def prepare_the_jobs(api: Api) -> list[str]:
    api.ok("POST", "/api/paste", {"text": POSTING})
    run = api.ok("POST", "/api/runs", {"dry_run": False})
    deadline = time.monotonic() + RUN_TIMEOUT_S
    while time.monotonic() < deadline:
        run = api.ok("GET", f"/api/runs/{run['id']}")
        if run["status"] not in ("queued", "running"):
            break
        time.sleep(POLL_S)
    check(run["status"] in ("succeeded", "partial"), f"the run finishes (status {run['status']})")
    jobs = api.ok("GET", "/api/jobs?status=Ready%20to%20review")["items"]
    check(len(jobs) == 2, f"the pasted posting and the scanner's posting both reach 'Ready to review' ({len(jobs)} jobs)")
    return [job["job_id"] for job in jobs]


def assert_prepared_only(api: Api, job_ids: list[str]) -> None:
    for job_id in job_ids:
        job = api.ok("GET", f"/api/jobs/{job_id}")
        check(not any(job.get(f) for f in ("applied_at", "emailed_at", "linkedin_at")), f"{job_id}: nothing is marked applied, emailed or contacted")
        kinds = {d["kind"] for d in api.ok("GET", f"/api/jobs/{job_id}/documents")}
        check({"tailored_pdf", "answers_md"} <= kinds, f"{job_id}: the CV PDF ({job.get('cv_flag')}) and the answers draft exist ({sorted(kinds)})")
        check(job.get("cv_flag") == "tailored", f"{job_id}: the CV is tailored, not the base CV ({job.get('cv_flag')})")
        scores = api.ok("GET", f"/api/jobs/{job_id}/scores")
        check({s["scorer"] for s in scores} >= {"triage", "evaluate"}, f"{job_id}: triage and evaluate scores are recorded")
        check(api.ok("GET", f"/api/jobs/{job_id}/evaluation")["rubric_version"], f"{job_id}: a verified evaluation is stored")
    hosts = {row["host"] for row in api.ok("GET", "/api/network-log")}
    check(not hosts & {"smtp.gmail.com", "gmail.googleapis.com", "api.apollo.io"}, f"no mail, Gmail or Apollo traffic ({sorted(hosts)})")


def assert_no_leaks(token: str) -> None:
    logs = compose("logs", "--no-color", "--no-log-prefix")
    check("Application startup complete" in logs and '"logger": "jhp.' in logs, "the api and worker logs were read")
    cv_lines = [" ".join(line.split()) for line in CV_FILE.read_text(encoding="utf-8").splitlines()]
    cv_lines = [line for line in cv_lines if len(line) >= 30 and not line.startswith("%")][:40]
    posting_lines = [line.strip() for line in POSTING.splitlines() if len(line.strip()) >= 30]
    check(KEY_CANARY not in logs and token not in logs, "no API key and no access token in any container log")
    leaked = [line for line in cv_lines + posting_lines if line in logs]
    check(not leaked, "no CV or posting text in any container log")


def assert_network_shape() -> None:
    nets = {}
    for service in ("api", "edge", "worker", "scanner", "render", "init"):
        ids = compose("ps", "-q", service).split()
        if not ids:
            continue
        info = json.loads(subprocess.run(["docker", "inspect", ids[0]], capture_output=True, encoding="utf-8", errors="replace", check=True).stdout)[0]
        nets[service] = set(info["NetworkSettings"]["Networks"]) | ({"none"} if info["HostConfig"]["NetworkMode"] == "none" else set())
    egress = f"{PROJECT}_egress"
    check({s for s, n in nets.items() if egress in n} == {"worker", "scanner"}, f"only worker and scanner are on the egress network ({nets})")
    check(nets["api"] == {f"{PROJECT}_apinet"}, "the api is on the internal api network only")
    probe = "import socket,sys\ntry:\n socket.create_connection(('1.1.1.1',443),4)\nexcept OSError:\n sys.exit(0)\nsys.exit(1)"
    done = subprocess.run([*COMPOSE, "exec", "-T", "api", "python", "-c", probe], capture_output=True, encoding="utf-8", errors="replace", cwd=ROOT, env=COMPOSE_ENV)
    check(done.returncode == 0, "the api container cannot open a connection to the internet")
    static = subprocess.run([sys.executable, str(ROOT / "scripts/check_egress.py")], cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace")
    check(static.returncode == 0, "scripts/check_egress.py: no outbound code reachable from the api")


EXPECTED_OVERLAY_DELTAS = ("edge: ports must be", "scanner: volumes must be", "worker: volumes must be")


def assert_policy_unchanged() -> None:
    """The merged stack must satisfy the same compose policy as the shipped one, except the three deliberate overlay deltas."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import check_compose

    merged = json.loads(compose("config", "--format", "json"))
    unexpected = [v for v in check_compose.violations(merged, ROOT) if not v.startswith(EXPECTED_OVERLAY_DELTAS)]
    check(not unexpected, f"the e2e overlay weakens no compose policy ({unexpected})")


def wait_for_edge() -> None:
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        try:
            conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=3)
            conn.request("GET", "/healthz", headers={"Host": PUBLIC.split("//")[1]})
            if conn.getresponse().status == 200:
                return
        except OSError:
            pass
        time.sleep(2)
    raise Failure("the stack did not become healthy")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--keep", action="store_true", help="leave the stack running")
    parser.add_argument("--no-build", action="store_true", help="reuse the images already built for this project")
    args = parser.parse_args(argv)
    try:
        assert_policy_unchanged()
        compose("up", "-d", *([] if args.no_build else ["--build"]), "--wait", "--wait-timeout", "600")
        wait_for_edge()
        token = login_token()
        api = Api(token)
        first_run_wizard(api)
        upload_and_confirm_cv(api)
        job_ids = prepare_the_jobs(api)
        assert_prepared_only(api, job_ids)
        assert_network_shape()
        assert_no_leaks(token)
        print("E2E PASSED")
        return 0
    except Failure as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        print(compose("logs", "--no-color", "--tail", "40", check_rc=False)[-3000:], file=sys.stderr)
        return 1
    finally:
        if not args.keep:
            compose("down", "-v", "--remove-orphans", check_rc=False)


if __name__ == "__main__":
    raise SystemExit(main())
