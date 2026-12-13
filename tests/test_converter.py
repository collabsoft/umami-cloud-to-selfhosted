"""Run:  python -m unittest discover -s tests -v    (from the umami-cloud-import folder)

Uses an invented export (no real visitors). The SQL is run against SQLite with stand-in tables, which
checks counts, skipping of existing rows, quoting and the safety stops. It cannot prove that Postgres
accepts the SQL: that is what import-dryrun.sql is for.
"""
import csv
import io
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import umami_cloud_to_sql as m  # noqa: E402

NEW = "11111111-2222-3333-4444-555555555555"
OLD = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
S1, S2 = "00000000-0000-0000-0000-0000000000a1", "00000000-0000-0000-0000-0000000000a2"
V1, V2 = "00000000-0000-0000-0000-0000000000b1", "00000000-0000-0000-0000-0000000000b2"
HEADER = ["website_id", "session_id", "visit_id", "event_id", "hostname", "browser", "os", "device", "screen",
          "language", "country", "region", "city", "url_path", "url_query", "utm_source", "utm_medium",
          "utm_campaign", "utm_content", "utm_term", "referrer_path", "referrer_query", "referrer_domain",
          "page_title", "gclid", "fbclid", "msclkid", "ttclid", "li_fat_id", "twclid", "lcp", "inp", "cls", "fcp",
          "ttfb", "event_type", "event_name", "tag", "distinct_id", "created_at", "job_id"]


def row(n, session, visit, **kw):
    base = dict.fromkeys(HEADER, "")
    base.update(website_id=OLD, session_id=session, visit_id=visit, event_id=f"00000000-0000-0000-0000-{n:012d}",
                hostname="example.com", browser="firefox", os="Windows 10", device="laptop", screen="1920x1080",
                language="en-US", country="US", region="US-NY", city="New York", url_path="/", event_type="1",
                created_at="2026-01-02 03:04:05", lcp=r"\N", inp=r"\N", cls=r"\N", fcp=r"\N", ttfb=r"\N", job_id=r"\N")
    base.update(kw)
    return base


def make_export(folder, rows, event_data=None, session_data=None):
    def text(header, items):
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=header, quoting=csv.QUOTE_ALL)
        w.writeheader()
        w.writerows(items)
        return buf.getvalue()
    files = {"website_event.csv": text(HEADER, rows),
             "event_data.csv": text(["website_id", "data_key"], event_data or []),
             "session_data.csv": text(["website_id", "data_key"], session_data or [])}
    for name, content in files.items():
        (Path(folder) / name).write_text(content, encoding="utf-8")


OPEN_DBS = []


def sqlite_db(with_site=True):
    db = sqlite3.connect(":memory:")
    OPEN_DBS.append(db)
    db.executescript('create table website(website_id text primary key);'
                     'create table "session"(session_id text primary key, website_id, browser, os, device, screen, '
                     'language, country, region, city, distinct_id, created_at);'
                     'create table website_event(event_id text primary key, website_id, session_id, visit_id, '
                     'created_at, url_path, url_query, utm_source, utm_medium, utm_campaign, utm_content, utm_term, '
                     'referrer_path, referrer_query, referrer_domain, page_title, gclid, fbclid, msclkid, ttclid, '
                     'li_fat_id, twclid, event_name, tag, hostname, lcp, inp, cls, fcp, ttfb, event_type);')
    if with_site:
        db.execute("insert into website values (?)", (NEW,))
    return db


def run_inserts(db, lines):
    for line in lines:
        if line.startswith("INSERT INTO"):
            db.execute(line.rstrip(";"))


def counts(db):
    return db.execute('select (select count(*) from website_event), (select count(*) from "session")').fetchone()


class ConverterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.rows = [row(1, S1, V1), row(2, S1, V1, event_type="2", event_name="it's a test", distinct_id="user'1"),
                     row(3, S2, V2, url_path="/pricing", page_title="O'Brien & Sons", created_at="2026-01-03 00:00:00")]
        make_export(self.dir, self.rows)

    def tearDown(self):
        while OPEN_DBS:
            OPEN_DBS.pop().close()
        self.tmp.cleanup()

    def test_counts_and_summary(self):
        lines, s = m.convert(self.dir, NEW)
        self.assertEqual((s["sessions"], s["events"], s["pageviews"], s["custom_events"]), (2, 3, 2, 1))
        self.assertEqual((s["first"], s["last"]), ("2026-01-02 03:04:05", "2026-01-03 00:00:00"))

    def test_import_is_complete_and_repeatable(self):
        lines, _ = m.convert(self.dir, NEW)
        db = sqlite_db()
        run_inserts(db, lines)
        self.assertEqual(counts(db), (3, 2))
        run_inserts(db, lines)                      # a second run must add nothing
        self.assertEqual(counts(db), (3, 2))
        orphans = db.execute('select count(*) from website_event e left join "session" s '
                             "on s.session_id = e.session_id where s.session_id is null").fetchone()[0]
        self.assertEqual(orphans, 0)

    def test_rows_go_to_the_new_website_only(self):
        lines, _ = m.convert(self.dir, NEW)
        self.assertNotIn(OLD, "\n".join(lines).split("\n", 2)[2])   # old id appears only in the comment line
        db = sqlite_db()
        run_inserts(db, lines)
        self.assertEqual(db.execute("select count(distinct website_id) from website_event").fetchone()[0], 1)

    def test_quotes_survive(self):
        lines, _ = m.convert(self.dir, NEW)
        db = sqlite_db()
        run_inserts(db, lines)
        self.assertEqual(db.execute("select event_name from website_event where event_type = 2").fetchone()[0], "it's a test")
        self.assertEqual(db.execute("select page_title from website_event where url_path = '/pricing'").fetchone()[0], "O'Brien & Sons")
        self.assertEqual(db.execute('select distinct_id from "session" where distinct_id is not null').fetchone()[0], "user'1")

    def test_nulls_not_empty_strings(self):
        lines, _ = m.convert(self.dir, NEW)
        db = sqlite_db()
        run_inserts(db, lines)
        self.assertEqual(db.execute("select count(*) from website_event where url_query = ''").fetchone()[0], 0)
        self.assertEqual(db.execute("select count(*) from website_event where lcp is not null").fetchone()[0], 0)

    def test_session_created_at_is_first_event(self):
        lines, _ = m.convert(self.dir, NEW)
        db = sqlite_db()
        run_inserts(db, lines)
        self.assertEqual(db.execute('select created_at from "session" where session_id = ?', (S1,)).fetchone()[0], "2026-01-02 03:04:05+00")

    def test_zip_and_folder_agree(self):
        archive = self.dir / "export.zip"
        with zipfile.ZipFile(archive, "w") as z:
            for name in ("website_event.csv", "event_data.csv", "session_data.csv"):
                z.write(self.dir / name, name)
        self.assertEqual(m.convert(archive, NEW)[0], m.convert(self.dir, NEW)[0])

    def test_files_written(self):
        lines, _ = m.convert(self.dir, NEW)
        m.write_files(lines, NEW, self.dir / "out")
        dry, real = [(self.dir / "out" / n).read_text() for n in ("import-dryrun.sql", "import.sql")]
        self.assertTrue(dry.rstrip().endswith("ROLLBACK;") and "COMMIT" not in dry)
        self.assertTrue(real.rstrip().endswith("COMMIT;") and "ROLLBACK" not in real)
        self.assertIn("DO $$", real)

    def test_stops_instead_of_losing_data(self):
        make_export(self.dir, self.rows, event_data=[{"website_id": OLD, "data_key": "plan"}])
        with self.assertRaisesRegex(m.ConversionError, "event_data.csv"):
            m.convert(self.dir, NEW)

    def test_bad_inputs(self):
        with self.assertRaises(m.ConversionError):
            m.convert(self.dir, "not-a-uuid")
        for bad in (row(9, S1, V1, event_id="oops"), row(9, S1, V1, event_type="3"),
                    row(9, S1, V1, created_at="yesterday"), row(9, S1, V1, country="USA"),
                    row(9, S1, V1, lcp="1; DROP TABLE x"), row(1, S1, V1)):
            make_export(self.dir, self.rows + [bad])
            with self.assertRaises((m.ConversionError, ValueError), msg=str(bad)):
                m.convert(self.dir, NEW)

    def test_main_reports_and_returns_codes(self):
        self.assertEqual(m.main([str(self.dir), NEW, str(self.dir / "o")]), 0)
        self.assertEqual(m.main([str(self.dir), "nope"]), 1)
        self.assertEqual(m.main([]), 2)


if __name__ == "__main__":
    unittest.main()
