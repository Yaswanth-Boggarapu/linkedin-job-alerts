"""Hard filters and deadline extraction.

Sorting junior-first was not enough: a 10+ years role and a Sri Lanka
on-site role both reached the shortlist because nothing ever dropped
anything. These filters drop only clear mismatches. Anything unknown or
ambiguous stays, because a false drop costs an application and a false
keep only costs a glance.
"""

import re
from datetime import date, datetime, timedelta, timezone

import profile_source as profile

# --- Location -------------------------------------------------------------
# Ireland-only is the one hard location constraint. Remote roles count
# when they explicitly include Ireland or the EU/EMEA; a bare "Remote"
# on a global board usually means US-only, so the ATS source requires
# the explicit form, while aggregator results (already searched with
# location=Ireland) keep bare-remote and unknown locations.
_IE_PLACES = (
    "ireland", "éire", "eire", "dublin", "cork", "galway", "limerick",
    "waterford", "kilkenny", "wexford", "wicklow", "kildare", "meath",
    "louth", "drogheda", "dundalk", "athlone", "sligo", "letterkenny",
    "ennis", "tralee", "carlow", "laois", "offaly", "westmeath",
    "longford", "roscommon", "mayo", "clare", "kerry", "tipperary",
    "donegal", "cavan", "monaghan", "leitrim", "naas", "swords",
    "tallaght", "blanchardstown", "citywest", "sandyford", "dún laoghaire",
    "dun laoghaire", "bray", "greystones", "newtownmountkennedy",
    "maynooth", "leixlip", "celbridge", "rathfarnham", "athenry",
    "ringaskiddy", "ballincollig", "cobh", "midleton", "mallow",
    "clonmel", "dungarvan", "tullamore", "mullingar", "portlaoise",
    "navan", "trim", "arklow", "gorey", "enniscorthy", "new ross",
    "castlebar", "ballina", "westport", "tuam", "ballinasloe",
    "nenagh", "thurles", "youghal", "fermoy", "bandon", "kinsale",
    "shannon", "killarney", "listowel", "carrick-on-shannon",
)
_IE_RX = re.compile(r"\b(?:" + "|".join(re.escape(p) for p in _IE_PLACES) + r")\b", re.I)
_REMOTE_OK_RX = re.compile(
    r"\bremote\b[^|/]{0,40}\b(?:ireland|eu|emea|europe|european)\b"
    r"|\b(?:ireland|eu|emea|europe|european)\b[^|/]{0,40}\bremote\b",
    re.I,
)
_NI_RX = re.compile(r"\bnorthern\s+ireland\b", re.I)
# Irish place names exist abroad: Dublin OH, Dublin CA, Waterford MI.
_ABROAD_RX = re.compile(
    r"\b(?:united states|usa|u\.s\.|united kingdom|uk|england|canada|"
    r"australia|ohio|california|georgia|texas|michigan|virginia|"
    r"pennsylvania|new hampshire|new york|ontario)\b", re.I)
_US_STATE_RX = re.compile(
    r",\s*(?:OH|CA|GA|TX|MI|VA|PA|NH|NY|CT|WI|NC|MD|FL|MA|IL|NJ|US)\b")
# Clear non-Ireland signals. Only these drop an aggregator result; an
# unrecognised place name stays rather than guessing.
_NON_IE_RX = re.compile(
    r"\b(?:sri lanka|india|pakistan|bangladesh|united kingdom|england|"
    r"scotland|wales|northern ireland|manchester|london|birmingham|"
    r"leeds|glasgow|edinburgh|cardiff|belfast|united states|usa|"
    r"new york|san francisco|seattle|austin|boston|chicago|canada|"
    r"toronto|germany|berlin|munich|france|paris|spain|madrid|"
    r"barcelona|portugal|lisbon|netherlands|amsterdam|poland|warsaw|"
    r"romania|bucharest|bulgaria|sofia|hungary|budapest|czech|prague|"
    r"italy|milan|rome|sweden|stockholm|norway|oslo|denmark|copenhagen|"
    r"finland|helsinki|belgium|brussels|luxembourg|switzerland|zurich|"
    r"austria|vienna|greece|athens|turkey|istanbul|israel|tel aviv|"
    r"uae|dubai|qatar|saudi|singapore|hong kong|japan|tokyo|china|"
    r"beijing|shanghai|australia|sydney|melbourne|new zealand|"
    r"brazil|são paulo|sao paulo|mexico|argentina|chile|colombia|"
    r"south africa|johannesburg|cape town|nigeria|lagos|kenya|nairobi|"
    r"egypt|cairo|morocco|philippines|manila|vietnam|indonesia|jakarta|"
    r"malaysia|kuala lumpur|thailand|bangkok|south korea|seoul)\b",
    re.I,
)


def location_is_ireland(location):
    """True when the location clearly includes Ireland or remote-EU."""
    # "Northern Ireland" contains "Ireland" but is the UK.
    loc = _NI_RX.sub("UK", location or "")
    if _REMOTE_OK_RX.search(loc):
        return True
    # Judged per place, so "Dublin; London" counts and "Dublin, OH" does not.
    for part in re.split(r"[;|/]|\bor\b", loc):
        if re.search(r"\bireland\b", part, re.I):
            return True
        if _IE_RX.search(part) and not (
                _ABROAD_RX.search(part) or _US_STATE_RX.search(part)):
            return True
    return False


def location_clearly_not_ireland(location):
    """True only on a clear non-Ireland signal with no Ireland mention."""
    loc = location or ""
    if not loc.strip() or location_is_ireland(loc):
        return False
    return bool(_NON_IE_RX.search(loc) or _ABROAD_RX.search(loc)
                or _US_STATE_RX.search(loc))


# --- Experience -----------------------------------------------------------
# Required-years mentions only. The minimum required value decides: a
# role asking 2 years ML and 5 years overall is kept (conservative),
# a role whose smallest requirement is 5+ is dropped.
_WORDS = {w: i for i, w in enumerate(
    "one two three four five six seven eight nine ten".split(), 1)}
_NUM = r"(\d{1,2}|" + "|".join(_WORDS) + r")"
# "3-5", "3 to 5" and a long dash are all ranges, and the lower end counts.
_SPAN = (r"\b" + _NUM + r"\s*\+?\s*(?:(?:-|\u2013|\u2014|to|or)\s*(?:\d{1,2}|"
         + "|".join(_WORDS) + r")\s*\+?\s*)?(?:years?|yrs?)\b['\u2019]?")
_YEARS_REQ_RXS = [
    re.compile(_SPAN + r"(?:\s+of)?\s+(?:[\w/&-]+\s+){0,3}?experience", re.I),
    re.compile(r"experience\s*[:,(]?\s*(?:of\s+)?"
               r"(?:at least\s+|minimum\s+(?:of\s+)?)?" + _SPAN, re.I),
    re.compile(r"(?:at least|minimum(?:\s+of)?|min\.?)\s+" + _SPAN, re.I),
]
# An employer describing itself: "we have 10 years of experience",
# "with over 12 years of experience, our team ...".
_BOAST_BEFORE = re.compile(
    r"(?:\bwe have|\bwe[\u2019']ve|\bwe bring|\bour (?:team|company|firm|"
    r"consultants|people)\b[^.]{0,20}|\b(?:company|firm) (?:has|with))"
    r"[^.]{0,20}$", re.I)
_BOAST_AFTER = re.compile(r"^[^.,]{0,40},\s*(?:our|we are|we have|the (?:company|firm))\b", re.I)
# Nobody asks for this many; it is always the company's own history.
_MAX_PLAUSIBLE_YEARS = 15


def required_years(text):
    """Smallest explicitly required years-of-experience, or None."""
    text = text or ""
    found = []
    for rx in _YEARS_REQ_RXS:
        for m in rx.finditer(text):
            if (_BOAST_BEFORE.search(text[max(0, m.start() - 60):m.start()])
                    or _BOAST_AFTER.search(text[m.end():m.end() + 70])):
                continue
            raw = m.group(1).lower()
            years = _WORDS.get(raw) or int(raw)
            if years <= _MAX_PLAUSIBLE_YEARS:
                found.append(years)
    return min(found) if found else None


# --- Eligibility ----------------------------------------------------------
# Optional: some schemes demand permanent or multi-year work rights. Off
# unless the private profile asks for it (see profile_source.py). Phrases are
# deliberately specific.
_PERMANENT_RIGHTS_RX = re.compile(
    r"permanent\s+(?:right to work|work authori[sz]ation|residency)"
    r"|indefinite\s+(?:right to work|leave to remain)"
    r"|unrestricted\s+right to work\s+(?:for|throughout|during)\s+"
    r"(?:the\s+)?(?:duration|entire|full|whole)"
    r"|right to work\s+(?:in ireland\s+)?for\s+(?:the\s+)?"
    r"(?:duration|entirety|full duration)\s+of\s+(?:the\s+)?"
    r"(?:programme|program|scheme|contract|role)"
    r"|work authori[sz]ation\s+for\s+(?:at least\s+)?(?:the\s+next\s+)?"
    r"(?:\d+|two|three|four|five)\s+years"
    r"|eligible to work[^.]{0,60}\bfor\s+(?:at least\s+)?"
    r"(?:\d+|two|three|four|five)\s+years",
    re.I,
)

_STUDENT_ONLY_RX = re.compile(
    r"currently\s+enrolled"
    r"|must\s+be\s+(?:currently\s+)?enrolled"
    r"|enrolled\s+(?:in|at|on)\s+(?:a\s+|an\s+|full[- ]time)"
    r"|returning\s+to\s+(?:full[- ]time\s+)?(?:study|studies|education|university)"
    r"|penultimate\s+year"
    r"|students?\s+only"
    r"|must\s+be\s+a\s+(?:current\s+)?student",
    re.I,
)

_LANGUAGES = (
    "german", "french", "spanish", "italian", "portuguese", "dutch",
    "polish", "mandarin", "cantonese", "japanese", "korean", "arabic",
    "russian", "hindi", "urdu", "turkish", "swedish", "norwegian",
    "danish", "finnish", "czech", "romanian", "hungarian", "greek",
    "hebrew", "ukrainian", "irish",
)
_LANGUAGE_RX = re.compile(
    r"\b(?:fluent|fluency|native|business[- ]level|professional|"
    r"conversational|proficient|proficiency)\b[^.]{0,30}?\b("
    + "|".join(_LANGUAGES) + r")\b"
    r"|\b(" + "|".join(_LANGUAGES) + r")\b[^.]{0,30}?"
    r"\b(?:required|essential|speaking|speaker|fluency|fluent)\b",
    re.I,
)


# "Currently enrolled or recently graduated" is open to graduates too.
_GRADS_TOO_RX = re.compile(
    r"\b(?:recent(?:ly)?|new(?:ly)?|already|have|has)\s+graduat\w+"
    r"|\bgraduates\b|\bgraduate\s+(?:applicants?|candidates?)\b", re.I)


def student_only(text):
    """True when every student-only phrase stands without a graduate option."""
    text = text or ""
    hits = list(_STUDENT_ONLY_RX.finditer(text))
    return bool(hits) and not any(
        _GRADS_TOO_RX.search(text[max(0, m.start() - 100):m.end() + 100])
        for m in hits)


def language_requirement(text):
    """Named non-English language requirement, or None. Flag, don't drop:
    a desirable-only language should not kill an otherwise good role."""
    m = _LANGUAGE_RX.search(text or "")
    if not m:
        return None
    lang = m.group(1) or m.group(2)
    return lang.title() if lang else None


def hard_filter(job):
    """Return a drop reason string, or None to keep the job.

    Also stamps job['language_requirement'] when one is named.
    """
    if location_clearly_not_ireland(job.get("location")):
        return "location_not_ireland"
    text = " ".join(str(job.get(k) or "") for k in ("title", "description"))
    years = required_years(text)
    if years is not None and years >= 5:
        return "experience_5plus"
    if (profile.load()["drop_permanent_rights_roles"]
            and _PERMANENT_RIGHTS_RX.search(text)):
        return "eligibility"
    if student_only(text):
        return "student_only"
    lang = language_requirement(text)
    if lang:
        job["language_requirement"] = lang
    return None


def apply_hard_filters(jobs):
    """Split jobs into (kept, dropped_counts_by_reason)."""
    kept, dropped = [], {}
    for job in jobs:
        reason = hard_filter(job)
        if reason:
            dropped[reason] = dropped.get(reason, 0) + 1
        else:
            kept.append(job)
    return kept, dropped


# --- Deadlines ------------------------------------------------------------
_MONTHS = {m: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"])}
_MONTHS.update({m[:3]: i for m, i in list(_MONTHS.items())})
_MONTHS["sept"] = 9

_DEADLINE_CONTEXT = (
    r"(?:closing\s+date|application\s+deadline|deadline|apply\s+by|"
    r"applications?\s+close[sd]?|closing\s+on|submit\s+(?:your\s+)?"
    r"(?:application\s+)?by|last\s+date\s+to\s+apply)"
)
_DATE_PATTERNS = [
    # 16 December 2026 / 3 Jan 2027
    (re.compile(r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?\s+(\d{4})"),
     lambda m: (int(m.group(3)), _MONTHS.get(m.group(2).lower()),
                int(m.group(1)))),
    # December 16, 2026
    (re.compile(r"([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})"),
     lambda m: (int(m.group(3)), _MONTHS.get(m.group(1).lower()),
                int(m.group(2)))),
    # 31/01/2027 or 31-01-2027 (day first, Irish convention)
    (re.compile(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})"),
     lambda m: (int(m.group(3)), int(m.group(2)), int(m.group(1)))),
    # 2027-01-31
    (re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})"),
     lambda m: (int(m.group(1)), int(m.group(2)), int(m.group(3)))),
]
_CONTEXT_RX = re.compile(_DEADLINE_CONTEXT + r"[^.\n]{0,60}", re.I)


def parse_deadline(text, today=None):
    """First plausible closing date near a deadline phrase, as a date.

    Only dates within a deadline context count, so a start date or a
    founding year in the same description is not mistaken for one.
    """
    today = today or date.today()
    for ctx in _CONTEXT_RX.finditer(text or ""):
        window = ctx.group(0)
        for rx, build in _DATE_PATTERNS:
            m = rx.search(window)
            if not m:
                continue
            year, month, day = build(m)
            if not month:
                continue
            try:
                found = date(year, month, day)
            except ValueError:
                continue
            # Ignore implausible years from stray numbers.
            if abs((found - today).days) > 730:
                continue
            return found
    return None


def stamp_deadline(job, today=None):
    """Set job['deadline'] (ISO) and job['urgent'].

    A deadline parsed from the description wins. Otherwise an existing
    source deadline is normalised: gradireland supplies epoch seconds
    while every other source path uses ISO strings, and mixing the two
    crashed the sort in main.py on 2026-12-21.
    """
    today = today or date.today()
    text = " ".join(str(job.get(k) or "") for k in ("title", "description"))
    found = parse_deadline(text, today=today)
    if not found:
        existing = job.get("deadline")
        if isinstance(existing, (int, float)) and not isinstance(existing, bool):
            try:
                found = datetime.fromtimestamp(
                    existing, tz=timezone.utc).date()
            except (ValueError, OSError, OverflowError):
                found = None
        elif isinstance(existing, str) and existing.strip().isdigit():
            try:
                found = datetime.fromtimestamp(
                    int(existing), tz=timezone.utc).date()
            except (ValueError, OSError, OverflowError):
                found = None
    if found:
        job["deadline"] = found.isoformat()
        job["urgent"] = today <= found <= today + timedelta(hours=48)
    elif job.get("deadline") is not None and not isinstance(job.get("deadline"), str):
        # Unusable non-string deadline: drop it rather than crash sorting.
        job.pop("deadline", None)
    return job


def parse_iso_date(value):
    """Best-effort date from an ISO-ish timestamp string."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()
    except ValueError:
        return None
