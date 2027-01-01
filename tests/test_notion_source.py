import importlib

import notion_source


class Resp:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload


def page(company="Acme", role="AI Engineer"):
    return {"properties": {
        "Company": {"type": "title", "title": [{"plain_text": company}]},
        "Role": {"type": "rich_text", "rich_text": [{"plain_text": role}]}}}


def wire(monkeypatch, database, query_pages):
    """Stub the two Notion calls; record (method, url, headers, body)."""
    calls = []
    pages = list(query_pages)

    def get(url, headers=None, timeout=None):
        calls.append(("GET", url, headers, None))
        return database

    def post(url, headers=None, json=None, timeout=None):
        calls.append(("POST", url, headers, json))
        return pages.pop(0)

    monkeypatch.setattr(notion_source, "TOKEN", "token")
    monkeypatch.setattr(notion_source, "DB", "db-id")
    monkeypatch.setattr(notion_source.requests, "get", get)
    monkeypatch.setattr(notion_source.requests, "post", post)
    return calls


def test_disabled_without_credentials(monkeypatch):
    monkeypatch.setattr(notion_source, "TOKEN", "")
    monkeypatch.setattr(notion_source, "DB", "")
    assert not notion_source.enabled()
    assert notion_source.applied_keys() == set()


def test_url_match_ignores_query_and_trailing_slash():
    keys = {"https://linkedin.com/jobs/view/4012"}
    job = {"job_url": "https://linkedin.com/jobs/view/4012?ref=x", "id": "4012"}
    assert notion_source.already_applied(job, keys)


def test_numeric_id_match():
    """A hand-pasted tracker URL rarely matches the scraped one exactly,
    so the board's numeric id is the fallback."""
    keys = {"4012345678"}
    assert notion_source.already_applied(
        {"job_url": "https://elsewhere.example/x", "id": "4012345678"}, keys)


def test_short_ids_do_not_match_loosely():
    assert not notion_source.already_applied(
        {"job_url": "https://x.example/a", "id": "12"}, {"12"})


def test_no_keys_means_no_filtering():
    assert not notion_source.already_applied({"job_url": "x", "id": "1"}, set())


def test_queries_data_source_not_database(monkeypatch):
    """2025-09-03 migration: resolve the data source, then query it."""
    calls = wire(
        monkeypatch,
        Resp({"data_sources": [{"id": "source-id", "name": "Job Hunt Tracker"}]}),
        [Resp({"results": [page()], "has_more": False})])
    keys = notion_source.applied_keys()
    assert notion_source.status == "ok"
    assert "role:acme|ai engineer" in keys
    assert [(m, u) for m, u, _, _ in calls] == [
        ("GET", "https://api.notion.com/v1/databases/db-id"),
        ("POST", "https://api.notion.com/v1/data_sources/source-id/query")]
    assert all(h["Notion-Version"] == "2025-09-03" for _, _, h, _ in calls)


def test_env_values_are_stripped(monkeypatch):
    calls = wire(
        monkeypatch,
        Resp({"data_sources": [{"id": " source-id "}]}),
        [Resp({"results": [], "has_more": False})])
    monkeypatch.setattr(notion_source, "TOKEN", "  token\n")
    monkeypatch.setattr(notion_source, "DB", "\tdb-id ")
    assert notion_source.enabled()
    notion_source.applied_keys()
    assert calls[0][1].endswith("/databases/db-id")
    assert calls[1][1].endswith("/data_sources/source-id/query")
    assert all(h["Authorization"] == "Bearer token" for _, _, h, _ in calls)


def test_env_stripped_on_import(monkeypatch):
    monkeypatch.setenv("NOTION_TOKEN", " token\n")
    monkeypatch.setenv("NOTION_DB", " db-id\n")
    try:
        importlib.reload(notion_source)
        assert notion_source.TOKEN == "token"
        assert notion_source.DB == "db-id"
    finally:
        monkeypatch.delenv("NOTION_TOKEN", raising=False)
        monkeypatch.delenv("NOTION_DB", raising=False)
        importlib.reload(notion_source)


def test_single_data_source_needs_no_name(monkeypatch):
    calls = wire(
        monkeypatch,
        Resp({"data_sources": [{"id": "only-source"}]}),
        [Resp({"results": [page()], "has_more": False})])
    notion_source.applied_keys()
    assert calls[1][1].endswith("/data_sources/only-source/query")


def test_multiple_data_sources_pick_the_tracker(monkeypatch):
    calls = wire(
        monkeypatch,
        Resp({"data_sources": [
            {"id": "other", "name": "Notes"},
            {"id": "tracker", "name": "Job Hunt Tracker"}]}),
        [Resp({"results": [page()], "has_more": False})])
    notion_source.applied_keys()
    assert calls[1][1].endswith("/data_sources/tracker/query")


def test_multiple_data_sources_without_tracker_fail_safe(monkeypatch):
    calls = wire(
        monkeypatch,
        Resp({"data_sources": [
            {"id": "secret-one", "name": "Notes"},
            {"id": "secret-two", "name": "Archive"}]}),
        [])
    assert notion_source.applied_keys() == set()
    assert notion_source.status == "failed (multiple data sources)"
    assert "secret" not in notion_source.status
    assert [m for m, _, _, _ in calls] == ["GET"]


def test_pagination_follows_cursor(monkeypatch):
    calls = wire(
        monkeypatch,
        Resp({"data_sources": [{"id": "source-id"}]}),
        [Resp({"results": [page("Acme")], "has_more": True,
               "next_cursor": "cursor-2"}),
         Resp({"results": [page("Beta")], "has_more": False})])
    keys = notion_source.applied_keys()
    assert {"role:acme|ai engineer", "role:beta|ai engineer"} <= keys
    posts = [c for c in calls if c[0] == "POST"]
    assert posts[0][3] == {"page_size": 100}
    assert posts[1][3] == {"page_size": 100, "start_cursor": "cursor-2"}


def test_http_error_status_is_code_only(monkeypatch, caplog):
    wire(
        monkeypatch,
        Resp({"code": "object_not_found",
              "message": "database db-id token https://api.notion.com/secret"},
             status_code=404),
        [])
    assert notion_source.applied_keys() == set()
    assert notion_source.status == "failed (HTTP 404 object_not_found)"
    for leaked in ("db-id", "token", "api.notion.com", "secret"):
        assert leaked not in notion_source.status
        assert leaked not in caplog.text


def test_query_http_error_status_is_code_only(monkeypatch):
    wire(
        monkeypatch,
        Resp({"data_sources": [{"id": "source-id"}]}),
        [Resp({"code": "validation_error", "message": "source-id detail"},
              status_code=400)])
    assert notion_source.applied_keys() == set()
    assert notion_source.status == "failed (HTTP 400 validation_error)"
    assert "source-id" not in notion_source.status


def test_unsafe_error_code_is_not_echoed(monkeypatch):
    wire(
        monkeypatch,
        Resp({"code": "weird code with db-id", "message": "detail"},
             status_code=500),
        [])
    assert notion_source.applied_keys() == set()
    assert notion_source.status == "failed (HTTP 500)"


def test_row_count_counts_rows_not_keys(monkeypatch):
    wire(
        monkeypatch,
        Resp({"data_sources": [{"id": "source-id"}]}),
        [Resp({"results": [page("Acme"), page("Beta"), page()],
               "has_more": False})])
    notion_source.applied_keys()
    assert notion_source.row_count == 3


def test_row_count_zero_on_failure_and_off(monkeypatch):
    wire(
        monkeypatch,
        Resp({"code": "unauthorized", "message": "detail"}, status_code=401),
        [])
    notion_source.applied_keys()
    assert notion_source.status == "failed (HTTP 401 unauthorized)"
    assert notion_source.row_count == 0
    monkeypatch.setattr(notion_source, "TOKEN", "")
    monkeypatch.setattr(notion_source, "DB", "")
    notion_source.applied_keys()
    assert notion_source.status == "off"
    assert notion_source.row_count == 0
