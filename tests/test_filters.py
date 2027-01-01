from datetime import date

import filters
import profile_source


def job(title="Data Engineer", location="Dublin, Ireland", description="",
        **extra):
    return {"title": title, "location": location,
            "description": description, **extra}


# --- hard filters ---------------------------------------------------------

def test_five_plus_years_dropped():
    assert filters.hard_filter(job(
        description="You have 5+ years of experience building pipelines."
    )) == "experience_5plus"
    assert filters.hard_filter(job(
        description="Minimum of 7 years experience required."
    )) == "experience_5plus"


def test_two_plus_years_kept():
    assert filters.hard_filter(job(
        description="2+ years of experience with Python and SQL."
    )) is None
    # Smallest requirement decides: 2 years ML keeps it despite 5 overall.
    assert filters.hard_filter(job(
        description="5 years software experience, 2 years ML experience."
    )) is None
    assert filters.hard_filter(job(
        description="3-5 years of experience."
    )) is None


def test_years_not_about_experience_kept():
    assert filters.hard_filter(job(
        description="Founded 20 years ago, we are hiring."
    )) is None


def test_permanent_work_rights_dropped_only_when_asked(monkeypatch):
    text = "Applicants must hold a permanent right to work in Ireland."
    monkeypatch.setattr(profile_source, "_cache", dict(profile_source.EMPTY))
    assert filters.hard_filter(job(description=text)) is None
    monkeypatch.setattr(profile_source, "_cache", {
        **profile_source.EMPTY, "drop_permanent_rights_roles": True})
    assert filters.hard_filter(job(
        description="Applicants must hold a permanent right to work in Ireland."
    )) == "eligibility"
    assert filters.hard_filter(job(
        description="You must have the right to work for the duration of "
                    "the programme."
    )) == "eligibility"


def test_plain_work_rights_kept():
    assert filters.hard_filter(job(
        description="You must be legally authorised to work in Ireland. "
                    "No sponsorship is available."
    )) is None


def test_student_only_dropped():
    assert filters.hard_filter(job(
        title="Data Intern",
        description="You must be currently enrolled in a degree programme.",
    )) == "student_only"
    assert filters.hard_filter(job(
        title="Summer Analyst",
        description="Open to penultimate year students returning to study.",
    )) == "student_only"


def test_non_ireland_location_dropped():
    assert filters.hard_filter(job(
        location="Battaramulla, Sri Lanka")) == "location_not_ireland"
    assert filters.hard_filter(job(
        location="Manchester, United Kingdom")) == "location_not_ireland"


def test_ireland_and_remote_eu_kept():
    assert filters.hard_filter(job(location="Galway, Ireland")) is None
    assert filters.hard_filter(job(location="Remote - Ireland")) is None
    assert filters.hard_filter(job(location="Remote (EU)")) is None
    assert filters.hard_filter(job(location="")) is None  # unknown stays


def test_language_requirement_flagged_not_dropped():
    j = job(description="Fluent German required for client work.")
    assert filters.hard_filter(j) is None
    assert j["language_requirement"] == "German"
    j = job(description="Spanish speaking candidates preferred.")
    assert filters.hard_filter(j) is None
    assert j["language_requirement"] == "Spanish"


def test_apply_hard_filters_counts_reasons():
    jobs = [
        job(),
        job(location="London, England"),
        job(description="8+ years of experience."),
        job(description="8+ years of experience."),
    ]
    kept, dropped = filters.apply_hard_filters(jobs)
    assert len(kept) == 1
    assert dropped == {"location_not_ireland": 1, "experience_5plus": 2}


# --- deadlines ------------------------------------------------------------

TODAY = date(2026, 12, 16)


def test_deadline_long_format():
    assert filters.parse_deadline(
        "Closing date 16 December 2026.", today=TODAY) == date(2026, 12, 16)
    assert filters.parse_deadline(
        "Please apply by 3 Jan 2027.", today=TODAY) == date(2027, 1, 3)


def test_deadline_numeric_and_iso_formats():
    assert filters.parse_deadline(
        "Deadline: 31/01/2027", today=TODAY) == date(2027, 1, 31)
    assert filters.parse_deadline(
        "Applications close on 2027-01-31.", today=TODAY) == date(2027, 1, 31)
    assert filters.parse_deadline(
        "Application deadline January 31, 2027.", today=TODAY) == date(2027, 1, 31)


def test_deadline_needs_context():
    # A start date is not a closing date.
    assert filters.parse_deadline(
        "The role starts 11 January 2027.", today=TODAY) is None
    assert filters.parse_deadline("No dates here.", today=TODAY) is None


def test_stamp_deadline_urgency():
    j = job(description="Apply by 17 December 2026.")
    filters.stamp_deadline(j, today=TODAY)
    assert j["deadline"] == "2026-12-17"
    assert j["urgent"] is True

    j = job(description="Closing date 31 January 2027.")
    filters.stamp_deadline(j, today=TODAY)
    assert j["deadline"] == "2027-01-31"
    assert j["urgent"] is False

    j = job(description="No deadline mentioned.")
    filters.stamp_deadline(j, today=TODAY)
    assert "deadline" not in j


def test_stamp_deadline_normalises_epoch_deadline():
    # gradireland supplies epoch seconds; mixing int deadlines with ISO
    # strings crashed the sort in main.py on 2026-12-21.
    j = job(description="No deadline mentioned.", deadline=1798675200)
    filters.stamp_deadline(j, today=TODAY)
    assert j["deadline"] == "2026-12-31"
    assert j["urgent"] is False
    # Sortable alongside ISO and missing deadlines.
    rows = [j, {"deadline": "2026-12-20"}, {}]
    rows.sort(key=lambda r: str(r.get("deadline") or "9999-12-31"))
    assert rows[0]["deadline"] == "2026-12-20"
