"""Private scoring profile: what I can claim, what I cannot, what to flag.

The repo is public, so none of this belongs in it. It comes from the
SCANNER_PROFILE secret (the JSON itself) or, for local runs, a git-ignored
scanner-profile.json. Without either the scan still runs; the estimate then
uses only the role, years, contract type and source.
"""

import json
import logging
import os
import re

log = logging.getLogger(__name__)

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                    "scanner-profile.json")
EMPTY = {"strengths": {}, "gaps": {}, "contractor_note": "",
         "drop_permanent_rights_roles": False}

_cache = None


def _read():
    raw = os.environ.get("SCANNER_PROFILE", "").strip()
    if raw:
        return json.loads(raw)
    if os.path.exists(PATH):
        with open(PATH) as fh:
            return json.load(fh)
    return None


def load():
    """The profile, merged over neutral defaults. A bad one never stops a run."""
    global _cache
    if _cache is None:
        _cache = dict(EMPTY)
        try:
            data = _read()
            if data is None:
                log.warning("no scoring profile, estimates will be generic")
            else:
                for group in ("strengths", "gaps"):
                    for pattern in (data.get(group) or {}).values():
                        re.compile(pattern)
                _cache = {**EMPTY, **{k: v for k, v in data.items() if k in EMPTY}}
        except (ValueError, OSError, AttributeError, TypeError, re.error) as exc:
            # The type only: the message could quote the private profile.
            log.warning("scoring profile unreadable: %s", type(exc).__name__)
    return _cache


def configured():
    return bool(load()["strengths"] or load()["gaps"])
