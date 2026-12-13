#!/usr/bin/env python3
"""Turn an Umami Cloud CSV export into SQL for a self-hosted Umami (v3, Postgres).

    python umami_cloud_to_sql.py EXPORT NEW_WEBSITE_ID [OUT_FOLDER]

EXPORT           the .zip you downloaded from Umami Cloud, or the folder it was unzipped to
NEW_WEBSITE_ID   the Website ID of the site you created in your self-hosted Umami
OUT_FOLDER       where to write the two .sql files (default: ./out)

Writes two files with the same inserts:
  import-dryrun.sql   inserts, prints the counts, then ROLLBACK (changes nothing)
  import.sql          the same, ending in COMMIT

Only INSERTs are produced, existing rows are skipped (ON CONFLICT DO NOTHING), so running it twice
is harmless. Read howto.md first. MIT licence, no warranty.
"""
import csv
import io
import re
import sys
import zipfile
from collections import OrderedDict
from pathlib import Path

UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
STAMP = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(\.\d+)?$")

# column -> maximum length in Umami's schema (prisma/schema.prisma, VarChar sizes)
SESSION_LIMITS = {"browser": 20, "os": 20, "device": 20, "screen": 11, "language": 35,
                  "country": 2, "region": 20, "city": 50, "distinct_id": 50}
EVENT_TEXT = {"url_path": 500, "url_query": 500, "utm_source": 255, "utm_medium": 255,
              "utm_campaign": 255, "utm_content": 255, "utm_term": 255, "referrer_path": 500,
              "referrer_query": 500, "referrer_domain": 500, "page_title": 500, "gclid": 255,
              "fbclid": 255, "msclkid": 255, "ttclid": 255, "li_fat_id": 255, "twclid": 255,
              "event_name": 50, "tag": 50, "hostname": 100}
EVENT_NUM = ["lcp", "inp", "cls", "fcp", "ttfb"]


class ConversionError(Exception):
    """Something in the export or the arguments is not what this tool can safely handle."""


def read_csv(source, name):
    """Rows of <name> from a folder or a .zip. Returns None if the file is not there."""
    source = Path(source)
    if source.is_dir():
        path = source / name
        if not path.exists():
            return None
        text = path.read_text(encoding="utf-8")
    elif source.suffix.lower() == ".zip":
        with zipfile.ZipFile(source) as z:
            match = [n for n in z.namelist() if n.split("/")[-1] == name]
            if not match:
                return None
            text = z.read(match[0]).decode("utf-8")
    else:
        raise ConversionError("EXPORT must be the .zip from Umami Cloud or the folder it was unzipped to")
    return list(csv.DictReader(io.StringIO(text, newline="")))


def clean(value):
    """The export writes \\N for NULL and "" for empty. Both mean NULL."""
    return None if value in (None, "", r"\N") else value


def q(value):
    return "NULL" if value is None else "'" + value.replace("'", "''") + "'"


def qnum(value):
    if value is None:
        return "NULL"
    float(value)  # raises ValueError if it is not a number, so nothing odd reaches the SQL
    return value


def qts(value):
    if not STAMP.match(value):
        raise ConversionError(f"Unexpected timestamp: {value!r}")
    return f"'{value}+00'"  # Umami Cloud exports are UTC


def convert(source, new_site):
    """Returns (sql_body_lines, summary_dict)."""
    if not UUID.match(new_site or ""):
        raise ConversionError("NEW_WEBSITE_ID must look like 8-4-4-4-12 hex characters (a UUID)")
    for name in ("event_data.csv", "session_data.csv"):
        extra = read_csv(source, name)
        if extra:
            raise ConversionError(
                f"{name} has {len(extra)} rows. This tool does not import event data or session data yet; "
                "it would silently lose them, so it stops instead (see howto.md, 'Not imported').")
    rows = read_csv(source, "website_event.csv")
    if rows is None:
        raise ConversionError("website_event.csv not found in the export")
    if not rows:
        raise ConversionError("website_event.csv is empty: nothing to import")

    old_sites = {r.get("website_id") for r in rows}
    sessions = OrderedDict()
    events, seen = [], set()
    for raw in rows:
        r = {k: clean(v) for k, v in raw.items()}
        for key in ("session_id", "visit_id", "event_id"):
            if not r.get(key) or not UUID.match(r[key]):
                raise ConversionError(f"Bad {key}: {r.get(key)!r}")
        if r["event_id"] in seen:
            raise ConversionError(f"Duplicate event_id {r['event_id']}")
        seen.add(r["event_id"])
        if not r.get("created_at") or not r.get("url_path"):
            raise ConversionError(f"Row {r['event_id']} lacks created_at or url_path")
        if r.get("event_type") not in ("1", "2"):
            raise ConversionError(f"Unexpected event_type {r.get('event_type')!r} (expected 1 or 2)")
        limits = {**EVENT_TEXT, **{k: v for k, v in SESSION_LIMITS.items() if k != "distinct_id"}}
        for col, limit in limits.items():
            if r.get(col) is not None and len(r[col]) > limit:
                raise ConversionError(f"{col} is {len(r[col])} characters, the limit is {limit}: {r[col]!r}")

        s = sessions.setdefault(r["session_id"], {"first": r["created_at"], **{k: None for k in SESSION_LIMITS}})
        s["first"] = min(s["first"], r["created_at"])
        for k in SESSION_LIMITS:
            if k == "distinct_id":
                if r.get("distinct_id"):
                    s[k] = r["distinct_id"]          # the latest non-empty one
            elif s[k] is None and r.get(k):
                s[k] = r[k]
        events.append(r)

    for s in sessions.values():
        for col, limit in SESSION_LIMITS.items():
            if s[col] is not None and len(s[col]) > limit:
                raise ConversionError(f"session {col} is too long: {s[col]!r}")

    lines = [
        f"-- {len(sessions)} sessions, {len(events)} events from website(s) {', '.join(sorted(map(str, old_sites)))}",
        f"-- all rows are written to website {new_site}; rows that already exist are skipped",
        (f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM website WHERE website_id = '{new_site}') "
         "THEN RAISE EXCEPTION 'That website id is not in this database: nothing was imported'; END IF; END $$;"),
    ]

    def insert(table, pairs):
        pairs = [(c, v) for c, v in pairs if v != "NULL"]
        return (f'INSERT INTO "{table}" ({", ".join(c for c, _ in pairs)}) VALUES '
                f'({", ".join(v for _, v in pairs)}) ON CONFLICT DO NOTHING;')

    for sid, s in sessions.items():
        lines.append(insert("session", [("session_id", q(sid)), ("website_id", q(new_site))]
                            + [(k, q(s[k])) for k in SESSION_LIMITS] + [("created_at", qts(s["first"]))]))
    for r in events:
        lines.append(insert("website_event", [
            ("event_id", q(r["event_id"])), ("website_id", q(new_site)), ("session_id", q(r["session_id"])),
            ("visit_id", q(r["visit_id"])), ("created_at", qts(r["created_at"]))]
            + [(c, q(r[c])) for c in EVENT_TEXT] + [(c, qnum(r[c])) for c in EVENT_NUM]
            + [("event_type", str(int(r["event_type"])))]))

    summary = {"sessions": len(sessions), "events": len(events),
               "pageviews": sum(r["event_type"] == "1" for r in events),
               "custom_events": sum(r["event_type"] == "2" for r in events),
               "old_sites": sorted(map(str, old_sites)),
               "first": min(r["created_at"] for r in events), "last": max(r["created_at"] for r in events)}
    return lines, summary


def write_files(lines, new_site, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    report = (f"SELECT (SELECT count(*) FROM website_event WHERE website_id = '{new_site}') AS events_now, "
              f"(SELECT count(*) FROM \"session\" WHERE website_id = '{new_site}') AS sessions_now;")
    body = "\n".join(lines)
    (out / "import-dryrun.sql").write_text(
        "-- DRY RUN: inserts, shows the counts, then undoes everything (ROLLBACK).\nBEGIN;\n"
        + body + "\n" + report + "\nROLLBACK;\n", encoding="utf-8")
    (out / "import.sql").write_text(
        "-- REAL IMPORT: run only after the dry run looked right and a backup exists.\nBEGIN;\n"
        + body + "\n" + report + "\nCOMMIT;\n", encoding="utf-8")


def main(argv):
    if len(argv) not in (2, 3):
        print(__doc__)
        return 2
    try:
        lines, s = convert(argv[0], argv[1])
        write_files(lines, argv[1], argv[2] if len(argv) == 3 else "out")
    except (ConversionError, ValueError, OSError, zipfile.BadZipFile) as error:
        print(f"Stopped, nothing written: {error}", file=sys.stderr)
        return 1
    print(f"{s['events']} events ({s['pageviews']} pageviews, {s['custom_events']} custom) in {s['sessions']} sessions, "
          f"{s['first']} to {s['last']} (UTC), from website {', '.join(s['old_sites'])}")
    print(f"Wrote import-dryrun.sql and import.sql to {argv[2] if len(argv) == 3 else 'out'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
