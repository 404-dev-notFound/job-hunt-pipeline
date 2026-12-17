import http.client
import json
import threading
from pathlib import Path

import openpyxl
import pytest

from dashboard.server import create_server
from tests.test_dashboard_api import root  # noqa: F401  (fixture: tmp project root with a workbook)


@pytest.fixture()
def server(root):  # noqa: F811
    srv = create_server(root, port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def request(srv, method, path, body=None, headers=None):
    port = srv.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    hdrs = {"Host": f"127.0.0.1:{port}"}
    hdrs.update(headers or {})
    payload = json.dumps(body).encode() if body is not None else None
    conn.request(method, path, body=payload, headers=hdrs)
    res = conn.getresponse()
    data = res.read()
    conn.close()
    return res.status, dict(res.getheaders()), data


GOOD = {"Content-Type": "application/json", "X-Dashboard": "1"}


def test_index_and_static(server):
    status, headers, body = request(server, "GET", "/")
    assert status == 200 and b"<html" in body.lower()
    assert "default-src 'self'" in headers["Content-Security-Policy"]
    assert request(server, "GET", "/static/app.js")[0] == 200
    assert request(server, "GET", "/static/../server.py")[0] == 404


def test_api_data(server):
    status, headers, body = request(server, "GET", "/api/data")
    data = json.loads(body)
    assert status == 200 and data["jobs"][0]["job_id"] == "JOB-0001"
    assert headers["Cache-Control"] == "no-store"


def test_api_meta(server):
    status, _, body = request(server, "GET", "/api/meta")
    assert status == 200 and json.loads(body)["workbook"].endswith(".xlsx")


def test_files_are_served_only_from_applications(server):
    assert request(server, "GET", "/files/JOB-0001_acme_ai-engineer/cv.pdf")[0] == 200
    assert request(server, "GET", "/files/../t.db")[0] == 404
    assert request(server, "GET", "/files/..%2F..%2Ft.db")[0] == 404
    assert request(server, "GET", "/files/nope.pdf")[0] == 404


@pytest.mark.parametrize("path", [
    "/files/%2e%2e/t.db",
    "/files/%2E%2E%2Ft.db",
    "/files/..%5ct.db",
    "/files/..\\t.db",
    "/files//etc/passwd",
    "/files/%2fetc%2fpasswd",
    "/files/C:%2fWindows%2fwin.ini",
    "/files/C:%5cWindows%5cwin.ini",
    "/files/JOB-0001_acme_ai-engineer/cv.pdf%00.txt",
    "/files/JOB-0001_acme_ai-engineer/cv.pdf%0d%0aX-Evil:%201",
    "/files/",
    "/static/..%2fserver.py",
    "/static/%2e%2e/workbook_api.py",
    "/static/",
])
def test_traversal_attempts_get_404(server, path):
    status, headers, _ = request(server, "GET", path)
    assert status == 404
    assert "X-Evil" not in headers


def test_file_content_types(server):
    assert request(server, "GET", "/files/JOB-0001_acme_ai-engineer/cv.pdf")[1]["Content-Type"] == "application/pdf"
    assert request(server, "GET", "/static/app.js")[1]["Content-Type"] == "text/javascript; charset=utf-8"
    assert request(server, "GET", "/static/styles.css")[1]["Content-Type"] == "text/css; charset=utf-8"
    assert request(server, "GET", "/")[1]["Content-Type"] == "text/html; charset=utf-8"


def test_unreadable_file_gets_404(server, monkeypatch):
    def refuse(self):
        raise PermissionError("locked")
    monkeypatch.setattr(Path, "read_bytes", refuse)
    assert request(server, "GET", "/files/JOB-0001_acme_ai-engineer/cv.pdf")[0] == 404


def test_header_with_line_break_is_never_sent(server, monkeypatch):
    from dashboard import server as server_module
    monkeypatch.setattr(server_module, "CSP", "default-src 'self'\r\nX-Evil: 1")
    status, headers, body = request(server, "GET", "/")
    assert status == 500 and "X-Evil" not in headers
    assert json.loads(body)["error"] == "internal error"


def test_bad_host_is_rejected(server):
    assert request(server, "GET", "/api/data", headers={"Host": "evil.example:80"})[0] == 403


def test_post_requires_dashboard_header(server):
    status, _, _ = request(server, "POST", "/api/jobs/JOB-0001", {"notes": "x"},
                           {"Content-Type": "application/json"})
    assert status == 403


def test_post_saves_edit(server, root):  # noqa: F811
    status, _, body = request(server, "POST", "/api/jobs/JOB-0001", {"status": "Applied"}, GOOD)
    assert status == 200 and json.loads(body)["ok"] is True
    ws = openpyxl.load_workbook(root / "Job_Applications_Tracker.xlsx")["Jobs"]
    assert ws["P2"].value == "Applied"


def test_post_invalid_edit(server):
    status, _, body = request(server, "POST", "/api/jobs/JOB-0001", {"status": "Nope"}, GOOD)
    assert status == 400 and "status" in json.loads(body)["error"]


def test_post_bad_json(server):
    port = server.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("POST", "/api/jobs/JOB-0001", body=b"{not json", headers={**GOOD, "Host": f"127.0.0.1:{port}"})
    assert conn.getresponse().status == 400


def test_post_locked_returns_423(server, monkeypatch):
    def boom(self, filename):
        raise PermissionError("locked")
    monkeypatch.setattr(openpyxl.Workbook, "save", boom)
    status, _, body = request(server, "POST", "/api/jobs/JOB-0001", {"notes": "x"}, GOOD)
    assert status == 423 and json.loads(body)["locked"] is True


def test_unknown_route(server):
    assert request(server, "GET", "/nope")[0] == 404
    assert request(server, "POST", "/api/other", {}, GOOD)[0] == 404


def test_second_server_on_same_port_fails(server, root):  # noqa: F811
    with pytest.raises(OSError):
        create_server(root, port=server.server_address[1])
