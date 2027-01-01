"""Run the configured queries through JobSpy and return a flat list of dicts.

Per-query failures are logged and skipped. Rate limiting is expected, not
exceptional: a run that only gets two of four boards is still a useful run.
"""

import json
import logging
import re
import time
from datetime import datetime, timezone

import pandas as pd
from jobspy import scrape_jobs

import ats_source
import config
import conversion
import experience
import filters
import firecrawl_source
import gradireland

log = logging.getLogger(__name__)

# JobSpy returns 34 fields; these are the ones measured as populated often
# enough to be worth carrying. Indeed fills most of them, LinkedIn almost
# none (its signals come from enrich.py instead).
KEEP = ["site", "id", "title", "company", "location", "job_url",
        "date_posted", "job_level", "description",
        "job_url_direct", "job_type", "company_rating",
        "company_num_employees",
        "min_amount", "max_amount", "currency"]


# Word-bounded on purpose. Plain substring matching made "lead" reject
# "Graduate Leadership Programme" and "staff" reject "Staffing Analyst",
# which was quietly discarding a third of everything fetched.
_EXCLUDE_RX = re.compile(
    r"\b(?:" + "|".join(re.escape(w.strip()) for w in config.TITLE_EXCLUDE) + r")\b",
    re.I,
)


def _excluded(title):
    return bool(_EXCLUDE_RX.search(title or ""))


def _one(site, role, location, hours=config.HOURS_OLD):
    kwargs = dict(
        site_name=[site],
        search_term=role,
        location=location,
        results_wanted=config.results_for(site),
        hours_old=hours,
        country_indeed=config.COUNTRY,
        linkedin_fetch_description=False,
        verbose=0,
    )
    # Google's scraper wants a natural-language query rather than a term
    # plus a location field.
    if site == "google":
        kwargs["google_search_term"] = f"{role} jobs in {location}"

    df = scrape_jobs(**kwargs)
    if df is None or df.empty:
        return []
    for col in KEEP:
        if col not in df.columns:
            df[col] = None
    df = df[KEEP].where(pd.notnull(df[KEEP]), None)
    return df.to_dict("records")


class _JobSpyErrors(logging.Handler):
    """JobSpy logs a block and returns what it has instead of raising, so a
    throttled LinkedIn query used to look like a quiet one."""

    def __init__(self):
        super().__init__(logging.ERROR)
        self.blocked = False

    def emit(self, record):
        self.blocked = True

    def __enter__(self):
        logging.getLogger("jobspy").addHandler(self)
        return self

    def __exit__(self, *exc):
        logging.getLogger("jobspy").removeHandler(self)


def hours_old(path="last-run.json", now=None):
    """Search window: back to the last run plus two hours, within limits.

    Actions can start hours late, and a fixed 26 hours then leaves a gap.
    """
    now = now or datetime.now(timezone.utc)
    try:
        with open(path) as fh:
            last = datetime.fromisoformat(json.load(fh)["at"])
        gap = (now - last).total_seconds() / 3600
    except (OSError, ValueError, KeyError, TypeError):
        gap = 0
    return int(min(config.MAX_HOURS_OLD, max(config.HOURS_OLD, gap + 2)))


def collect():
    jobs, failures = [], []
    fetched = {}          # site -> rows returned before dedupe
    hours = hours_old()

    # Employer boards go first. Dedupe keeps the first copy it sees, and the
    # official listing has the real apply link and the full description.
    if config.USE_ATS_BOARDS:
        try:
            found, ats_failures, ats_counts = ats_source.fetch()
            jobs.extend(found)
            fetched.update(ats_counts)
            failures.extend(ats_failures)
        except Exception as exc:
            failures.append(f"ats: {type(exc).__name__}")
            log.warning("ats boards failed: %s", exc)

    for site in config.SITES:
        for role in config.roles_for_run():
            for location in config.LOCATIONS:
                label = f"{site}/{role}"
                try:
                    with _JobSpyErrors() as warned:
                        found = _one(site, role, location, hours)
                    if warned.blocked:
                        failures.append(f"{label}: blocked after {len(found)} rows")
                    jobs.extend(found)
                    fetched[site] = fetched.get(site, 0) + len(found)
                    log.info("%s -> %d", label, len(found))
                except Exception as exc:
                    failures.append(f"{label}: {type(exc).__name__}")
                    log.warning("%s failed: %s", label, exc)
                time.sleep(config.delay_for(site))

    # gradireland is not a JobSpy board: it has its own public JSON API.
    if config.USE_GRADIRELAND:
        try:
            found = gradireland.fetch(config.GRADIRELAND_KEYWORDS)
            jobs.extend(found)
            fetched["gradireland"] = len(found)
            log.info("gradireland -> %d", len(found))
        except Exception as exc:
            failures.append(f"gradireland: {type(exc).__name__}")
            log.warning("gradireland failed: %s", exc)

    # Boards that block CI runners directly go via Firecrawl's proxy layer.
    for label, fn, keywords in (
        ("glassdoor", firecrawl_source.fetch_glassdoor, config.FIRECRAWL_GLASSDOOR),
        ("jobs.ie", firecrawl_source.fetch_jobs_ie, config.FIRECRAWL_JOBS_IE),
    ):
        for kw in keywords:
            try:
                found = fn(kw)
                jobs.extend(found)
                key = found[0]["site"] if found else label
                fetched[key] = fetched.get(key, 0) + len(found)
                log.info("%s/%s -> %d", label, kw, len(found))
            except firecrawl_source.NoListings as exc:
                fetched.setdefault(label, 0)
                failures.append(f"{label}/{kw}: {exc}")
                log.warning("%s/%s: %s", label, kw, exc)
            except Exception as exc:
                failures.append(f"{label}/{kw}: {type(exc).__name__}")
                log.warning("%s/%s failed: %s", label, kw, exc)
            time.sleep(2)

    kept, seen_in_run = [], set()
    # Two filters run before cross-run dedupe and used to be invisible:
    # the title exclusion list, and duplicates within a single run.
    dropped = {"by_title": 0, "dup_in_run": 0}
    for job in jobs:
        if _excluded(job.get("title")):
            dropped["by_title"] += 1
            continue
        key = f"{job.get('site')}:{job.get('id')}"
        if key in seen_in_run:
            dropped["dup_in_run"] += 1
            continue
        seen_in_run.add(key)

        # Normalise JobSpy's column names onto the shared signal names.
        if job.get("job_url_direct"):
            job["apply_url"] = job.pop("job_url_direct")
        else:
            job.pop("job_url_direct", None)
        if job.get("company_num_employees"):
            job["company_size"] = job.pop("company_num_employees")
        else:
            job.pop("company_num_employees", None)
        lo, hi = job.pop("min_amount", None), job.pop("max_amount", None)
        cur = job.pop("currency", None)
        if lo:
            job["salary"] = {"currency": cur, "lower": lo, "upper": hi}

        # Hard filters and deadlines read the description, so they run
        # before it is dropped. Roles enriched later are filtered again
        # in enrich.py once their descriptions arrive.
        filters.stamp_deadline(job)
        reason = filters.hard_filter(job)
        if reason:
            dropped[reason] = dropped.get(reason, 0) + 1
            continue

        rank, label = experience.classify(job)
        job["exp_rank"] = rank
        job["exp_label"] = label
        conversion.assess(job)
        job["date_posted"] = str(job.get("date_posted") or "")
        # The description stays: enrich.py re-scores from it, then drops it.
        job.pop("job_level", None)
        kept.append(job)

    fetched["_dropped"] = dropped
    log.info("fetched %d, kept %d (dropped %s), %d queries failed",
             sum(v for k, v in fetched.items() if not k.startswith("_")),
             len(kept), dropped, len(failures))
    return kept, failures, fetched
