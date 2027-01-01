import pytest

import conversion
import notify
import profile_source


@pytest.fixture(autouse=True)
def sample_profile(monkeypatch):
    monkeypatch.setattr(profile_source, "_cache", {
        "strengths": {"python": r"\bpython\b", "sql": r"\bsql\b",
                      "llm": r"\bllms?\b", "rag": r"\brag\b",
                      "gcp": r"google cloud", "dbt": r"\bdbt\b"},
        "gaps": {"Teradata": r"\bteradata\b",
                 "Vertica": r"\bvertica\b",
                 "Qlik": r"\bqlik\b"},
        "contractor_note": "check payroll",
        "drop_permanent_rights_roles": False})


def job(title="Applied AI Engineer", company="Example", site="linkedin",
        description="", **extra):
    return {"title": title, "company": company, "site": site,
            "location": "Dublin, Ireland", "description": description,
            "job_url": "https://example.com/job", **extra}


def test_ai_role_with_claimable_stack_is_priority():
    j = conversion.assess(job(
        description="Build LLM and RAG systems in Python with SQL on "
                    "Google Cloud. 2+ years of experience. Permanent role.",
    ), targets=set())
    assert j["role_family"] == "ai_ml"
    assert j["priority_estimate"] >= 7.0
    assert j["priority_band"] == "7+ priority"
    assert j["priority_action"] == "verify, tailor, triple-touch"
    assert j["years_required"] == 2
    assert j["employment_model"] == "Permanent"


def test_essential_core_gaps_pull_data_role_to_warm_only_or_below():
    j = conversion.assess(job(
        title="Data Engineer",
        description="Expert Teradata and Vertica experience is "
                    "essential. Strong Qlik required.",
    ), targets=set())
    gaps = {g["name"]: g["essential"] for g in j["core_gaps"]}
    assert gaps == {"Teradata": True, "Vertica": True,
                    "Qlik": True}
    assert j["priority_estimate"] < 6.5
    assert j["priority_band"] in ("6.0-6.4 warm only", "under 6 skip")


def test_gap_mention_is_flagged_not_treated_as_essential():
    j = conversion.assess(job(
        title="Data Engineer",
        description="Python and SQL pipelines on Google Cloud with dbt. "
                    "You will work alongside a Vertica team.",
    ), targets=set())
    assert j["core_gaps"] == [{"name": "Vertica", "essential": False}]
    assert j["priority_estimate"] >= 6.5


def test_three_years_is_negotiable_not_penalised():
    base = job(description="Python LLM role. Permanent.")
    three = job(description="Python LLM role. 3+ years of experience. "
                            "Permanent.")
    conversion.assess(base, targets=set())
    conversion.assess(three, targets=set())
    assert three["years_required"] == 3
    assert three["priority_estimate"] == base["priority_estimate"]
    assert "years:3 negotiable" in three["priority_reasons"]


def test_contractor_model_carries_the_private_note():
    j = conversion.assess(job(
        description="Day rate contract, outside IR35, own limited "
                    "company required.",
    ), targets=set())
    assert j["employment_model"] == "Contractor Own Company"
    assert any("check payroll" in r for r in j["priority_reasons"])


def test_contract_paye_and_unknown_contract_distinguished():
    paye = conversion.assess(job(
        description="6 month contract, PAYE payroll."), targets=set())
    unknown = conversion.assess(job(
        description="6 month contract role, day rate."), targets=set())
    assert paye["employment_model"] == "Contract PAYE"
    assert unknown["employment_model"] == "Contract Unknown"
    assert paye["priority_estimate"] > unknown["priority_estimate"]


def test_graduate_roles_score_by_field():
    ai = conversion.assess(job(title="Graduate Applied AI Engineer"), targets=set())
    plain = conversion.assess(job(title="Applied AI Engineer"), targets=set())
    assert ai["role_family"] == "ai_ml"
    assert ai["priority_estimate"] > plain["priority_estimate"]


def test_general_graduate_and_student_are_backup_bands():
    grad = conversion.assess(job(title="Graduate Programme 2027"),
                             targets=set())
    intern = conversion.assess(job(title="Data Intern"), targets=set())
    assert grad["role_family"] == "graduate"
    assert grad["priority_band"] == "6.0-6.4 warm only"
    assert intern["role_family"] == "student"
    assert intern["priority_band"] == "under 6 skip"


def test_target_company_and_official_source_boost():
    plain = conversion.assess(job(), targets=set())
    boosted = conversion.assess(
        job(company="Stripe Ireland", site="ats:greenhouse"),
        targets={"stripe"})
    assert boosted["target_company"] is True
    assert boosted["source_quality"] == "official"
    assert boosted["priority_estimate"] > plain["priority_estimate"]


def test_band_boundaries_match_january_rules():
    assert conversion.band_for(7.0)[0] == "7+ priority"
    assert conversion.band_for(6.9)[0] == "6.5-6.9 review"
    assert conversion.band_for(6.5)[0] == "6.5-6.9 review"
    assert conversion.band_for(6.4)[0] == "6.0-6.4 warm only"
    assert conversion.band_for(6.0)[0] == "6.0-6.4 warm only"
    assert conversion.band_for(5.9)[0] == "under 6 skip"


def test_sort_urgent_then_band_then_estimate():
    warm = conversion.assess(job(title="Graduate Programme 2027"),
                             targets=set())
    priority = conversion.assess(job(
        description="Python LLM RAG, permanent."), targets=set())
    urgent_warm = dict(warm, urgent=True, company="Urgent Co")
    ordered = sorted([warm, priority, urgent_warm],
                     key=conversion.sort_key)
    assert ordered[0]["company"] == "Urgent Co"
    assert ordered[1]["priority_band"] == "7+ priority"
    assert ordered[2]["priority_band"] == "6.0-6.4 warm only"


def test_band_counts_always_sum_to_total():
    jobs = [conversion.assess(job(), targets=set()),
            conversion.assess(job(title="Data Intern"), targets=set())]
    counts = conversion.band_counts(jobs)
    assert sum(counts.values()) == 2
    assert counts["under 6 skip"] == 1


def test_digest_shows_estimate_band_and_gap_flags():
    j = conversion.assess(job(
        title="Data Engineer",
        description="Expert Vertica experience is essential. "
                    "Day rate contract.",
    ), targets=set())
    html = notify._html([j], [], False, {})
    plain = notify._plain([j])
    assert "January priority" in html
    assert j["priority_band"] in html
    assert "Vertica essential" in html
    assert "Estimate only" in html
    assert j["priority_band"] in plain
    assert "Vertica essential" in plain
