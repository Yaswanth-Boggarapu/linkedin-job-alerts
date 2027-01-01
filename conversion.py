"""January conversion scoring for scanner output.

This is a transparent triage estimate, not a resume fit score. The
scanner cannot see the full evidence or judge a role like the
tailoring review does, so the digest labels it an estimate and uses it
only to order work by the January rules:

  7.0+       priority, verify and tailor same day, then triple-touch
  6.5-6.9    review: needs a proper fit score before a cold application
  6.0-6.4    warm route or written strategic reason only
  under 6.0  skip by default

The estimate starts from the role family, then adjusts for claimable
stack, essential core gaps, years required, employment model, target
company and source quality. Every adjustment is recorded in
``priority_reasons`` so a surprising band can be audited from the digest
data instead of trusted blindly.
"""

import json
import os
import re

import filters
import profile_source as profile

_ESSENTIAL_WORDS = (
    r"essential|required|must have|must-have|expert|expertise|proficient|"
    r"proficiency|strong|deep|hands-on|hands on|proven|extensive|"
    r"commercial experience|professional experience"
)


def _text(job):
    return " ".join(
        str(job.get(k) or "")
        for k in ("title", "description", "job_type", "opportunity_type")
    )


def role_family(job):
    """Coarse family used for the starting estimate."""
    title = (job.get("title") or "").lower()
    opportunity = (job.get("opportunity_type") or "").lower()
    if re.search(r"\b(intern|internship|placement|student)\b", title + " " + opportunity):
        return "student"
    if re.search(
        r"applied ai|genai|generative ai|llm|machine learning|ml engineer|"
        r"ai engineer|artificial intelligence|nlp|computer vision",
        title,
    ):
        return "ai_ml"
    if re.search(r"data scientist|statistic|quantitative|research scientist", title):
        return "data_science"
    if re.search(r"data engineer|analytics engineer|etl|data platform", title):
        return "data_engineering"
    if re.search(r"business intelligence|bi analyst|power bi", title):
        return "bi"
    if re.search(r"data analyst|analytics|insight analyst", title):
        return "analytics"
    if re.search(r"software|developer|backend|full[- ]stack|platform engineer", title):
        return "software"
    if is_graduate(job):
        return "graduate"
    return "other"


def is_graduate(job):
    text = f"{job.get('title') or ''} {job.get('opportunity_type') or ''}"
    return bool(re.search(r"\b(graduate|grad scheme|trainee|apprentice)\b",
                          text, re.I))


def _family_base(family, text):
    low = text.lower()
    if family == "ai_ml":
        return 7.0
    if family == "data_science":
        return 6.8 if re.search(r"llm|nlp|statistic|machine learning", low) else 6.5
    if family == "data_engineering":
        return 6.7 if re.search(r"python|sql|dbt|google cloud|\bgcp\b", low) else 6.3
    if family == "software":
        return 6.5 if re.search(r"python|ai platform|machine learning|llm", low) else 6.0
    if family == "analytics":
        return 6.4 if re.search(r"python|sql|statistic", low) else 6.1
    if family == "bi":
        return 6.0
    if family == "graduate":
        return 6.0
    if family == "student":
        return 5.5
    return 6.0


def core_gaps(job):
    """Return [{'name': ..., 'essential': bool}] for named core gaps."""
    title = job.get("title") or ""
    text = _text(job)
    found = []
    for name, pattern in profile.load()["gaps"].items():
        rx = re.compile(pattern, re.I)
        mentions = list(rx.finditer(text))
        if not mentions:
            continue
        essential = bool(rx.search(title)) or len(mentions) >= 3
        if not essential:
            for match in mentions:
                window = text[max(0, match.start() - 90):match.end() + 90]
                if re.search(_ESSENTIAL_WORDS, window, re.I):
                    essential = True
                    break
        found.append({"name": name, "essential": essential})
    return found


def employment_model(job):
    """Best-effort employment model label, Unknown when unstated."""
    text = _text(job).lower()
    if re.search(r"own limited company|own ltd|outside ir35|contractor.{0,30}own company", text):
        return "Contractor Own Company"
    if re.search(r"umbrella company|umbrella payroll", text):
        return "Contract Umbrella"
    if re.search(r"\bpaye\b", text) and re.search(r"contract|day rate|daily rate", text):
        return "Contract PAYE"
    if re.search(r"freelance|self[- ]employed", text):
        return "Freelance"
    if re.search(r"fixed[- ]term", text):
        return "Fixed Term"
    if re.search(r"day rate|daily rate|contract role|contract position|contractor", text):
        return "Contract Unknown"
    if re.search(r"permanent|full[- ]time permanent", text):
        return "Permanent"
    job_type = (job.get("job_type") or "").lower()
    if "contract" in job_type:
        return "Contract Unknown"
    if "full" in job_type:
        return "Permanent"
    return "Unknown"


def source_quality(job):
    """Official ATS boards beat aggregators for verification speed."""
    site = (job.get("site") or "").lower()
    if site.startswith("ats:") or job.get("apply_url"):
        return "official"
    if site in ("linkedin", "indeed", "glassdoor", "gradireland"):
        return "aggregator"
    return "unknown"


def _normalise_company(name):
    name = re.sub(r"\([^)]*\)", " ", name or "")
    name = re.sub(r"[^a-z0-9 ]", " ", name.lower())
    words = [w for w in name.split() if w not in (
        "ireland", "irish", "ltd", "limited", "plc", "inc", "llc", "gmbh",
        "dublin", "cork", "galway",
    )]
    return " ".join(words)


_TARGET_CACHE = None


def target_companies(path=None):
    """Normalised target-company names from companies.json, cached."""
    global _TARGET_CACHE
    if _TARGET_CACHE is not None and path is None:
        return _TARGET_CACHE
    path = path or os.path.join(os.path.dirname(__file__), "companies.json")
    try:
        with open(path) as fh:
            rows = json.load(fh)
        names = {_normalise_company(r.get("company")) for r in rows}
        names.discard("")
    except (OSError, ValueError, AttributeError):
        names = set()
    if path is None or _TARGET_CACHE is None:
        _TARGET_CACHE = names
    return names


def is_target_company(job, targets=None):
    company = _normalise_company(job.get("company"))
    if not company:
        return False
    targets = target_companies() if targets is None else targets
    return company in targets


def band_for(score):
    """January band label and action for an estimate."""
    if score >= 7.0:
        return "7+ priority", "verify, tailor, triple-touch"
    if score >= 6.5:
        return "6.5-6.9 review", "verify, then score fit before applying"
    if score >= 6.0:
        return "6.0-6.4 warm only", "warm route or strategic reason"
    return "under 6 skip", "skip by default"


def assess(job, targets=None):
    """Stamp January triage fields onto a job dict and return it.

    Safe to call twice: enrichment calls it again once a description
    arrives, replacing the title-only estimate with a better one.
    """
    text = _text(job)
    low = text.lower()
    family = role_family(job)
    score = _family_base(family, text)
    reasons = [f"family:{family}"]

    strengths = [name for name, pattern in profile.load()["strengths"].items()
                 if re.search(pattern, low, re.I)]
    if strengths:
        bump = min(0.5, 0.1 * len(strengths))
        score += bump
        reasons.append("stack:" + ",".join(strengths[:5]))

    gaps = core_gaps(job)
    essential = [g["name"] for g in gaps if g["essential"]]
    mentioned = [g["name"] for g in gaps if not g["essential"]]
    if essential:
        score -= min(1.4, 0.7 * len(essential))
        reasons.append("essential gap:" + ",".join(essential))
    if mentioned:
        score -= min(0.4, 0.2 * len(mentioned))
        reasons.append("gap mentioned:" + ",".join(mentioned))

    years = filters.required_years(text)
    if years is not None:
        if years <= 2:
            score += 0.2
            reasons.append(f"years:{years}")
        elif years == 3:
            reasons.append("years:3 negotiable")
        elif years == 4:
            score -= 0.5
            reasons.append("years:4")
        else:
            score -= 1.0
            reasons.append(f"years:{years}")

    title = (job.get("title") or "").lower()
    if re.search(r"\b(associate|junior|early career)\b", title):
        score += 0.2
        reasons.append("level:associate/junior")
    elif is_graduate(job) and family not in ("graduate", "student"):
        score += 0.2
        reasons.append("level:graduate")
    if re.search(r"\b(senior|sr|staff|principal|lead|manager|director|head)\b", title):
        score -= 1.0
        reasons.append("level:senior title")

    model = employment_model(job)
    if model in ("Permanent", "Contract PAYE"):
        score += 0.1
        reasons.append("model:" + model)
    elif model in ("Contractor Own Company", "Freelance"):
        score -= 0.8
        note = profile.load()["contractor_note"]
        reasons.append(f"model:{model}" + (f" ({note})" if note else ""))
    elif model == "Contract Unknown":
        score -= 0.2
        reasons.append("model:contract, payroll unclear")

    quality = source_quality(job)
    if quality == "official":
        score += 0.2
        reasons.append("source:official")

    target = is_target_company(job, targets=targets)
    if target:
        score += 0.3
        reasons.append("target company")

    if job.get("language_requirement"):
        score -= 0.5
        reasons.append("language:" + str(job["language_requirement"]))

    score = round(max(0.0, min(9.0, score)), 1)
    band, action = band_for(score)

    job["role_family"] = family
    job["priority_estimate"] = score
    job["priority_band"] = band
    job["priority_action"] = action
    job["priority_reasons"] = reasons
    # A bare title says nothing about gaps or years, so the digest marks it.
    job["title_only"] = not (job.get("description") or "").strip()
    job["core_gaps"] = gaps
    job["years_required"] = years
    job["employment_model"] = model
    job["source_quality"] = quality
    job["target_company"] = target
    return job


def sort_key(job):
    """Digest order: urgent first, then January band and estimate."""
    band_rank = {
        "7+ priority": 0,
        "6.5-6.9 review": 1,
        "6.0-6.4 warm only": 2,
        "under 6 skip": 3,
    }.get(job.get("priority_band"), 4)
    return (
        not job.get("urgent", False),
        band_rank,
        -(job.get("priority_estimate") or 0),
        str(job.get("deadline") or "9999-12-31"),
        job.get("exp_rank") if isinstance(job.get("exp_rank"), (int, float)) else 9,
        bool(job.get("is_repost", False)),
        (job.get("company") or "").lower(),
    )


def band_counts(jobs):
    """Counts per January band, all four keys always present."""
    counts = {"7+ priority": 0, "6.5-6.9 review": 0,
              "6.0-6.4 warm only": 0, "under 6 skip": 0}
    for job in jobs:
        band = job.get("priority_band")
        if band in counts:
            counts[band] += 1
    return counts
