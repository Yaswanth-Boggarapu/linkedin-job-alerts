import ats_source


def test_greenhouse_normalisation():
    payload = {"jobs": [{
        "id": 123, "title": "Data Engineer",
        "location": {"name": "Dublin, Ireland"},
        "absolute_url": "https://boards.greenhouse.io/x/jobs/123",
        "updated_at": "2026-12-15T10:00:00-05:00",
        "content": "&lt;p&gt;Build &lt;b&gt;pipelines&lt;/b&gt; in Python.&lt;/p&gt;",
    }]}
    [job] = ats_source.normalise_greenhouse(payload, "Acme")
    assert job["site"] == "ats:greenhouse"
    assert job["id"] == "123"
    assert job["company"] == "Acme"
    assert job["location"] == "Dublin, Ireland"
    assert job["date_posted"] == "2026-12-15"
    assert "pipelines" in job["description"]


def test_ashby_normalisation_with_secondary_and_remote():
    payload = {"jobs": [{
        "id": "a1", "title": "AI Engineer", "locationName": "Dublin",
        "secondaryLocations": [{"locationName": "Cork"}],
        "isRemote": True, "jobUrl": "https://jobs.ashbyhq.com/x/a1",
        "publishedAt": "2026-12-10T09:00:00Z",
        "descriptionHtml": "<p>Agents &amp; RAG</p>",
    }]}
    [job] = ats_source.normalise_ashby(payload, "Acme")
    assert job["site"] == "ats:ashby"
    assert "Dublin" in job["location"] and "Cork" in job["location"]
    assert "Remote" in job["location"]
    assert job["description"] == "Agents & RAG"


def test_smartrecruiters_normalisation():
    payload = {"content": [{
        "id": "7440001", "name": "Data Engineering Associate",
        "location": {"city": "Dublin", "country": "ie", "remote": False},
        "releasedDate": "2026-12-08T00:00:00.000Z",
        "jobAd": {"sections": {
            "jobDescription": {"text": "<p>SQL and Python</p>"},
            "qualifications": {"text": "<p>2 years experience</p>"},
        }},
    }]}
    [job] = ats_source.normalise_smartrecruiters(payload, "Acme", slug="acme")
    assert job["title"] == "Data Engineering Associate"
    assert job["location"] == "Dublin, Ireland"
    assert job["job_url"] == "https://jobs.smartrecruiters.com/acme/7440001"
    assert "SQL and Python" in job["description"]


def test_recruitee_normalisation():
    payload = {"offers": [{
        "id": 9, "title": "Analytics Engineer", "city": "Galway",
        "country": "Ireland", "remote": True,
        "careers_url": "https://acme.recruitee.com/o/analytics-engineer",
        "published_at": "2026-12-12T00:00:00Z",
        "description": "<p>dbt and SQL</p>",
    }]}
    [job] = ats_source.normalise_recruitee(payload, "Acme")
    assert job["location"] == "Galway, Ireland Remote"
    assert job["date_posted"] == "2026-12-12"


def test_lever_and_workable_normalisation():
    [job] = ats_source.normalise_lever([{
        "id": "l1", "text": "ML Engineer",
        "categories": {"location": "Dublin, Ireland"},
        "hostedUrl": "https://jobs.lever.co/acme/l1",
        "createdAt": 1765400000000, "descriptionPlain": "LLM apps",
    }], "Acme")
    assert job["site"] == "ats:lever"
    assert job["date_posted"].startswith("2025-12")
    [job] = ats_source.normalise_workable({"jobs": [{
        "id": "w1", "title": "Data Analyst",
        "location": {"city": "Cork", "country": "Ireland"},
        "url": "https://apply.workable.com/acme/j/w1",
        "published_on": "2026-12-01", "description": "<p>Reports</p>",
    }]}, "Acme")
    assert job["location"] == "Cork, Ireland"


def test_fetch_filters_to_ireland_relevant_titles():
    payload = {"jobs": [
        {"id": 1, "title": "Data Engineer",
         "location": {"name": "Dublin, Ireland"},
         "absolute_url": "https://example.com/1"},
        {"id": 2, "title": "Data Engineer",
         "location": {"name": "New York, United States"},
         "absolute_url": "https://example.com/2"},
        {"id": 3, "title": "Account Executive",
         "location": {"name": "Dublin, Ireland"},
         "absolute_url": "https://example.com/3"},
        {"id": 4, "title": "AI Engineer",
         "location": {"name": "Remote - EU"},
         "absolute_url": "https://example.com/4"},
    ]}

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return payload

    entries = [{"ats": "greenhouse", "company": "Acme", "slug": "acme",
                "url": "https://boards-api.greenhouse.io/v1/boards/acme/jobs"}]
    jobs, failures, counts = ats_source.fetch(
        entries=entries, pause=0, get=lambda *a, **k: Resp())
    assert [j["id"] for j in jobs] == ["1", "4"]
    assert failures == []
    assert counts == {"ats:greenhouse": 2}


def test_fetch_failure_is_logged_not_fatal():
    def boom(*a, **k):
        raise ConnectionError("down")

    entries = [{"ats": "ashby", "company": "Acme", "slug": "acme",
                "url": "https://api.ashbyhq.com/posting-api/job-board/acme"}]
    jobs, failures, counts = ats_source.fetch(entries=entries, pause=0, get=boom)
    assert jobs == [] and counts == {}
    assert failures == ["ats:ashby/acme: ConnectionError"]
