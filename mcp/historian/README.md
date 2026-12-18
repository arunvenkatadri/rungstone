# Rungstone historian MCP server (optional, read-only)

> **⚠ Plant IT/OT approval is required before enabling this server.** It opens a
> connection from the engineering workstation to a historian or SCADA database.
> Even read-only queries add load and cross a network boundary that your site's
> OT security policy governs. Do not enable it on your own authority.

The full edition registers this server in its plugin manifest, so it starts with
the plugin, but it is **inert by default**: it offers no tools and connects to
nothing until you set **Historian connector config** in the plugin settings to a
config file with `"enabled": true`. Once enabled with an `odbc` or `opcua`
backend, it opens a network connection to the server you name (which can be a
PLC's built-in OPC UA server), and the data it returns goes to your AI
assistant's model provider like anything else the assistant reads.

## What it can do

- `list_tags`, `search_tags` - browse historian tag names.
- `latest` - the most recent sample of one tag.
- `query_range` - samples for up to 20 tags between two times. Large results are
  min/max downsampled so trips and spikes stay visible.

Backends:
- **sqlite**: a SQLite file, opened `mode=ro` with `PRAGMA query_only=ON`.
- **csv_dir**: a folder of CSV exports.
- **odbc**: SQL historian tables through `pyodbc` (install it yourself), connection opened `readonly=True`, which is a request the ODBC driver may or may not enforce; use a read-only database account.
- **opcua**: OPC UA current values and raw history through `asyncua` (install it yourself); reads only.

ODBC and OPC UA have not been tested against a live system in this release.

## What it cannot do

- It cannot write anything: no inserts, updates or deletes. The code has no write path.
- It never accepts SQL from the model. Queries are parameterized `SELECT`s built
  from the table and column names in your config, and those names are validated
  as plain identifiers.
- It never writes to a PLC, controller or server. With the `sqlite` or `csv_dir`
  backend it reads only the files you configure; with `odbc` or `opcua` it
  connects to the one server you name (which can be a PLC's built-in OPC UA
  server) and only reads.
- It does not monitor live. Each tool call is a one-off query.
- It never handles a login. ODBC connects through a system DSN that your IT team sets up in
  the OS ODBC manager; OPC UA sessions are anonymous. A config file that contains user,
  password, token or connection-string fields is refused. If your historian needs a login
  the DSN can't provide, export the data to CSV and use `csv_dir`.

## Enable it (after approval)

The connector ships with the plugin but stays **off**: until you complete these steps it offers
no tools and connects to nothing.

1. Get plant IT/OT approval. For ODBC, have IT set up a system DSN on a read-only account.
2. Copy `config.sample.json` somewhere outside the repo. Keep only the backend you use, set
   `"backend"`, and set `"enabled": true`. For SQLite and ODBC, set `time_format` to match the
   stored timestamps (`iso`, `iso_space`, `epoch_s` or `epoch_ms`). Do not put credentials in this file.
3. In Claude Code, open the Rungstone plugin settings (`/plugin`, select Rungstone, configure) and set
   **Historian connector config** to the path of your config file.
4. Restart the session. `/mcp` shows `rungstone-historian` with four read-only tools.

Clearing the config setting turns it off again.

## Limits

Defaults are 2000 points per series, 20 tags per query, 1,000,000 rows scanned,
and 500 tag names per listing. You can lower them under `limits`. The standard
library is the only requirement.
