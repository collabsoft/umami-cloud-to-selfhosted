# Move your Umami Cloud history to a self-hosted Umami

Umami Cloud lets you export a website's data as CSV, and self-hosted Umami has no import button. This
small script bridges the gap: it reads the Cloud export and writes a SQL file you run once against your
own Postgres database. Nothing is sent anywhere, and the script never connects to a database itself.

**Worked for:** an export from Umami Cloud in December 2026 (114 events, 11 sessions) into a self-hosted
**Umami v3.5.1** on **Postgres 16**, run through Coolify's database terminal. Other versions may work, but
Umami's table layout can change between releases, so always do the dry run first.

## What you need

- Python 3 on any computer (tested on 3.13). No packages to install.
- Your export from Umami Cloud (a `.zip`).
- A self-hosted Umami you can sign in to, and a way to open a `psql` prompt on its database
  (Coolify's database **Terminal** tab, `docker exec -it <db container> psql ...`, or `psql` from your own machine).
- A way to take a **database backup** before the real import.

## Step 1: export from Umami Cloud

1. Sign in to Umami Cloud, open **Account**, then the **Data** tab, then **Export**.
2. Pick the website and a date range. Exports are one website at a time.
3. Umami emails you a download link. Download the `.zip` and leave it as it is.

The export contains your visitors' browser, country and city details. Keep it private, **do not commit it to
git**, and delete it when you are done.

## Step 2: create the website in your own Umami

1. Sign in to your self-hosted Umami and add the website (**Settings, Websites, Add website**).
2. Open it and copy its **Website ID** (a long value like `11111111-2222-3333-4444-555555555555`).

If you are keeping the same site name, this is a new ID. The old Cloud ID is not reused.

## Step 3: make the SQL files

```
python umami_cloud_to_sql.py  PATH-TO-EXPORT.zip  YOUR-NEW-WEBSITE-ID  out
```

It prints a summary: how many events and sessions, the date range, and the old Cloud website ID.
Check that the numbers look like what you expect. It writes two files into `out/`:

| File | What it does |
|---|---|
| `import-dryrun.sql` | Adds the rows, shows the counts, then **ROLLBACK** (undoes everything) |
| `import.sql` | The same inserts, ending in **COMMIT** |

If anything in the export looks wrong, the script stops with a message and writes nothing.

## Step 4: back up the database

Do this every time, even though the import only adds rows. In Coolify: the database service, **Backups**,
**Backup Now**. Otherwise use `pg_dump`.

## Step 5: dry run

1. Open a `psql` prompt on the Umami database. In a container where the standard variables are set:
   ```
   psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"
   ```
2. Open `import-dryrun.sql`, copy **all** of it, and paste it into the prompt.
3. It ends with one row of counts (`events_now`, `sessions_now`). They should match the summary from Step 3.
   Nothing is kept, because the file ends with ROLLBACK.

## Step 6: real import

Repeat Step 5 with `import.sql`. The counts you see afterwards are real. Running it a second time adds
nothing, because rows that already exist are skipped.

## Step 7: check the dashboard

Open the website in Umami and **set the date range** to cover the old data. The default "today" view will
not show it.

## What it does and does not do

**Imported:** pageviews and custom events (`website_event`), and a `session` row for every visitor session
(browser, OS, device, screen, language, country, region, city, distinct ID). A session's start time is its
first event.

**Not imported (yet):**
- Event properties (`event_data.csv`) and session properties (`session_data.csv`). If either file has rows,
  the script **stops** rather than lose them. Say so in an issue if you need this.
- Reports, goals, teams, shared links, other websites. Export and import each website separately.
- Anything newer than your export. Run a fresh export if you want to fill a gap.

**Assumptions:**
- Timestamps in the export are UTC, as Umami Cloud writes them.
- Everything goes onto the one website ID you give. The old Cloud ID is only printed.
- Visitors keep their original session IDs. If you also kept collecting on the new site during the same
  period, those visitors simply appear as separate sessions.

## Undoing it

The import only adds rows, so the clean undo is to restore the backup from Step 4. If you did not take one,
the imported rows are the ones on your new website ID dated before you started collecting there; delete
them by that ID and date range, carefully, in a transaction you can roll back.

## If something goes wrong

| Message | Meaning |
|---|---|
| `That website id is not in this database: nothing was imported` | The ID you gave is not a website in this database. Copy it again from the website's settings. |
| `event_data.csv has N rows` | Your export has event properties. See "Not imported". |
| `<column> is N characters, the limit is M` | A value is longer than Umami's column. The message shows which one. |
| `relation "website_event" does not exist` | You are connected to the wrong database. |
| `column "..." does not exist` | Your Umami's tables differ from v3.5.1. Do not force it; open an issue with your Umami version. |

## Tests

```
python -m unittest discover -s tests -v
```

The tests use an invented export, run the generated SQL against SQLite, and check counts, repeat runs,
quoting and the safety stops. They cannot prove Postgres accepts the SQL, which is what the dry run is for.

## Licence

MIT, see `LICENSE`. No warranty. You run the SQL against your own database, so read the dry-run output
before committing.
