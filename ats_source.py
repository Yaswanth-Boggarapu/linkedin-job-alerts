"""Direct ATS board source.

discover.py already found which public board API each target company
uses (ats-map.json), but nothing polled them. These endpoints are the
same JSON the companies' own careers pages call: official, free, no
rate-limit games, and roles appear here before aggregators repost them
(often after they have already closed). Each board is fetched in turn
with a small delay; a failing board is logged and skipped, never fatal.
"""

import html
import json
import logging
import os
import re
import time
from datetime import datetime, timezone

import requests

import config
import filters

log = logging.getLogger(__name__)

UA = {"user-agent": "Mozilla/5.0", "accept": "application/json"}
_TAGS = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def _text(raw):
    """HTML or plain text to collapsed plain text, capped for filters."""
    if not raw:
        return ""
    return _WS.sub(" ", _TAGS.sub(" ", html.unescape(str(raw)))).strip()[:8000]


def _date(value):
    """Normalise assorted date values to YYYY-MM-DD or empty string."""
    if value in (None, ""):
        return ""
    if isinstance(value, (int, float)):
        # Lever createdAt is epoch milliseconds.
        ts = value / 1000 if value > 1e11 else value
        return datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat()
    return str(value)[:10]


def _relevant(title):
    """Title matches a configured keyword, word-bounded where possible."""
    title = (title or "").lower()
    for kw in config.ATS_TITLE_KEYWORDS:
        kw = kw.strip().lower()
        if kw and re.search(r"\b" + re.escape(kw), title):
            return True
    return False


def _job(provider, company, **kw):
    job = {"site": f"ats:{provider}", "company": company}
    job.update(kw)
    job["id"] = str(job.get("id") or job.get("job_url") or "")
    job["date_posted"] = _date(job.get("date_posted"))
    return job


# --- Per-provider normalisers: raw payload -> shared job dicts -----------
# Kept pure (no network) so they are unit-testable with fixtures.

def normalise_greenhouse(payload, company):
    out = []
    for j in payload.get("jobs") or []:
        out.append(_job(
            "greenhouse", company,
            id=j.get("id"), title=j.get("title"),
            location=(j.get("location") or {}).get("name"),
            job_url=j.get("absolute_url"),
            date_posted=j.get("updated_at") or j.get("created_at"),
            description=_text(j.get("content")),
        ))
    return out


def normalise_ashby(payload, company):
    out = []
    for j in payload.get("jobs") or []:
        locations = [j.get("location") or j.get("locationName") or ""]
        for extra in j.get("secondaryLocations") or []:
            if isinstance(extra, dict):
                locations.append(extra.get("location")
                                 or extra.get("locationName") or "")
            else:
                locations.append(str(extra))
        # isRemote is also true for hybrid roles, so workplaceType wins.
        workplace = (j.get("workplaceType") or "").lower()
        if workplace == "remote" or (not workplace and j.get("isRemote")):
            locations.append("Remote")
        out.append(_job(
            "ashby", company,
            id=j.get("id"), title=j.get("title"),
            location="; ".join(x for x in locations if x),
            job_url=j.get("jobUrl") or j.get("applyUrl"),
            date_posted=j.get("publishedAt") or j.get("createdAt"),
            description=_text(j.get("descriptionHtml")
                              or j.get("descriptionPlain")),
        ))
    return out


# SmartRecruiters sends ISO codes, which the location filter cannot read.
_COUNTRIES = {"ie": "Ireland", "gb": "United Kingdom", "us": "United States"}


def normalise_smartrecruiters(payload, company, slug=""):
    out = []
    for j in payload.get("content") or []:
        loc = j.get("location") or {}
        country = str(loc.get("country") or "")
        country = _COUNTRIES.get(country.lower(), country)
        parts = [loc.get("city"), loc.get("region"), country]
        location = ", ".join(p for p in parts if p)
        if loc.get("remote"):
            location = (location + " Remote").strip()
        sections = ((j.get("jobAd") or {}).get("sections") or {})
        desc = " ".join(_text((sections.get(k) or {}).get("text"))
                        for k in ("jobDescription", "qualifications"))
        jid = j.get("id") or j.get("uuid")
        out.append(_job(
            "smartrecruiters", company,
            id=jid, title=j.get("name"),
            location=location,
            job_url=(f"https://jobs.smartrecruiters.com/{slug}/{jid}"
                     if slug and jid else j.get("ref")),
            date_posted=j.get("releasedDate") or j.get("createdOn"),
            description=desc.strip(),
        ))
    return out


def normalise_recruitee(payload, company):
    out = []
    for j in payload.get("offers") or []:
        location = j.get("location") or ", ".join(
            p for p in (j.get("city"), j.get("country")) if p)
        if j.get("remote"):
            location = (str(location) + " Remote").strip()
        out.append(_job(
            "recruitee", company,
            id=j.get("id"), title=j.get("title"),
            location=location,
            job_url=j.get("careers_url") or j.get("careers_apply_url"),
            date_posted=j.get("published_at") or j.get("created_at"),
            description=_text(j.get("description")),
        ))
    return out


def normalise_lever(payload, company):
    out = []
    for j in payload if isinstance(payload, list) else []:
        cats = j.get("categories") or {}
        out.append(_job(
            "lever", company,
            id=j.get("id"), title=j.get("text"),
            location=cats.get("location"),
            job_url=j.get("hostedUrl") or j.get("applyUrl"),
            date_posted=j.get("createdAt"),
            description=_text(j.get("descriptionPlain") or j.get("description")),
        ))
    return out


def normalise_workable(payload, company):
    out = []
    for j in payload.get("jobs") or []:
        loc = j.get("location") or {}
        if isinstance(loc, dict):
            location = ", ".join(p for p in (loc.get("city"),
                                             loc.get("country")) if p)
            if loc.get("telecommuting"):
                location = (location + " Remote").strip()
        else:
            location = str(loc)
        out.append(_job(
            "workable", company,
            id=j.get("id") or j.get("shortcode"), title=j.get("title"),
            location=location,
            job_url=j.get("url") or j.get("application_url"),
            date_posted=j.get("published_on") or j.get("created_at"),
            description=_text(j.get("description")),
        ))
    return out


NORMALISERS = {
    "greenhouse": normalise_greenhouse,
    "ashby": normalise_ashby,
    "smartrecruiters": normalise_smartrecruiters,
    "recruitee": normalise_recruitee,
    "lever": normalise_lever,
    "workable": normalise_workable,
}


def _board_url(entry):
    """Entry URL from the map, with content where the API needs asking.

    Greenhouse only returns descriptions with ?content=true; without it
    the hard filters and deadline parser have nothing to read.
    """
    url = entry.get("url") or ""
    if entry.get("ats") == "greenhouse" and "content=true" not in url:
        url += ("&" if "?" in url else "?") + "content=true"
    return url


def load_map(path=None):
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "ats-map.json")
    with open(path) as fh:
        return json.load(fh)


def _smartrecruiters(entry, get, timeout, page=100, max_pages=10):
    """Every page of postings: the API returns at most 100 at a time."""
    rows, base = [], entry["url"].split("?")[0]
    for n in range(max_pages):
        resp = get(f"{base}?limit={page}&offset={n * page}",
                   headers=UA, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        batch = data.get("content") or []
        rows += batch
        if len(batch) < page or len(rows) >= (data.get("totalFound") or 0):
            break
    return {"content": rows}


def _fill_smartrecruiters(jobs, entry, get, timeout, pause):
    """The list has no description; only the posting's own endpoint does."""
    base = entry["url"].split("?")[0]
    for job in jobs:
        if job.get("description"):
            continue
        try:
            resp = get(f"{base}/{job['id']}", headers=UA, timeout=timeout)
            resp.raise_for_status()
            [full] = normalise_smartrecruiters({"content": [resp.json()]}, "")
            job["description"] = full["description"]
        except Exception as exc:
            log.debug("no description for %s: %s", job.get("job_url"), exc)
        time.sleep(pause)


def fetch(entries=None, timeout=20, pause=0.5, get=None):
    """Poll every mapped board. Returns (jobs, failures, counts).

    Jobs are already filtered to relevant titles in Ireland or
    remote-including-Ireland/EU: global boards list hundreds of roles
    and the digest only ever wants the Irish slice. Counts are the
    kept-per-provider numbers for the run log; raw board sizes are
    logged per company.
    """
    get = get or requests.get
    entries = load_map() if entries is None else entries
    jobs, failures, counts = [], [], {}
    for entry in entries:
        provider = entry.get("ats")
        company = entry.get("company") or entry.get("slug") or "?"
        label = f"ats:{provider}/{entry.get('slug')}"
        if f"{provider}:{entry.get('slug')}" in config.ATS_SKIP:
            log.info("%s skipped, not confirmed as %s", label, company)
            continue
        normalise = NORMALISERS.get(provider)
        if normalise is None:
            failures.append(f"{label}: UnsupportedProvider")
            continue
        try:
            if provider == "smartrecruiters":
                found = normalise(_smartrecruiters(entry, get, timeout),
                                  company, slug=entry.get("slug") or "")
            else:
                resp = get(_board_url(entry), headers=UA, timeout=timeout)
                resp.raise_for_status()
                found = normalise(resp.json(), company)
            kept = [j for j in found
                    if _relevant(j.get("title"))
                    and filters.location_is_ireland(j.get("location"))]
            if provider == "smartrecruiters":
                _fill_smartrecruiters(kept, entry, get, timeout, pause)
            jobs.extend(kept)
            key = f"ats:{provider}"
            counts[key] = counts.get(key, 0) + len(kept)
            log.info("%s -> %d raw, %d Ireland/relevant",
                     label, len(found), len(kept))
        except Exception as exc:
            failures.append(f"{label}: {type(exc).__name__}")
            log.warning("%s failed: %s", label, exc)
        time.sleep(pause)
    return jobs, failures, counts
