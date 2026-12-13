# umami-cloud-to-selfhosted

Move your **Umami Cloud** history to a **self-hosted Umami**.

Umami Cloud lets you export a website's data as CSV, but self-hosted Umami has no import button. This
small Python script turns the Cloud export into a SQL file that you run once against your own Postgres
database. It never connects to a database itself, has no dependencies, and gives you a **dry run that
undoes itself** before anything is kept.

> Unofficial. Not affiliated with or endorsed by Umami Software. "Umami" is their project name, used here
> only to say what this works with.

## Quick start

```
python umami_cloud_to_sql.py  export.zip  YOUR-NEW-WEBSITE-ID  out
```

This writes `out/import-dryrun.sql` (adds the rows, shows the counts, then rolls back) and
`out/import.sql` (the same, ending in commit). Run the dry run first, then the real one.

**Read [howto.md](howto.md) before you run anything.** It covers the export, taking a backup, the dry run,
what is and is not imported, undoing it, and troubleshooting.

## What it does

- Imports pageviews and custom events and the visitor sessions behind them.
- Writes everything to the one website ID you give it.
- Only adds rows; rows that already exist are skipped, so running it twice is harmless.
- Stops with a message, and writes nothing, if the export holds something it cannot import safely
  (for example event properties).

## Tested on

An export from Umami Cloud (December 2026) imported into self-hosted **Umami v3.5.1** on **Postgres 16**.
Umami's table layout can change between releases, so always do the dry run.

```
python -m unittest discover -s tests -v
```

The tests use an invented export and check the generated SQL on SQLite. They cannot prove that Postgres
accepts it; that is what the dry run is for.

## Licence

MIT, see [LICENSE](LICENSE). No warranty. You run the SQL against your own database.
