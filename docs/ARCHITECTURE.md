# Spoolix architecture

Both application modes enter the same runtime. The local API claims its loopback
port before starting recovery. The desktop runs asyncio on a dedicated thread
and delivers ordered event batches to Qt at up to 15 Hz. The headless process
uses the same queue without importing Qt.

## Data flow

1. The desktop submits a download specification through its bridge. A browser
   request travels through Native Messaging and the authenticated HTTP API.
2. CoreManager stores the request and admits queued downloads by priority, time
   window, host policy and available slots.
3. Protocol adapters execute each download. The HTTP engine writes independent
   ranges into one partial file. After a flush and fsync, the core commits a
   complete segment map in SQLite.
4. The core verifies the staged bytes, closes file handles and publishes the
   result. The desktop and authenticated event stream receive progress and
   lifecycle changes.

## Recovery

Interrupted transfers return to the queue. Resume requires a matching remote
identity. A changed resource invalidates stale segments. Expired links can be
replaced through **Refresh URL**. Explicitly paused downloads stay paused.

A checkout's existing `data/downloads.db` has priority. Otherwise the default
is `~/.spoolix/spoolix.db`, falling back to `~/.idm/prism.db` when only that
history exists. The earlier settings key remains readable. Before upgrading
a v1 database, Spoolix takes a timestamped SQLite backup including committed
WAL pages. Use `--database` to disambiguate multiple histories.
