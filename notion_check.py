"""Manual Notion tracker check: one read, nothing else.

Run by the "Notion check" workflow to prove the token, database id and
tracker sharing work, without scraping, emailing or touching state.

Prints only the status (HTTP status and Notion error code when failed),
the tracker row count and the number of match keys built. No token, id,
title or row content is ever printed: Actions logs on a public repo are
public. Exits non-zero unless the tracker was read successfully.
"""

import notion_source


def main():
    keys = notion_source.applied_keys()
    print(f"Notion status: {notion_source.status}")
    print(f"Rows: {notion_source.row_count}")
    print(f"Match keys: {len(keys)}")
    return 0 if notion_source.status == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
