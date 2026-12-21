# Seasonarr

[![Test and publish](https://github.com/taylorcjensen/seasonarr/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/taylorcjensen/seasonarr/actions/workflows/ci.yml) · [Container image](https://github.com/taylorcjensen/seasonarr/pkgs/container/seasonarr) · [Releases](https://github.com/taylorcjensen/seasonarr/releases)

Use Radarr and Sonarr tags to put media on an annual schedule. For example, add `christmas` to a movie. Seasonarr monitors it and looks for a missing file from November 15 through January 5. After that, it unmonitors the movie and removes the file **only if it can verify that it acquired it**. The movie and its tags stay in Radarr for next year.

**No matching tag, no changes.** Seasonarr does not select titles, clean up disk space, or delete files just because they have a tag. It runs as a CLI or scheduled container. It needs no web UI, exposed ports, or media mounts.

> [!IMPORTANT]
> A Sonarr tag applies to the **whole series**. Seasonarr can search for every missing, aired episode that you have set to monitored. It does not identify holiday episodes. Select the episodes in Sonarr first. Do not tag a series that needs normal year-round monitoring.

## Quick start

The [Compose file](compose.yaml) uses `ghcr.io/taylorcjensen/seasonarr:latest` for Linux on AMD64 and ARM64. To pull the image directly:

```sh
docker pull ghcr.io/taylorcjensen/seasonarr:latest
```

1. Save `compose.yaml` in a new directory. In that directory, create a private configuration directory. The container user must be able to read and write it.

   ```sh
   mkdir -m 700 config
   printf 'SEASONARR_UID=%s\nSEASONARR_GID=%s\n' "$(id -u)" "$(id -g)" > .env
   docker compose run --rm seasonarr config create
   ```

2. Edit `config/seasonarr.yml`. Set the URLs and API keys. Remove any service that you do not use. Use addresses that the container can reach. The example hostnames require a shared Docker network. Do not include `/api/v3` in a URL.
3. Set `TZ` and `CRON_SCHEDULE` in `compose.yaml`. The example runs at 03:00 in `America/Chicago`. Use a five-field cron expression.
4. In Radarr or Sonarr, add a matching tag to one test entry. Check for existing tags with the same names. Choose different names in the file if necessary.
5. Validate the file, then preview the changes. The preview reads the APIs and local state. It does not run indexer searches, submit downloads, or write changes.

   ```sh
   docker compose run --rm seasonarr config validate
   docker compose run --rm seasonarr sync --preview
   ```

6. If the preview is correct, start the service. **This runs a live sync immediately**, then at each scheduled time. Check the log.

   ```sh
   docker compose up -d
   docker compose logs -f seasonarr
   ```

If you start the service without a file, it creates a template and waits. It does not overwrite an existing file. It reads the configuration again at each sync.

## Configuration

The [generated file](seasonarr/default.yml) includes these editable examples. Seasonarr does not add them back if you remove them.

| Tag | First day | Last day |
| --- | --- | --- |
| `christmas` | Nov 15 | Jan 5 |
| `halloween` | Oct 1 | Nov 2 |
| `thanksgiving` | Nov 1 | Dec 1 |
| `valentines` | Feb 1 | Feb 16 |

For example, to use only the `special-night` tag from October 14 through December 11, use this file:

```yaml
radarr:
  movies:
    base_url: http://radarr:7878
    api_key: YOUR_RADARR_API_KEY
sonarr:
  tv:
    base_url: http://sonarr:8989
    api_key: YOUR_SONARR_API_KEY
seasons:
  special-night:
    start: "10-14"
    end: "12-11"
```

- Use `MM-DD` for both dates. Both days count. A range can cross New Year. Equal dates select one day. Dates use the local time zone.
- Use letters, numbers, and hyphens for tags. Matches ignore case but require the full name. No prefix is necessary. If several tags match, any active range keeps the entry in season.
- Add more named instances under `radarr` or `sonarr` as necessary. All instances use the same calendar. Do not list the same server under multiple addresses.
- Use a literal value, `api_key: !secret movies_key` with a `movies_key` entry in `/config/secrets.yml`, or `api_key: !env RADARR_API_KEY` with that variable passed to the container. The same options apply to `base_url`. Keep configuration files private. Use HTTPS outside trusted networks.
- The template references [schema.json](schema.json) for editors that support YAML schemas. For the YAML language server, add `!secret scalar` and `!env scalar` to `yaml.customTags` if you use these references.

## What a sync can change

| Condition | Result |
| --- | --- |
| No configured tag, or `seasonarr-keep` present | Leave the entry and files alone. Discard any local ownership record for it on a live sync. |
| In season | Monitor the movie or series. Search for missing available movies or missing monitored episodes that have aired. Skip queued downloads. |
| Out of season | Unmonitor the movie or series, even if a file was already present. Remove only verified Seasonarr files. |
| Invalid configuration | Stop before syncing. |

To keep a file, remove the matching tags or add `seasonarr-keep`. Leave the change in place through a live sync. Seasonarr does not restore previous monitoring settings or cancel downloads. Set monitoring in Radarr or Sonarr as necessary. Removing a season from the file also stops management if no other season matches.

Seasonarr uses the v3 APIs. It requests an approved release that maps to one movie or one episode. It skips season packs and multi-episode releases. It does not change episode monitoring flags. If Sonarr automatically unmonitors deleted episodes, check that setting before you rely on annual returns.

### How deletion works

Seasonarr records a confirmed grab in `/config/state.sqlite3`. It checks the release, download ID, import history, library entry, file ID, path, size and date added. It checks the current tags and file again before it asks Radarr or Sonarr to delete a file. **It never asks either app to delete a movie or series entry.**

- Files already present, independent downloads, and unrelated upgrades are not adopted. Missing history, inconsistent metadata, or a shared episode file can prevent cleanup. Some download clients do not supply enough information for ownership checks.
- A lost database does not grant ownership of existing files. A damaged database stops the sync. Keep `/config` on persistent local storage and run only one scheduler for each library.
- The checks use API metadata, not file contents. The APIs cannot make the final check and deletion atomic. Avoid concurrent edits or competing automation on the same entries. Use the recycle bin in Radarr and Sonarr if you need recovery.

## CLI

Run `docker compose run --rm seasonarr` followed by a command:

```text
config create          Create seasonarr.yml without overwriting an existing file
config validate        Check configuration without connecting to servers
sync --preview         Show the current plan
sync radarr --preview  Check Radarr only
sync sonarr            Apply changes to Sonarr only
sync                   Apply changes to all configured instances
serve                  Sync at startup and on CRON_SCHEDULE
```

For a local installation on Linux or macOS, use Python 3.12 or later. Run `uv sync --frozen`, then `uv run --frozen seasonarr --config-dir ./config sync --preview`. Outside Docker the default directory is the current directory or `SEASONARR_CONFIG_DIR`.

## Development and releases

Run `uv run --frozen python -m unittest discover -s tests -v`. The tests do not require a live library. If dependencies change, update `uv.lock` and run `uv export --no-dev --no-emit-project --frozen --output-file requirements.txt`.

[GitHub Actions](.github/workflows/ci.yml) tests pull requests and pushes to `main`. A version tag such as `v0.1.0` or a published GitHub release for that tag triggers the image build after the tests pass. Stable images have tags `v0.1.0`, `0.1.0`, and `latest`. Use a suffix such as `-rc.1` for prereleases to leave `latest` unchanged. Use a new version for each build.
