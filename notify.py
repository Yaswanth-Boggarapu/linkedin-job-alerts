"""Delivery. Email is the durable record; WhatsApp is the ping.

WhatsApp template parameters cannot contain newlines, so the WhatsApp message
is deliberately a short summary. The full table goes by email.
"""

import logging
import smtplib
from html import escape
from email.message import EmailMessage

import requests

import config
import conversion
import insights

log = logging.getLogger(__name__)

SITE_NAMES = {
    "linkedin": "LinkedIn",
    "indeed": "Indeed",
    "glassdoor": "Glassdoor",
    "google": "Google",
    "gradireland": "gradireland",
    "jobs_ie": "jobs.ie",
    "zip_recruiter": "ZipRecruiter",
}


def _e(value):
    """Scraped text goes into HTML, so none of it is trusted."""
    return escape(str(value if value is not None else ""), quote=True)


def _href(url):
    url = str(url or "")
    return _e(url) if url.lower().startswith(("https://", "http://")) else "#"


def _site_name(site):
    """Display name, including ats:<provider> sources."""
    site = site or ""
    if site.startswith("ats:"):
        return "ATS " + site[4:].replace("_", " ").title()
    return SITE_NAMES.get(site, site)


TH = "padding:8px 12px;text-align:left;border-bottom:2px solid #ddd;font-size:13px"
TD = "padding:8px 12px;border-bottom:1px solid #eee;vertical-align:top"


def _signals_cell(job):
    """Hiring signals as compact badges, plus a direct apply link if the
    source gave one. Sources differ in what they expose, so most rows will
    show only a couple of these."""
    parts = []
    if job.get("deadline"):
        label = ("URGENT closes " if job.get("urgent") else "closes ")
        parts.append(
            f"<span style='display:inline-block;background:#f4f4f4;"
            f"color:{'#c00' if job.get('urgent') else '#b26a00'};"
            f"border-radius:3px;padding:1px 6px;margin:0 3px 3px 0;"
            f"font-size:11px;white-space:nowrap'>"
            f"{label}{_e(job['deadline'])}</span>")
    if job.get("language_requirement"):
        parts.append(
            f"<span style='display:inline-block;background:#f4f4f4;"
            f"color:#b26a00;border-radius:3px;padding:1px 6px;"
            f"margin:0 3px 3px 0;font-size:11px;white-space:nowrap'>"
            f"{_e(job['language_requirement'])} required</span>")
    for gap in job.get("core_gaps") or []:
        label = gap["name"] + (" essential" if gap.get("essential") else " mentioned")
        colour = "#c00" if gap.get("essential") else "#b26a00"
        parts.append(
            f"<span style='display:inline-block;background:#f4f4f4;"
            f"color:{colour};border-radius:3px;padding:1px 6px;"
            f"margin:0 3px 3px 0;font-size:11px;white-space:nowrap'>"
            f"{_e(label)}</span>")
    if job.get("years_required") is not None:
        parts.append(
            f"<span style='display:inline-block;background:#f4f4f4;"
            f"color:#555;border-radius:3px;padding:1px 6px;"
            f"margin:0 3px 3px 0;font-size:11px;white-space:nowrap'>"
            f"{job['years_required']} yrs required</span>")
    model = job.get("employment_model")
    if model and model != "Unknown":
        colour = "#c00" if model in ("Contractor Own Company", "Freelance") else "#555"
        parts.append(
            f"<span style='display:inline-block;background:#f4f4f4;"
            f"color:{colour};border-radius:3px;padding:1px 6px;"
            f"margin:0 3px 3px 0;font-size:11px;white-space:nowrap'>"
            f"{model}</span>")
    if job.get("target_company"):
        parts.append(
            "<span style='display:inline-block;background:#eef6ee;"
            "color:#1a7f37;border-radius:3px;padding:1px 6px;"
            "margin:0 3px 3px 0;font-size:11px;white-space:nowrap'>"
            "target company</span>")

    for badge in insights.badges(job):
        colour = "#b26a00" if ("busy" in badge or "closes" in badge) else "#555"
        parts.append(
            f"<span style='display:inline-block;background:#f4f4f4;color:{colour};"
            f"border-radius:3px;padding:1px 6px;margin:0 3px 3px 0;"
            f"font-size:11px;white-space:nowrap'>{_e(badge)}</span>")

    if job.get("apply_url"):
        parts.append(
            f"<a href='{_href(job['apply_url'])}' style='font-size:11px'>apply direct</a>")

    return "".join(parts)


def _rows(jobs):
    out = []
    for job in jobs:
        repost = (" <span style='color:#b26a00;font-size:11px'>[repost]</span>"
                  if job.get("is_repost") else "")
        exp = job.get("exp_label") or "Not stated"
        # Grey out the ones we couldn't classify so the real signal stands out.
        exp_style = "color:#999" if exp == "Not stated" else "color:#1a7f37;font-weight:600"
        estimate = job.get("priority_estimate")
        band = job.get("priority_band") or "unscored"
        action = job.get("priority_action") or ""
        if job.get("title_only"):
            action += " (scored on title only)"
        band_colour = {
            "7+ priority": "#1a7f37",
            "6.5-6.9 review": "#1a7f37",
            "6.0-6.4 warm only": "#b26a00",
            "under 6 skip": "#c00",
        }.get(band, "#666")
        priority = (
            f"<strong style='color:{band_colour}'>"
            f"{estimate if estimate is not None else '?'} {band}</strong>"
            f"<br><span style='color:#666;font-size:11px'>{action}</span>"
        )
        out.append(
            f"<tr>"
            f"<td style='{TD}'><a href='{_href(job.get('job_url'))}'>{_e(job.get('title'))}</a>{repost}</td>"
            f"<td style='{TD}'>{_e(job.get('company'))}</td>"
            f"<td style='{TD}'>{priority}</td>"
            f"<td style='{TD};{exp_style}'>{exp}</td>"
            f"<td style='{TD}'>{_e(job.get('location'))}</td>"
            f"<td style='{TD}'>{_signals_cell(job)}</td>"
            f"<td style='{TD};color:#666'>{_site_name(job.get('site'))}</td>"
            f"</tr>"
        )
    return "".join(out)


def _sources_table(jobs, fetched, failures):
    """Per-source health, so a broken scraper is visible at a glance."""
    new_by_site = {}
    for job in jobs:
        site = job.get("site")
        new_by_site[site] = new_by_site.get(site, 0) + 1

    # "linkedin/ai engineer: throttled" and "ats:ashby/x: Timeout"
    failed_sites = {f.split("/")[0] if f.startswith("ats:")
                    else f.split("/")[0].split(":")[0] for f in failures}
    failed_sites.discard("notion")

    rows = []
    sites = (set(fetched) | set(new_by_site) | failed_sites) 
    sites = {s for s in sites if s and not s.startswith("_")}
    for site in sorted(sites):
        got = fetched.get(site, 0)
        new = new_by_site.get(site, 0)
        if site in failed_sites and not got:
            status, colour = "failed", "#c00"
        elif got == 0:
            status, colour = "no results", "#b26a00"
        else:
            status, colour = "ok", "#1a7f37"
        if site in failed_sites and got:
            status, colour = "partial", "#b26a00"
        rows.append(
            f"<tr><td style='{TD}'>{_site_name(site)}</td>"
            f"<td style='{TD}'>{got}</td><td style='{TD}'>{new}</td>"
            f"<td style='{TD};color:{colour}'>{status}</td></tr>"
        )

    return (
        f"<h3 style='font-size:14px;margin:24px 0 6px'>Sources this run</h3>"
        f"<table style='border-collapse:collapse;font-size:12px'>"
        f"<tr><th style='{TH}'>Source</th><th style='{TH}'>Fetched</th>"
        f"<th style='{TH}'>New</th><th style='{TH}'>Status</th></tr>"
        f"{''.join(rows)}</table>"
        f"<p style='color:#888;font-size:12px'>Applied-roles filter (Notion): "
        f"{_e(fetched.get('_notion', 'off'))}. Scoring profile: "
        f"{_e(fetched.get('_profile', 'missing'))}.</p>"
    )


def _band_summary(jobs):
    counts = conversion.band_counts(jobs)
    return (
        f"{counts['7+ priority']} at 7+, "
        f"{counts['6.5-6.9 review']} at 6.5 to 6.9, "
        f"{counts['6.0-6.4 warm only']} warm only, "
        f"{counts['under 6 skip']} under 6."
    )


def _html(jobs, failures, wa_ok, fetched=None):
    note = ""
    if failures:
        note = (f"<p style='color:#888;font-size:12px'>{len(failures)} queries "
                f"were rate-limited or failed this run: {_e(', '.join(failures[:8]))}</p>")

    wa_line = ""
    if config.WA_TOKEN:
        wa_line = ("<p style='color:#1a7f37;font-size:12px'>WhatsApp ping sent.</p>"
                   if wa_ok else
                   "<p style='color:#c00;font-size:12px'>WhatsApp ping failed "
                   "(see the run log). Email is unaffected.</p>")

    return (
        f"<div style='font-family:-apple-system,Segoe UI,sans-serif'>"
        f"<h2 style='margin-bottom:4px'>{len(jobs)} new roles</h2>"
        f"<p style='color:#666;font-size:13px;margin-top:0'>"
        f"Urgent deadlines first, then January priority estimate. "
        f"Estimate only, verify fit on the official page. "
        f"{_band_summary(jobs)}</p>"
        f"<table style='border-collapse:collapse;font-size:14px;width:100%'>"
        f"<tr>"
        f"<th style='{TH}'>Role</th><th style='{TH}'>Company</th>"
        f"<th style='{TH}'>January priority</th>"
        f"<th style='{TH}'>Experience</th><th style='{TH}'>Location</th>"
        f"<th style='{TH}'>Signals</th><th style='{TH}'>Source</th>"
        f"</tr>{_rows(jobs)}</table>{note}{wa_line}"
        f"{_sources_table(jobs, fetched or {}, failures)}</div>"
    )


def _plain(jobs):
    lines = []
    for j in jobs:
        badges = insights.badges(j)
        extra = f"\n  {' | '.join(badges)}" if badges else ""
        gaps = ", ".join(
            g["name"] + (" essential" if g.get("essential") else "")
            for g in j.get("core_gaps") or [])
        triage = (
            f"[{j.get('priority_estimate')} {j.get('priority_band')}: "
            f"{j.get('priority_action')}]"
            + (f" gaps: {gaps}" if gaps else "")
            + (f" | {j['employment_model']}"
               if j.get("employment_model") not in (None, "Unknown") else "")
        )
        lines.append(
            f"{j.get('title')} | {j.get('company')} | {j.get('exp_label')} | "
            f"{j.get('location')} | {_site_name(j.get('site'))}\n"
            f"  {triage}\n"
            f"  {j.get('job_url')}{extra}"
        )
    return "\n".join(lines) or "No new roles today."


def recipients():
    """Every address the digest reaches, de-duplicated, sender first.

    DIGEST_TO is a comma-separated list. The sender is always included and
    goes in To; everyone else is Bcc'd so recipients cannot see each other's
    addresses. send_message builds the envelope from To + Cc + Bcc and strips
    the Bcc header before the message goes out.
    """
    listed = [a.strip() for a in (config.DIGEST_TO or "").split(",") if a.strip()]
    out, seen = [], set()
    for addr in [config.SMTP_USER, *listed]:
        if addr and addr.lower() not in seen:
            seen.add(addr.lower())
            out.append(addr)
    return out


def send_email(jobs, failures, wa_ok=False, fetched=None):
    if not (config.SMTP_USER and config.SMTP_PASS and config.DIGEST_TO):
        log.warning("email not configured, skipping")
        return False

    everyone = recipients()
    hidden = [a for a in everyone if a.lower() != config.SMTP_USER.lower()]

    msg = EmailMessage()
    msg["Subject"] = f"{len(jobs)} new roles" if jobs else "No new roles today"
    msg["From"] = config.SMTP_USER
    msg["To"] = config.SMTP_USER
    if hidden:
        msg["Bcc"] = ", ".join(hidden)
    msg.set_content(_plain(jobs))
    msg.add_alternative(_html(jobs, failures, wa_ok, fetched), subtype="html")

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(config.SMTP_USER, config.SMTP_PASS)
        smtp.send_message(msg)
    log.info("email sent to %d recipient(s)", len(everyone))
    return True


def _post_whatsapp(jobs, headline):
    return requests.post(
        f"https://graph.facebook.com/v25.0/{config.WA_PHONE_ID}/messages",
        headers={"Authorization": f"Bearer {config.WA_TOKEN}"},
        json={
            "messaging_product": "whatsapp",
            "to": config.WA_TO,
            "type": "template",
            "template": {
                "name": config.WA_TEMPLATE,
                "language": {"code": "en"},
                "components": [{
                    "type": "body",
                    "parameters": [
                        {"type": "text", "text": str(len(jobs))},
                        {"type": "text", "text": headline},
                    ],
                }],
            },
        },
        timeout=30,
    )


def send_whatsapp(jobs):
    """Short template ping. Requires an approved template with 2 body params."""
    if not (config.WA_TOKEN and config.WA_PHONE_ID and config.WA_TO):
        log.info("whatsapp not configured, skipping")
        return False
    if not jobs:
        return False

    top = jobs[0]
    headline = f"{top.get('title')} at {top.get('company') or 'unknown'}"[:120]
    headline = " ".join(headline.split())   # no newlines allowed in params

    try:
        resp = _post_whatsapp(jobs, headline)
    except requests.RequestException as exc:
        # The ping is optional. It must never stop the email that follows.
        log.warning("whatsapp failed: %s", type(exc).__name__)
        return False
    if resp.status_code >= 300:
        log.warning("whatsapp failed %s: %s", resp.status_code, resp.text[:400])
        return False
    log.info("whatsapp sent")
    return True
