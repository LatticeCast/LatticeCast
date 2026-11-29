"""Shared bootstrap for e2e_test_*.py — one source of truth.

Test files import from here instead of redefining env / reroute / auth
boilerplate. Keeps the per-test scripts focused on one topic.

Exports:
    BASE        — backend base URL (BASE_URL env, default http://localhost:13491)
    BROWSER_WS  — playwright remote ws URL (BROWSER_WS env)
    login(user_name, password="") -> token
    api(method, path, token, **kw) -> requests.Response
    make_login_info(token, user_name, role="admin") -> JSON str
    seed_login_info(page, token, user_name, role="admin") -> None
                — seeds localStorage('loginInfo') so the SPA boots
                  authenticated. Must be called BEFORE the first goto.
    fatal(msg) -> None  (sys.exit(1) with FAIL prefix)
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from datetime import UTC, datetime
from typing import Any

import pytest
import requests

BASE: str = os.environ.get("BASE_URL", "http://localhost:13491").rstrip("/")
BROWSER_WS: str = os.environ.get("BROWSER_WS", "")

# --- Pacing -----------------------------------------------------------------
# The deployed target sits behind a CloudFront WAF that blocks one IP at
# ~3000 requests / 5 min (login: 100 / 5 min); the local nginx emulates it.
# Every request to BASE, API or browser, goes through one shared throttle.
# E2E_MAX_RPS overrides (0 disables).
MAX_RPS: float = float(os.environ.get("E2E_MAX_RPS", "4"))
BURST: float = float(os.environ.get("E2E_BURST", "10"))
_throttle_lock = threading.Lock()
_tokens = BURST
_last_refill = time.monotonic()


def throttle() -> None:
    """Token bucket shared by API calls and browser requests: MAX_RPS on average,
    with a small burst so deliberately concurrent requests are not forced into a queue."""
    global _tokens, _last_refill
    if MAX_RPS <= 0:
        return
    with _throttle_lock:
        now = time.monotonic()
        _tokens = min(BURST, _tokens + (now - _last_refill) * MAX_RPS)
        _last_refill = now
        wait = 0.0 if _tokens >= 1 else (1 - _tokens) / MAX_RPS
        _tokens -= 1
    if wait > 0:
        time.sleep(wait)


def is_cloudfront_block(status: int, server: str, body: str) -> bool:
    """A real WAF block, not a backend 403 relayed through CloudFront.

    CloudFront adds `x-cache: Error from cloudfront` to every non-2xx it relays, so that
    header proves nothing. A WAF block is answered by CloudFront itself: `Server: CloudFront`
    and an HTML "The request could not be satisfied" page; a backend 403 is JSON from uvicorn.
    """
    if status != 403:
        return False
    if server.strip().lower() == "cloudfront":
        return True
    text = body.lstrip().lower()
    return text.startswith("<!doctype html") and "the request could not be satisfied" in text


def waf_block_abort(where: str, status: int, server: str, body: str) -> None:
    """Fail the whole run at once with a clear message instead of cascading 403s."""
    if is_cloudfront_block(status, server, body):
        pytest.exit(
            f"CloudFront/WAF 403 on {where}: this IP is rate-limited (3000 req / 100 logins per 5 min). "
            f"Lower E2E_MAX_RPS (now {MAX_RPS}), wait 5 minutes, and rerun. Not retrying.",
            returncode=3,
        )


if MAX_RPS > 0:
    _orig_session_request = requests.Session.request

    def _paced_request(self, method, url, *args, **kw):
        if isinstance(url, str) and url.startswith(BASE):
            throttle()
        resp = _orig_session_request(self, method, url, *args, **kw)
        if isinstance(url, str) and url.startswith(BASE):
            waf_block_abort(f"{method} {url}", resp.status_code, resp.headers.get("server", ""), resp.text[:500])
        return resp

    requests.Session.request = _paced_request  # also covers requests.get/post/put/request


def pace_browser(browser):
    """Throttle every browser request to BASE (all pages and contexts) and abort on a CloudFront 403."""
    # The local vite dev server serves hundreds of modules per page; pace the browser
    # only against a deployed (bundled) target.
    if MAX_RPS <= 0 or not BASE.startswith("https://"):
        return browser

    def _route(route):
        if route.request.url.startswith(BASE):
            throttle()
        route.continue_()

    def _response(resp):
        if resp.url.startswith(BASE) and resp.status == 403:
            waf_block_abort(resp.url, 403, resp.headers.get("server", ""), "")

    def _arm(ctx):
        ctx.route("**/*", _route)
        ctx.on("response", _response)
        return ctx

    new_context, new_page = browser.new_context, browser.new_page

    def paced_new_context(*a, **kw):
        return _arm(new_context(*a, **kw))

    def paced_new_page(*a, **kw):
        page = new_page(*a, **kw)
        _arm(page.context)
        return page

    browser.new_context, browser.new_page = paced_new_context, paced_new_page
    return browser


def connect_browser(pw):
    """Connect to the playwright run-server in the `browser` container.

    e2e has no local Chromium — fall back is not an option. We fail
    loud if BROWSER_WS isn't set rather than pretend the test can
    proceed.
    """
    if not BROWSER_WS:
        fatal("BROWSER_WS env var not set — must point at ws://browser:4444")
    return pw.chromium.connect(BROWSER_WS)


def fatal(msg: str) -> None:
    print(f"FAIL: {msg}", file=sys.stderr)
    sys.exit(1)




_login_cache: dict[tuple[str, str], str] = {}


def login(user_name: str, password: str = "") -> str:
    """POST /login/password → bearer token (cached per run: the login limit is 100 / 5 min).

    Aborts the test on failure."""
    if (user_name, password) in _login_cache:
        return _login_cache[(user_name, password)]
    token = _login(user_name, password)
    _login_cache[(user_name, password)] = token
    return token


def _login(user_name: str, password: str) -> str:
    r = requests.post(
        f"{BASE}/api/v1/login/password",
        json={"user_name": user_name, "password": password},
        timeout=10,
    )
    if r.status_code != 200:
        fatal(f"login {user_name!r}: {r.status_code} {r.text[:200]}")
    return r.json()["access_token"]


def api(method: str, path: str, token: str, **kw) -> requests.Response:
    """Authenticated request helper. `path` is the FastAPI path (with leading /)."""
    return requests.request(
        method,
        f"{BASE}{path}",
        headers={"Authorization": f"Bearer {token}"},
        timeout=kw.pop("timeout", 15),
        **kw,
    )


def create_blank_table(token: str, table_name: str, workspace: str) -> str:
    """Create a blank table and return its identity, as text for URL building.

    The API takes `table_name` and answers with the database-assigned `table_id`,
    which is what every table-scoped path expects.
    """
    r = api(
        "POST",
        "/api/v1/tables",
        token,
        json={"table_name": table_name, "workspace_id": workspace},
    )
    assert r.status_code == 201, f"create table {table_name!r}: {r.status_code} {r.text[:200]}"
    return str(r.json()["table_id"])


# --- Views -------------------------------------------------------------------
# The server has no views. The web client keeps them in each workspace's `_config`
# table (see frontend/src/lib/backend/view_store.ts); these helpers read and write
# that table the same way, so a test sees what is really stored.

_CONFIG = "_config"
_CONFIG_COLUMNS = [{"name": "type", "type": "text"}, {"name": "data", "type": "text"}]


def _ok(response: requests.Response, status: int = 200) -> Any:
    assert response.status_code == status, f"{response.request.method} {response.url}: {response.status_code} {response.text[:200]}"
    return response.json() if response.content else None


class _ViewStore:
    def __init__(self, token: str, table_id: str | int) -> None:
        self.token, self.table_id = token, int(table_id)
        workspace = _ok(api("GET", f"/api/v1/tables/{table_id}", token))["workspace_id"]
        found = [t for t in _ok(api("GET", "/api/v1/tables", token))
                 if t["workspace_id"] == workspace and t["table_name"] == _CONFIG]
        config = found[0] if found else _ok(api("POST", "/api/v1/tables", token, json={
            "table_name": _CONFIG, "workspace_id": workspace, "columns": _CONFIG_COLUMNS}), 201)
        self.config_id = config["table_id"]
        self.col = {c["name"]: c["column_id"] for c in config["columns"]}

    def _entries(self) -> list[tuple[int, str, dict]]:
        """(row_id, type, data) of this table's entries; the server cannot filter inside `data`."""
        rows = _ok(api("GET", "/api/v1/rows", self.token, params={
            "table_ids": json.dumps([self.config_id]), "desc": "false"}))["items"]
        entries = [(r["row_id"], r["row_data"][self.col["type"]], json.loads(r["row_data"][self.col["data"]]))
                   for r in rows]
        return [(row_id, kind, data) for row_id, kind, data in entries if data["table_id"] == self.table_id]

    def orders(self) -> tuple[int | None, dict]:
        empty = {"order": [], "default_view": 0, "view_config": {}}
        for row_id, kind, data in self._entries():
            if kind == "view_orders":
                return row_id, {**empty, **data}
        return None, empty

    def state(self) -> dict:
        views = {row_id: {"view_id": row_id, "name": d["name"], "type": d["type"], "config": d["config"]}
                 for row_id, kind, d in self._entries() if kind == "view"}
        orders = self.orders()[1]
        ordered = [views[i] for i in orders["order"] if i in views]
        ordered += [v for i, v in sorted(views.items()) if i not in orders["order"]]
        return {"views": ordered, "view_order": [v["view_id"] for v in ordered],
                "default_view": orders["default_view"], "view_config": orders["view_config"]}

    def _write(self, row_id: int | None, kind: str, data: dict) -> int:
        text = json.dumps({**data, "table_id": self.table_id})
        if row_id is None:
            row = {self.col["type"]: kind, self.col["data"]: text}
            return _ok(api("POST", f"/api/v1/tables/{self.config_id}/rows", self.token, json={"row_data": row}), 201)["row_id"]
        _ok(api("PATCH", f"/api/v1/tables/{self.config_id}/rows/{row_id}", self.token,
                json={"row_data": {self.col["data"]: text}}))
        return row_id

    def add(self, name: str, type_: str, config: dict | None = None) -> int:
        return self._write(None, "view", {"name": name, "type": type_, "config": config or {}})

    def change(self, view_id: int, **updates: Any) -> None:
        data = next(d for row_id, kind, d in self._entries() if row_id == view_id and kind == "view")
        self._write(view_id, "view", {**data, **updates})

    def set_orders(self, **patch: Any) -> None:
        row_id, orders = self.orders()
        if "view_order" in patch:
            patch["order"] = patch.pop("view_order")
        self._write(row_id, "view_orders", {**orders, **patch})


def create_view(token: str, table_id: str | int, name: str, type_: str, config: dict | None = None) -> int:
    """Add a view the way the web client does and return its view_id."""
    return _ViewStore(token, table_id).add(name, type_, config)


def view_state(token: str, table_id: str | int) -> dict:
    """{views, view_order, default_view, view_config} as stored."""
    return _ViewStore(token, table_id).state()


def get_view(token: str, table_id: str | int, view_id: int) -> dict:
    return next(v for v in view_state(token, table_id)["views"] if v["view_id"] == view_id)


def update_view(token: str, table_id: str | int, view_id: int, **updates: Any) -> None:
    _ViewStore(token, table_id).change(view_id, **updates)


def set_view_settings(token: str, table_id: str | int, **patch: Any) -> None:
    """Set view_order, default_view or view_config."""
    _ViewStore(token, table_id).set_orders(**patch)


def create_from_gallery(page: Any, token: str, workspace_name: str, kind: str, table_name: str) -> dict:
    """Seed a table through the web client's template gallery and return it as stored."""
    page.goto(f"{BASE}/{workspace_name}", wait_until="domcontentloaded")
    page.get_by_test_id("create-table-from-template-btn").click()
    page.get_by_test_id(f"{kind}-template-name-input").fill(table_name)
    page.get_by_test_id(f"{kind}-template-submit").click()
    page.wait_for_url(re.compile(rf"/{re.escape(workspace_name)}/[^/?]+"), timeout=20000)
    found = [t for t in _ok(api("GET", "/api/v1/tables", token)) if t["table_name"] == table_name.lower()]
    assert len(found) == 1, f"table {table_name!r} after using the {kind} template: {found}"
    return {**found[0], **view_state(token, found[0]["table_id"])}


class _ClientResponse:
    def __init__(self, status_code: int, body: Any) -> None:
        self.status_code, self._body, self.ok = status_code, body, status_code < 400
        self.text = json.dumps(body)

    def json(self) -> Any:
        return self._body


def client_api(method: str, path: str, token: str, **kw) -> _ClientResponse | requests.Response:
    """What the web client does for a view, view setting or template, in request shape.

    The server has none of these routes: `path` only names the operation. Views are
    read from and written to `_config`; a template is a seeded table.
    """
    body = kw.get("json") or {}
    if seed := re.fullmatch(r"/api/v1/tables/template/(\w+)", path):
        workspace = body.get("workspace_id") or body.get("workspace_name")
        return _ClientResponse(201, create_seeded_table(token, seed[1], body["table_name"], workspace))
    if match := re.fullmatch(r"/api/v1/tables/(\d+)/views(?:/(\d+))?", path):
        store = _ViewStore(token, match[1])
        view_id = int(match[2]) if match[2] else None
        if method == "POST":
            store.add(body["name"], body["type"], body.get("config"))
            return _ClientResponse(201, store.state())
        if view_id is None:
            return _ClientResponse(200, store.state()["views"])
        found = next((v for v in store.state()["views"] if v["view_id"] == view_id), None)
        if found is None:
            return _ClientResponse(404, {"detail": "View not found"})
        if method == "GET":
            return _ClientResponse(200, found)
        store.change(view_id, **body)
        return _ClientResponse(200, store.state())
    if match := re.fullmatch(r"/api/v1/tables/(\d+)", path):
        if method == "PATCH" and "col_order" not in body:
            store = _ViewStore(token, match[1])
            store.set_orders(**body)
            return _ClientResponse(200, store.state())
        if method == "GET":
            table = _ok(api("GET", path, token))
            return _ClientResponse(200, {**table, **_ViewStore(token, match[1]).state()})
    return api(method, path, token, **kw)


def _stored(response: Any) -> dict:
    """The JSON a request wrote into a `_config` cell, or {} for any other request."""
    request = response.request
    if request.method not in ("POST", "PATCH") or "/rows" not in response.url:
        return {}
    for value in (request.post_data_json or {}).get("row_data", {}).values():
        if isinstance(value, str) and value.startswith("{"):
            body = json.loads(value)
            if "default_view" in body or ("name" in body and "type" in body):
                return body
    return {}


def is_view_update(response: Any, view_id: int | None = None) -> bool:
    return (response.request.method == "PATCH" and "name" in _stored(response)
            and (view_id is None or response.url.endswith(f"/rows/{view_id}")))


def is_view_create(response: Any) -> bool:
    return response.request.method == "POST" and "name" in _stored(response)


def is_view_delete(response: Any, view_id: int | None = None) -> bool:
    if response.request.method != "DELETE" or "/rows/" not in response.url:
        return False
    return view_id is None or response.url.endswith(f"/rows/{view_id}")


def is_view_settings_write(response: Any) -> bool:
    return "default_view" in _stored(response)


# --- Seeded tables ------------------------------------------------------------
# Templates live in the web client. Tests that only need a table shaped like one
# seed these columns themselves; the templates are tested through the UI.

_DOC = {"name": "Doc", "type": "blob", "options": {"kind": "text"}}
_SEEDS: dict[str, list[dict]] = {
    "basic": [{"name": "Title", "type": "text"}, _DOC, {"name": "Description", "type": "text"}],
    "pm": [
        {"name": "Title", "type": "text"}, _DOC,
        *[{"name": name, "type": "text", "options": {"display": "select", "choices": [{"value": v} for v in values]}}
          for name, values in (
              ("Type", ("epic", "story", "task", "bug")),
              ("Status", ("todo", "in_progress", "testing", "debugging", "review", "done", "merged")),
              ("Priority", ("critical", "high", "medium", "low")))],
        {"name": "Assignee", "type": "text"},
        {"name": "Start Date", "type": "int", "options": {"display": "date"}},
        {"name": "Due Date", "type": "int", "options": {"display": "date"}},
        {"name": "Estimate", "type": "int"}, {"name": "Tags", "type": "strings"},
        {"name": "Description", "type": "text"}, {"name": "Parent", "type": "text"},
    ],
}


def create_seeded_table(token: str, kind: str, table_name: str, workspace: str) -> dict:
    """Create a table with the columns of `kind`; for pm also its two views."""
    table = _ok(api("POST", "/api/v1/tables", token, json={
        "table_name": table_name, "workspace_id": workspace, "columns": _SEEDS[kind]}), 201)
    table["views"] = []
    if kind == "pm":
        col = {c["name"]: c["column_id"] for c in table["columns"]}
        store = _ViewStore(token, table["table_id"])
        board = store.add("Sprint Board", "kanban", {
            "group_by": col["Status"], "card_fields": [col["Title"], col["Priority"], col["Assignee"]]})
        roadmap = store.add("Roadmap", "timeline", {
            "start_col": col["Start Date"], "end_col": col["Due Date"],
            "color_by": col["Status"], "group_by": col["Type"]})
        store.set_orders(view_order=[board, roadmap], default_view=board)
        table["views"] = store.state()["views"]
    return table


def make_login_info(token: str, user_name: str, role: str = "admin") -> str:
    """Build the JSON the FE stores at localStorage('loginInfo')."""
    return json.dumps({
        "provider": "none",
        "accessToken": token,
        "userInfo": {
            "sub": token,
            "email": f"{user_name}@e2e.local",
            "name": user_name,
        },
        "role": role,
    })


def seed_login_info(page, token: str, user_name: str, role: str = "admin") -> None:
    """Inject loginInfo into localStorage BEFORE the first goto.

    Use `page.add_init_script` so the value is set on every navigation
    in this page's lifetime — the SPA reads localStorage during boot.
    """
    info = make_login_info(token, user_name, role)
    page.add_init_script(f"localStorage.setItem('loginInfo', {json.dumps(info)});")


# --- Columns ----------------------------------------------------------------
# The server stores five types (text, int, double, strings, blob). How a column is
# read is the client's choice, kept in options.display; these mirror the web
# client's readAs() so a test can say which reading it means.
_READINGS: dict[str, tuple[str, str | None]] = {
    "text": ("text", None),
    "url": ("text", "url"),
    "select": ("text", "select"),
    "checkbox": ("strings", "checkbox"),
    "int": ("int", None),
    "double": ("double", None),
    "date": ("int", "date"),
    "datetime": ("int", "datetime"),
    "tags": ("strings", None),
    "blob": ("blob", None),
}


def column_body(name: str, reading: str, options: dict | None = None) -> dict:
    """The POST /tables/{id}/columns body for a column read as `reading`."""
    col_type, display = _READINGS[reading]
    merged = dict(options or {})
    if display:
        merged["display"] = display
    body: dict[str, Any] = {"name": name, "type": col_type}
    if merged:
        body["options"] = merged
    return body


def reading_of(column: dict) -> str:
    """How the web client reads this column: its storage type plus options.display."""
    options = column.get("options")
    display = options.get("display") if isinstance(options, dict) else None
    if column["type"] == "text" and display in ("url", "select"):
        return display
    if column["type"] == "strings":
        # An array of strings: tags unless the column says it is a checkbox (T, F).
        return "checkbox" if display == "checkbox" else "tags"
    if column["type"] == "int" and display in ("date", "datetime"):
        return display
    return column["type"]


def epoch_ms(day: str) -> int:
    """UTC epoch milliseconds for an ISO date or datetime ('2026-06-01', '2026-06-01T12:30:00Z').

    A date is an int column the client reads as a date; the API takes the integer."""
    moment = datetime.fromisoformat(day.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return int(moment.timestamp() * 1000)
