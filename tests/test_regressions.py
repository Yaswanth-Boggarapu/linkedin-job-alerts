"""One test per bug found in the 31 December audit."""

import json
from datetime import datetime, timedelta, timezone

import pytest
import requests

import ats_source
import config
import enrich
import filters
import firecrawl_source
import main
import notify
import notion_source
import profile_source
import scan
import seen_store


@pytest.fixture(autouse=True)
def gaps(monkeypatch):
    monkeypatch.setattr(profile_source, "_cache", {
        **profile_source.EMPTY,
        "gaps": {"Teradata": "teradata", "Vertica": "vertica"}})


class Resp:
    def __init__(self, data=None, status=200, text=""):
        self.data, self.status_code, self.text = data, status, text

    def json(self):
        return self.data

    def raise_for_status(self):
        pass


def row(**kw):
    return {"site": "indeed", "id": "in-1", "title": "AI Engineer",
            "company": "Acme", "location": "Dublin, Ireland",
            "job_url": "https://ie.indeed.com/viewjob?jk=1",
            "description": "", **kw}


@pytest.fixture
def pipeline(monkeypatch, tmp_path):
    """collect() with every network source stubbed out."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(scan.time, "sleep", lambda s: None)
    monkeypatch.setattr(config, "ROLES", ["ai engineer"])
    monkeypatch.setattr(config, "SITES", ["indeed"])
    monkeypatch.setattr(config, "FIRECRAWL_GLASSDOOR", [])
    monkeypatch.setattr(scan.gradireland, "fetch", lambda k: [])
    monkeypatch.setattr(ats_source, "fetch", lambda: ([], [], {}))
    monkeypatch.setattr(enrich.requests, "get", lambda *a, **k: Resp(status=403))
    return monkeypatch


def test_every_role_runs_every_time(monkeypatch):
    monkeypatch.delenv("SCAN_ROLES", raising=False)
    assert config.roles_for_run() == config.ROLES
    assert len(set(config.ROLES)) == 14
    monkeypatch.setenv("SCAN_ROLES", "ai engineer, data analyst")
    assert config.roles_for_run() == ["ai engineer", "data analyst"]


def test_window_reaches_back_to_last_run(tmp_path):
    now = datetime(2026, 12, 31, 12, tzinfo=timezone.utc)
    log = tmp_path / "last-run.json"
    for gap, want in ((10, 26), (40, 42), (500, 72)):
        log.write_text(json.dumps({"at": (now - timedelta(hours=gap)).isoformat()}))
        assert scan.hours_old(log, now) == want
    assert scan.hours_old(tmp_path / "none.json", now) == 26


def test_score_and_gaps_survive_enrichment(pipeline):
    text = "Teradata essential, expert Vertica required, 4 years experience"
    pipeline.setattr(scan, "_one", lambda *a: [row(description=text)])
    jobs, _, _ = scan.collect()
    before = jobs[0]["priority_estimate"]
    kept, _ = enrich.enrich(jobs)
    assert kept[0]["priority_estimate"] == before < 6
    assert len(kept[0]["core_gaps"]) == 2
    assert "description" not in kept[0]


def test_blocked_query_is_reported(pipeline):
    def blocked(*a):
        scan.logging.getLogger("jobspy.linkedin").error("429")
        return [row()]
    pipeline.setattr(scan, "_one", blocked)
    _, failures, _ = scan.collect()
    assert failures == ["indeed/ai engineer: blocked after 1 rows"]


def test_official_copy_wins(pipeline):
    pipeline.setattr(scan, "_one", lambda *a: [row()])
    pipeline.setattr(ats_source, "fetch", lambda: (
        [row(site="ats:greenhouse", id="9", location="Dublin")], [], {}))
    jobs, _, _ = scan.collect()
    fresh, _ = seen_store.filter_new(jobs, {"jobs": {}, "content": {}})
    assert [j["site"] for j in fresh] == ["ats:greenhouse"]


@pytest.mark.parametrize("text, years", [
    ("3-5 years experience", 3),
    ("3 to 5 years of experience", 3),
    ("3\u20135 years of experience", 3),
    ("three to five years of experience", 3),
    ("3 years\u2019 experience", 3),
    ("minimum of 5 years", 5),
    ("experience: 6+ years", 6),
    ("With over 20 years of experience, our firm leads.", None),
    ("We have 10 years of experience in energy.", None),
    ("With over 12 years of experience, our team delivers.", None),
    ("We are looking for someone with 6 years of experience.", 6),
    ("You must have 5 years of experience.", 5),
])
def test_required_years(text, years):
    assert filters.required_years(text) == years


@pytest.mark.parametrize("text, only", [
    ("Must be currently enrolled in a degree.", True),
    ("Students currently enrolled or recent graduates of an MSc.", False),
    ("Penultimate year, final year or graduate applicants.", False),
    ("Currently enrolled in an undergraduate degree.", True),
])
def test_student_only(text, only):
    assert filters.student_only(text) is only


@pytest.mark.parametrize("place, ireland", [
    ("Dublin, Ireland", True), ("County Cork", True), ("Dublin; London", True),
    ("London, United Kingdom; Dublin, Ireland", True), ("Remote - Ireland", True),
    ("Belfast, Northern Ireland", False), ("Dublin, OH, United States", False),
    ("Dublin, CA", False), ("Dublin, California", False),
    ("Remote, Northern Ireland", False),
])
def test_location(place, ireland):
    assert filters.location_is_ireland(place) is ireland
    assert filters.location_clearly_not_ireland(place) is not ireland


def test_sr_is_senior():
    assert scan._excluded("Sr. Data Engineer")


def test_ashby_documented_fields():
    [job] = ats_source.normalise_ashby({"jobs": [{
        "id": "1", "title": "Data Engineer", "location": "London",
        "secondaryLocations": [{"location": "Dublin"}],
        "isRemote": True, "workplaceType": "Hybrid"}]}, "X")
    assert job["location"] == "London; Dublin"


def test_unconfirmed_boards_are_skipped():
    entry = {"ats": "ashby", "slug": "adapt", "company": "ADAPT Centre", "url": "u"}
    assert ats_source.fetch([entry], get=None) == ([], [], {})


def test_smartrecruiters_pages_and_descriptions():
    def get(url, **kw):
        if "offset=0" in url:
            return Resp({"totalFound": 101, "content": [
                {"id": str(n), "name": "Chef"} for n in range(100)]})
        if "offset=100" in url:
            return Resp({"totalFound": 101, "content": [
                {"id": "x", "name": "Data Engineer",
                 "location": {"city": "Tralee", "country": "ie"}}]})
        return Resp({"id": "x", "name": "Data Engineer", "jobAd": {
            "sections": {"jobDescription": {"text": "SQL"}}}})
    jobs, failures, counts = ats_source.fetch(
        [{"ats": "smartrecruiters", "slug": "v", "company": "V", "url": "https://a/p"}],
        pause=0, get=get)
    assert not failures and counts == {"ats:smartrecruiters": 1}
    assert jobs[0]["description"] == "SQL"


def tracker(monkeypatch, **props):
    page = {"properties": {
        "Company": {"type": "title", "title": [{"plain_text": props["company"]}]},
        "Role": {"type": "rich_text", "rich_text": [{"plain_text": props["role"]}]},
        "Link": {"type": "url", "url": props.get("url")}}}
    monkeypatch.setattr(notion_source, "TOKEN", "t")
    monkeypatch.setattr(notion_source, "DB", "d")
    monkeypatch.setattr(notion_source, "_rows", lambda timeout: [page])
    return notion_source.applied_keys()


def test_tracker_row_without_a_link_matches(monkeypatch):
    keys = tracker(monkeypatch, company="Acme Ltd", role="AI Engineer")
    assert notion_source.already_applied(row(), keys)
    assert not notion_source.already_applied(row(title="Data Analyst"), keys)


def test_one_indeed_link_does_not_hide_all_of_indeed(monkeypatch):
    keys = tracker(monkeypatch, company="Other", role="Other",
                   url="https://ie.indeed.com/viewjob?jk=abc&from=x")
    assert not notion_source.already_applied(row(), keys)
    assert notion_source.already_applied(
        row(job_url="https://ie.indeed.com/viewjob?jk=abc"), keys)


def test_prefixed_linkedin_id_matches(monkeypatch):
    keys = tracker(monkeypatch, company="O", role="O",
                   url="https://ie.linkedin.com/jobs/view/ai-at-x-4012345678?trk=1")
    assert notion_source.already_applied(row(
        id="li-4012345678", job_url="https://www.linkedin.com/jobs/view/4012345678"), keys)


def test_whatsapp_outage_does_not_stop_the_email(pipeline):
    sent = []

    def down(*a, **k):
        raise requests.ConnectionError()
    for name in ("WA_TOKEN", "WA_PHONE_ID", "WA_TO"):
        pipeline.setattr(config, name, "x")
    pipeline.setattr(notify.requests, "post", down)
    pipeline.setattr(notify, "send_email", lambda *a: sent.append(a))
    pipeline.setattr(scan, "_one", lambda *a: [row()])
    assert main.run() == 0
    assert len(sent) == 1 and sent[0][2] is False


def test_digest_has_health_table_and_escapes_scraped_text():
    html = notify._html(
        [row(title="<img src=x>", job_url="javascript:alert(1)")],
        ["linkedin/ai engineer: blocked after 10 rows"], False,
        {"linkedin": 10, "indeed": 3, "_notion": "ok", "_dropped": {}})
    assert "Sources this run" in html and "partial" in html
    assert "(Notion): ok" in html
    assert "<img" not in html and "javascript:" not in html


def test_bad_profile_never_stops_a_run(monkeypatch):
    monkeypatch.setattr(profile_source, "_cache", None)
    monkeypatch.setenv("SCANNER_PROFILE", "{broken")
    assert profile_source.load() == profile_source.EMPTY


def test_workflow_passes_the_secrets():
    text = open(config.__file__.replace("config.py", ".github/workflows/daily.yml")).read()
    for name in ("NOTION_TOKEN", "NOTION_DB", "SCANNER_PROFILE"):
        assert f"secrets.{name}" in text


def test_empty_glassdoor_page_is_a_failure(pipeline):
    pipeline.setattr(scan, "_one", lambda *a: [])
    pipeline.setattr(config, "FIRECRAWL_GLASSDOOR", ["data"])
    pipeline.setattr(firecrawl_source, "_scrape", lambda url: "Just a moment...")
    _, failures, fetched = scan.collect()
    assert failures == ["glassdoor/data: no listings (16 chars, 0 job links)"]
    assert fetched["glassdoor"] == 0
    table = notify._sources_table([], {"glassdoor": 0}, failures)
    assert "failed" in table and "no results" not in table


def test_one_empty_glassdoor_page_keeps_the_others(pipeline):
    good = ("[Data Analyst](https://www.glassdoor.ie/job-listing/x.htm?jl=1)"
            "\n\nDublin\n")
    pipeline.setattr(scan, "_one", lambda *a: [])
    pipeline.setattr(config, "FIRECRAWL_GLASSDOOR", ["data", "analytics"])
    pipeline.setattr(firecrawl_source, "_scrape",
                     lambda url: good if "ireland-data-" in url else "")
    jobs, failures, fetched = scan.collect()
    assert fetched["glassdoor"] == len(jobs) == 1
    assert len(failures) == 1


def test_linkedin_gets_one_page_and_longer_gaps(pipeline):
    wanted, waits = {}, []
    pipeline.setattr(scan, "scrape_jobs", lambda **kw: wanted.update(
        {kw["site_name"][0]: kw["results_wanted"]}))
    pipeline.setattr(config, "SITES", ["linkedin", "indeed"])
    pipeline.setattr(scan.time, "sleep", waits.append)
    scan.collect()
    assert wanted == {"linkedin": 10, "indeed": 40}
    assert waits == [20, 4]
