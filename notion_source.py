"""Read the Notion applications tracker so already-actioned roles stay out.

The tracker is the system of record for what has been applied to. Without
this the pipeline happily re-surfaces a job that was applied to last week,
because dedupe only knows what it has *reported*, not what was *done*.

Disabled unless NOTION_TOKEN and NOTION_DB are set; a failure here never
blocks a run.
"""

import logging
import os
import re
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

import requests

import seen_store

log = logging.getLogger(__name__)

# Secrets pasted into CI settings often pick up a trailing newline or
# spaces; either would make an otherwise valid token/id fail.
TOKEN = os.environ.get("NOTION_TOKEN", "").strip()
DB = os.environ.get("NOTION_DB", "").strip()
API = "https://api.notion.com/v1"
# From 2025-09-03 a database is a container of data sources, and rows
# are queried through a data source, not the database itself.
VERSION = "2025-09-03"
TRACKER_NAME = "Job Hunt Tracker"

# "off", "ok" or "failed (...)", shown in the digest and last-run.json.
status = "off"
# Rows read on the last applied_keys() call. Count only: no ids or titles,
# so the manual Notion check can print it in public Actions logs.
row_count = 0

_ID = re.compile(r"(\d{6,})")
# Notion error codes are short snake_case words. Anything else is not
# echoed: error messages can carry ids, urls and other private detail,
# and Actions logs on a public repo are public.
_SAFE_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")


class _NotionFailure(Exception):
    """A failure whose detail is already safe to log and report."""

    def __init__(self, detail):
        super().__init__(detail)
        self.detail = detail


def _token():
    return (TOKEN or "").strip()


def _db():
    return (DB or "").strip()


def enabled():
    return bool(_token() and _db())


def _headers():
    return {"Authorization": f"Bearer {_token()}",
            "Notion-Version": VERSION,
            "Content-Type": "application/json"}


def _data(resp):
    """Parsed JSON body, or a safe failure: HTTP code + error code only."""
    if resp.status_code >= 400:
        code = ""
        try:
            code = (resp.json() or {}).get("code") or ""
        except Exception:
            code = ""
        detail = f"HTTP {resp.status_code}"
        if isinstance(code, str) and _SAFE_CODE.match(code):
            detail += f" {code}"
        raise _NotionFailure(detail)
    return resp.json() or {}


def _source_name(source):
    name = source.get("name")
    if isinstance(name, str):
        return name.strip()
    if isinstance(name, list):  # rich-text shaped names, defensively
        return "".join(
            chunk.get("plain_text") or chunk.get("text", {}).get("content") or ""
            for chunk in name if isinstance(chunk, dict)).strip()
    return ""


def _data_source_id(timeout, headers):
    """Resolve the tracker database id to the data source to query."""
    resp = requests.get(f"{API}/databases/{quote(_db(), safe='-')}",
                        headers=headers, timeout=timeout)
    sources = [s for s in _data(resp).get("data_sources") or []
               if isinstance(s, dict) and str(s.get("id") or "").strip()]
    if len(sources) == 1:
        return str(sources[0]["id"]).strip()
    if not sources:
        raise _NotionFailure("no data sources")
    wanted = TRACKER_NAME.lower()
    named = [(s, _source_name(s).lower()) for s in sources]
    exact = [s for s, name in named if name == wanted]
    if len(exact) == 1:
        return str(exact[0]["id"]).strip()
    partial = [s for s, name in named if wanted in name]
    if len(partial) == 1:
        return str(partial[0]["id"]).strip()
    # Guessing between several data sources could filter against the
    # wrong table; fail safe and report without naming any of them.
    raise _NotionFailure("multiple data sources")


def _rows(timeout):
    """Every page in the tracker data source, following pagination."""
    headers = _headers()
    source_id = quote(_data_source_id(timeout, headers), safe="-")
    out, cursor = [], None
    while True:
        body = {"page_size": 100}
        if cursor:
            body["start_cursor"] = cursor
        resp = requests.post(f"{API}/data_sources/{source_id}/query",
                             headers=headers, json=body, timeout=timeout)
        data = _data(resp)
        out.extend(data.get("results", []))
        if not data.get("has_more"):
            return out
        cursor = data.get("next_cursor")


def _values(page):
    """Any URL or plain-text value on a page, flattened."""
    found = []
    for prop in (page.get("properties") or {}).values():
        kind = prop.get("type")
        if kind == "url" and prop.get("url"):
            found.append(prop["url"])
        elif kind in ("title", "rich_text"):
            for chunk in prop.get(kind) or []:
                text = (chunk.get("plain_text") or "").strip()
                if text:
                    found.append(text)
    return found


def _named(page, name):
    """Text of one property by name, whichever text-like type it is."""
    for key, prop in (page.get("properties") or {}).items():
        if key.strip().lower() != name:
            continue
        kind = prop.get("type")
        if kind in ("title", "rich_text"):
            return "".join(c.get("plain_text") or "" for c in prop.get(kind) or [])
        if kind == "select":
            return (prop.get("select") or {}).get("name") or ""
    return ""


def _role_key(company, title):
    """The tracker may hold no link at all, so company and role also match."""
    company, title = seen_store._norm(company), seen_store._norm(title)
    return f"role:{company}|{title}" if company and title else ""


# Boards that keep the job id in the query string. Dropping the query there
# leaves one address shared by every job on the site.
_ID_PARAMS = ("jk", "gh_jid", "jl", "jobid", "job_id")


def _url_key(url):
    parts = urlsplit(url.strip().lower())
    kept = [(k, v) for k, v in parse_qsl(parts.query) if k in _ID_PARAMS]
    if not parts.path.strip("/") and not kept:
        return ""
    base = f"{parts.scheme}://{parts.netloc}{parts.path.rstrip('/')}"
    if re.search(r"/viewjob$", base) and not kept:
        return ""
    return base + ("?" + urlencode(kept) if kept else "")


def applied_keys(timeout=30):
    """Return a set of identifiers for roles already in the tracker.

    Matches on both the job URL and any long numeric id inside it, since the
    URL stored by hand rarely matches the scraped one character for character.
    """
    global status, row_count
    row_count = 0
    if not enabled():
        status = "off"
        return set()

    keys = set()
    try:
        rows = _rows(timeout)
        row_count = len(rows)
        for page in rows:
            keys.add(_role_key(_named(page, "company"), _named(page, "role")))
            for value in _values(page):
                if not value.lower().startswith("http"):
                    continue
                keys.add(_url_key(value))
                m = _ID.search(value)
                if m:
                    keys.add(m.group(1))
        keys.discard("")
    except _NotionFailure as exc:
        # Detail is HTTP code + Notion error code only, built in _data;
        # never the message, which can include ids and urls.
        row_count = 0
        log.warning("notion lookup failed, not filtering: %s", exc.detail)
        status = f"failed ({exc.detail})"
        return set()
    except Exception as exc:
        # The type only: Actions logs on a public repo are public, and the
        # message includes the database id.
        row_count = 0
        log.warning("notion lookup failed, not filtering: %s", type(exc).__name__)
        status = f"failed ({type(exc).__name__})"
        return set()
    status = "ok"

    log.info("notion tracker: %d identifiers", len(keys))
    return keys


def already_applied(job, keys):
    if not keys:
        return False
    if _role_key(job.get("company"), job.get("title")) in keys:
        return True
    for field in ("job_url", "apply_url"):
        if job.get(field) and _url_key(str(job[field])) in keys:
            return True
    # JobSpy prefixes LinkedIn ids ("li-4012345678").
    m = _ID.fullmatch(re.sub(r"^li-", "", str(job.get("id") or "")))
    return bool(m) and m.group(1) in keys
