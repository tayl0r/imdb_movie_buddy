# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Movie torrent acquisition pipeline: scrape IMDB for movie metadata → curate watch lists via web UI → search & download torrents from IPTorrents → upload to ruTorrent server with auto-categorization (Kids vs Regular).

## Architecture

### Data Pipeline

```
scrape_imdb.py → data/*.json → index.html (browse/select) → lists/want_to_watch.csv
                                                                       ↓
                                              download_all.py → search_iptorrents.py → torrents/*.torrent
                                                                                              ↓
                                              copy_watchlist_torrents.py → torrents/want_to_watch/
                                              upload_rutorrent.py → ruTorrent server
```

### Scripts

- **`imdb_utils.py`** — Shared IMDB library: HTTP fetching, `__NEXT_DATA__` JSON extraction, movie item parsing. Used by all three scraper scripts.
- **`scrape_imdb.py`** — Scrapes IMDB top 50 most-voted movies per year (1980–2025). Writes `data/{year}.json`. Skips existing years.
- **`scrape_imdb_list.py`** — Scrapes a custom IMDB list URL → `lists/{name}.csv`
- **`lookup_imdb.py`** — Enriches a CSV with full IMDB metadata for movies not already in `data/`
- **`search_iptorrents.py`** — Searches IPTorrents for a movie, ranks results (prefers smallest 1080p x265 under 4 GB), downloads `.torrent` file. Also supports `--csv` batch mode.
- **`download_all.py`** — Batch wrapper: loops `want_to_watch.csv`, skips already-downloaded, calls `search_iptorrents.py` for each
- **`copy_watchlist_torrents.py`** — Copies torrents matching `want_to_watch.csv` into `torrents/want_to_watch/`
- **`upload_rutorrent.py`** — Uploads `.torrent` files to ruTorrent. Auto-categorizes: Animation/Family/Comedy + G/PG → Kids Movies, else → Movies. Tracks uploaded files in `torrents/.uploaded`.
- **`torrent_sizes.py`** — Parses `.torrent` files to show download sizes. Defaults to `torrents/want_to_watch/`, accepts custom directory arg. Useful for checking total disk space needed.
- **`torrent_utils.py`** — Shared library: `title_matches()` and `find_matching_torrent()` used by `download_all.py`, `copy_watchlist_torrents.py`, and `search_iptorrents.py`
- **`server.py`** — Dev HTTP server (port 8000) with `POST /save-csv` and `GET /api/lists` endpoints
- **`slack_bot.py`** — Slack bot (socket mode) exposing `/torrent Movie [year]` (and DMs). Searches IPTorrents, shows the best match with Download/Show-All buttons, then downloads + uploads to ruTorrent with auto-categorization. Restricted to `SLACK_ALLOWED_USER`. Deployed to the VPS (see Deployment).
- **`imdb_lookup.py`** — Looks up a single movie's IMDB metadata (genres, certificate) for categorization; checks local `data/` first, then the live IMDB API. Used by `slack_bot.py`.
- **`error_tracking.py`** — GlitchTip error tracking for `slack_bot.py` (sentry-sdk 2.x), and the scrub every report passes before it leaves: no frame variables, no request bodies, no trace headers to other hosts, every URL cut to its origin (scheme, host, port). Does nothing without `GLITCHTIP_DSN`. Its leak test is `tests/test_error_tracking.py`.
- **`env_utils.py`** — Shared `.env` loader. Reads the `.env` file then overlays real environment variables (so the same code works locally and in containers where secrets are injected as env vars).
- **`index.html`** — Single-file frontend (HTML + CSS + vanilla JS, no build step). Scrollable grid of movies, filtering, detail popups, CSV export/save.

## Common Commands

```bash
python3 scrape_imdb.py                          # Scrape IMDB (incremental, skips existing years)
python3 scrape_imdb_list.py "<imdb-list-url>"    # Scrape custom IMDB list → CSV
python3 lookup_imdb.py lists/some_list.csv       # Enrich CSV with IMDB metadata

python3 server.py                                # Serve web UI at http://localhost:8000

python3 search_iptorrents.py "Movie Name" 2024   # Search + download single torrent
python3 download_all.py                          # Batch download all missing from want_to_watch.csv
python3 copy_watchlist_torrents.py               # Copy matched torrents to want_to_watch/
python3 upload_rutorrent.py                      # Upload new torrents to ruTorrent
python3 torrent_sizes.py                          # Show sizes of torrents in want_to_watch/
```

## Local checks

**Local checks: `./verify.sh`.** It installs `requirements.txt` into a throwaway venv, then imports every root module, which also compiles it, `slack_bot.py` included with `slack_bolt` stubbed, so a syntax error or a broken import between the repo's own modules fails it. Then it runs `tests/` (stdlib `unittest`): the leak test drives `slack_bot.py`'s own handlers, on a real Bolt app, into errors, and checks that what reaches a local stand-in for GlitchTip holds none of the test's fake secrets. Run it before calling a PR ready: no workflow runs on pull requests. The deploy runs the same command before it builds, so a red check stops the deploy. It needs `python3` and PyPI, and no credentials. Keep a new script's work under `if __name__ == "__main__":`, since verify runs every module's top level for real, with the checkout's `.env` (a script that exits at import fails it). A new third-party module goes in `requirements.txt`, pinned with `==` and the hashes of all its files (`curl -s https://pypi.org/pypi/<name>/<version>/json | jq -r '.urls[].digests.sha256'`), along with every package it pulls in, each a release at least 7 days old (vps's `DEPLOY.md` § Dependency cooldown); Dependabot keeps the pins current. pip refuses a package with no pin or no hash there. Don't copy the hash its error prints: that's only the file for your machine, and the image may need another. The import check stubs `slack_bolt`, whose `App` refuses to start without a token: if `slack_bot.py` starts using a new name from it at import, add it to the stubs (each module is its own `sys.modules` entry, spec'd to the names used).

## Key Implementation Details

- **Python scripts use stdlib only** (`urllib.request`, `json`, `csv`, `re`, `base64`) — the exceptions are the Slack bot's: `slack_bot.py` needs `slack_bolt`, and `error_tracking.py` needs `sentry-sdk` (see `requirements.txt`).
- **Credentials** live in `.env` (gitignored): `IPTORRENTS_COOKIE`, `RUTORRENT_URL`, `RUTORRENT_USERNAME`, `RUTORRENT_PASSWORD`, plus for the Slack bot `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN`, `SLACK_ALLOWED_USER`, and for its error tracking `GLITCHTIP_DSN` (on the server only: without a DSN, local runs never report). See `.env.example`.
- **Error tracking** (`error_tracking.py`): GlitchTip gets the bot's unhandled errors (a listener's, through `handle_uncaught_error`'s `logger.exception`, and a crash) and every `logging` record at ERROR or above. A `print` never reaches it. So a new caught failure that nothing else surfaces (no Slack reply, no Kuma alert) logs at ERROR, not only a print. A log line's report groups by its logger and its message with UUIDs masked (a fingerprint the scrub sets), so a line carrying an id, like slack_sdk's socket-mode session id, makes one issue, not one per line. `sentry-sdk` stays on 2.x (Dependabot skips its majors): 3.0 removed options the scrub sets, and a 3.x install fails the leak test and the bot's start.
- **Torrent matching** (`torrent_utils.py`): normalizes `&`/`+` → `and`, strips punctuation from both sides, filters `and` as a stopword, tries compact (spaceless) matching for concatenated names, supports year ±1 fuzzy matching (exact year preferred).
- **Torrent ranking** (`search_iptorrents.py:rank_results`): prefers 1080p over 720p. Within each resolution: smallest x265 under 4 GB → smallest x264 under 4 GB → largest other under 4 GB.
- **Deduplication** at every stage: scraper skips existing years, `download_all.py` skips existing torrents, `upload_rutorrent.py` tracks uploaded files in `.uploaded`.
- **Rate limiting**: all scrapers sleep 1s between requests.
- **Frontend**: no build system, edit `index.html` directly. localStorage keys: `imdb_want_to_watch` (selections), `imdb_filters` (filter state). Genre filtering = AND logic, rating filtering = OR logic.

## Deployment (Slack bot)

The Slack bot runs on the shared VPS (`107.172.161.177`, see `../vps/DEPLOY.md`) as a
single Docker container.

- **Socket mode**, so it's a background worker, *not* an HTTP service: it dials out to
  Slack over a websocket. No Traefik labels, no subdomain, no exposed ports, no volumes.
- **Single instance only.** Two socket-mode bots sharing the same tokens would split
  Slack events between them — so there is **no dev/prod split** and no `prod` branch.
- **CI/CD**: pushing to `main` runs `.github/workflows/deploy.yml`: `guard` (vps's template
  job), then `test` (`./verify.sh` on Python 3.12), then `build`, which builds and pushes
  `ghcr.io/tayl0r/imdb_movie_buddy:latest`, then `deploy`, which redeploys `torrent-bot`
  through the VPS deploy gate (see `../vps/DEPLOY.md` § "How a deploy reaches the server").
- **Base image**: pinned by digest in the `Dockerfile`. Dependabot bumps the digest, within Python 3.12; a new
  Python version is a task, changing the `Dockerfile` and `deploy.yml`'s test job together.
- **On the server**: `/opt/apps/torrent-bot/` holds `docker-compose.yml` and a
  hand-created `.env` (never committed). The compose file sets `DEPLOY_ENV: production`,
  the errors' environment in GlitchTip; never set it in a `.env`. The `.env` provides all
  credentials, injected into the container as environment variables via `env_file:` (read
  by `env_utils.load_env`), including `GLITCHTIP_DSN` (the `torrent-bot-api` GlitchTip
  project's).
  The bot prints `Error tracking: on` (or `off`) as it starts.
  It logs the socket-mode client's connects and closes, with their reasons, at INFO (`slack_sdk.socket_mode`).
- **Deploy secrets**: `VPS_HOST`, `VPS_DEPLOY_USER` and `VPS_DEPLOY_KEY`, in the repo's `vps`
  environment. Only `deploy/rotate-key.sh torrent-bot`, run from a vps checkout, sets or
  rotates them; never set them by hand.
- **Deploys go only through the deploy gate.** The deploy job is `tayl0r/vps-deploy`'s
  workflow, and guard and the build run vps-deploy's commit check
  (`tayl0r/vps-deploy/commit-check`). Both are pinned by full commit SHA. The deploy job logs
  in with the `VPS_*` secrets and can only redeploy this app: the server picks the image from
  its own compose and the migration from the vps app manifest, so never pass either from the
  workflow. Pin both only at a release tag's commit on vps-deploy's `main`, and never add
  another way of SSHing to the server. A failed deploy says why in the job log's `VPS deploy`
  error, and on the gate's `deploy-gate:` line when the gate ran. Exit 2 (refused) also pages
  Taylor as a possible leaked deploy key, so find out why before re-running it.

```bash
# Logs / status / restart (admin key)
ssh root@107.172.161.177 "cd /opt/apps/torrent-bot && docker compose logs -f"
ssh root@107.172.161.177 "docker ps --filter name=torrent-bot"
ssh root@107.172.161.177 "cd /opt/apps/torrent-bot && docker compose restart"
```

This repo has no `prod` branch (one instance, deployed from `main`). If one is added, its first push may be refused, since `main` holds old merge commits (vps's `DEPLOY.md` (tayl0r/vps) § GitHub repo settings (every repo)), and this applies to it:

**`prod` is fast-forward only.** Promote with `git fetch origin && git push origin origin/main:refs/heads/prod` (GitHub's `main`, not your local one). Push nothing else to `prod`: no direct commit, `git revert`, force push, merge commit or PR with base `prod`. If GitHub refuses a push to `prod`, or `guard` says the commit isn't on `main`, stop and tell Taylor: the fix is his call, though your gh login could do it (vps's `DEPLOY.md` (tayl0r/vps) § GitHub repo settings (every repo)). A gate exit 2 follows the deploy-gate rule.
