"""What to search for. Everything here is safe to commit."""

import os

# Narrow queries beat one broad one: each stays well under LinkedIn's
# rate limit instead of paging deep enough to get blocked.
# Every role runs every day. Most important first, so if LinkedIn starts
# throttling part-way through, the tail is what gets lost.
ROLES = [
    "ai engineer",
    "machine learning engineer",
    "data scientist",
    "data engineer",
    "data analyst",
    "graduate data",
    "applied ai engineer",
    "genai engineer",
    "llm engineer",
    "analytics engineer",
    "software engineer",
    "graduate software engineer",
    "automation engineer",
    "business intelligence analyst",
]


def roles_for_run():
    """All roles, or a comma-separated SCAN_ROLES override for manual runs."""
    pinned = os.environ.get("SCAN_ROLES", "")
    chosen = [r.strip() for r in pinned.split(",") if r.strip()]
    return chosen or list(ROLES)


# Open to anywhere in Ireland, so search the country rather than a city list.
# One location keeps the query count low enough to add more boards.
LOCATIONS = ["Ireland"]

# Only boards that actually respond from a GitHub Actions runner.
# Glassdoor returns 403 on its location autocomplete and Google Jobs is
# disabled in the EU, so both were dropped after probing rather than left
# in to burn ~40s a run returning nothing. They need a proxy layer.
SITES = ["linkedin", "indeed"]

# Direct ATS boards from ats-map.json (see ats_source.py). Official
# public JSON APIs, filtered to Ireland/relevant titles locally.
USE_ATS_BOARDS = True
# discover.py guesses slugs from company names, so a match can be somebody
# else's board. These are skipped, as "provider:slug". Listed here rather than
# deleted from ats-map.json, because the next discovery run would re-add them.
ATS_SKIP = {
    "ashby:adapt",          # Adapt API, a US insurance startup
    "recruitee:meta",       # one London post, listed under a university
    # One to three posts each and could not be confirmed as the real employer.
    # Open the board by hand, then remove the line if it is genuine.
    "recruitee:google",
    "recruitee:accenture",
    "recruitee:ey",
    "recruitee:personio",
}
ATS_TITLE_KEYWORDS = [
    "data", "machine learning", "artificial intelligence", "ai engineer",
    "analytics", "business intelligence", "python", "software engineer",
    "software developer", "automation engineer", "graduate", "statistic",
]

# gradireland has its own adapter rather than going through JobSpy.
USE_GRADIRELAND = True
# gradireland's search matches multi-word keys strictly, so "data engineer"
# returns almost nothing. The adapter walks the whole live catalogue instead
# and matches these against the title.
GRADIRELAND_KEYWORDS = [
    "data", "machine learning", "ai ", "artificial intelligence",
    "analyst", "analytics", "python", "software engineer",
    # It is a graduate board, so the programme words matter as much as the
    # role words. The catalogue walk is a fixed cost, so more terms are free.
    "graduate", "intern", "placement", "trainee",
    "quantitative", "research", "statistic", "modelling",
    "engineer", "developer", "scientist", "technology",
]
COUNTRY = "Ireland"

# Firecrawl-backed boards. One page = one credit; the free plan gives 1,000 a
# month, so this costs roughly 180/month and leaves plenty of headroom.
# Keep these single words: both sites use them as URL slugs.
FIRECRAWL_GLASSDOOR = ["data", "analytics", "machine-learning"]
# jobs.ie is off. Its /jobs/<term> pages are SEO landing pages: the markup
# holds location facets and company logos but no linked job titles, so there
# is nothing stable to parse. Left wired up in case that changes.
FIRECRAWL_JOBS_IE = []

RESULTS_PER_QUERY = 40
HOURS_OLD = 26          # minimum window; dedupe handles the overlap
MAX_HOURS_OLD = 72      # scan.hours_old() widens to this after a late run
DELAY_BETWEEN_QUERIES = 4
# LinkedIn blocks the runner on the second page, so ask for one page of ten
# per search and leave longer gaps. Fourteen searches add about five minutes.
SITE_LIMITS = {"linkedin": {"results": 10, "delay": 20}}


def results_for(site):
    return SITE_LIMITS.get(site, {}).get("results", RESULTS_PER_QUERY)


def delay_for(site):
    return SITE_LIMITS.get(site, {}).get("delay", DELAY_BETWEEN_QUERIES)


# Drop anything whose title matches these before it reaches you.
# Matched as whole words (see scan._EXCLUDE_RX), so "lead" no longer rejects
# "Leadership". "architect" was dropped: Data Architect is often a mid-level
# title in Ireland and worth seeing.
TITLE_EXCLUDE = [
    "senior", "snr", "sr", "staff", "principal", "lead", "manager",
    "director", "head", "vp",
]

# Secrets come from the environment.
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASS = os.environ.get("SMTP_PASS", "")
# Comma-separated. Everyone except SMTP_USER is Bcc'd (see notify.send_email).
DIGEST_TO = os.environ.get("DIGEST_TO", "")

WA_TOKEN = os.environ.get("WA_TOKEN", "")
WA_PHONE_ID = os.environ.get("WA_PHONE_ID", "")
WA_TO = os.environ.get("WA_TO", "")
WA_TEMPLATE = os.environ.get("WA_TEMPLATE", "job_digest")

# Fetch descriptions for the handful of jobs that survive dedupe, rather than
# the few hundred fetched. Also drops links that already 404.
ENRICH_SHORTLIST = True
