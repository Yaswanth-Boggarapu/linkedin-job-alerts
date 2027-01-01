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
from urllib.parse import parse_qsl, urlencode, urlsplit

import requests

import seen_store

log = logging.getLogger(__name__)

TOKEN = os.environ.get("NOTION_TOKEN", "")
DB = os.environ.get("NOTION_DB", "")
API = "https://api.notion.com/v1"
VERSION = "2022-06-28"

# "off", "ok" or "failed (...)", shown in the digest and last-run.json.
status = "off"

_ID = re.compile(r"(\d{6,})")


def enabled():
    return bool(TOKEN and DB)


def _rows(timeout):
    """Every page in the tracker database, following pagination."""
    out, cursor = [], None
    headers = {"Authorization": f"Bearer {TOKEN}",
               "Notion-Version": VERSION,
               "Content-Type": "application/json"}
    while True:
        body = {"page_size": 100}
        if cursor:
            body["start_cursor"] = cursor
        resp = requests.post(f"{API}/databases/{DB}/query",
                             headers=headers, json=body, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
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
    global status
    if not enabled():
        status = "off"
        return set()

    keys = set()
    try:
        for page in _rows(timeout):
            keys.add(_role_key(_named(page, "company"), _named(page, "role")))
            for value in _values(page):
                if not value.lower().startswith("http"):
                    continue
                keys.add(_url_key(value))
                m = _ID.search(value)
                if m:
                    keys.add(m.group(1))
        keys.discard("")
    except Exception as exc:
        # The type only: Actions logs on a public repo are public, and the
        # message includes the database id.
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
