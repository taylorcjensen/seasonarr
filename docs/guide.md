# Seasonarr user guide

[Quick start](../README.md#quick-start) · [Troubleshooting](#troubleshooting) · [Commands](#commands) · [File removal](#how-file-removal-works)

## Upgrading from v0.2

Your existing dates and tags still work. Live syncs now create missing season tags in each app. They never assign or remove a tag on a title. If one server is down, Seasonarr continues with healthy servers and reports a failed run.

1. Run `docker compose stop seasonarr`.
2. Run `docker compose pull seasonarr`.
3. Run `docker compose run --rm seasonarr doctor`.
4. Run `docker compose run --rm seasonarr sync --preview`. Check removals and new tags.
5. When ready, run `docker compose up -d seasonarr`. This runs a live sync immediately.

## Upgrading from v0.1

**Existing files are no longer protected by their download history.** A configured tag authorizes off-season removal. This includes previously imported files and replacements. Seasonarr no longer uses a database.

1. Stop the scheduler with `docker compose stop seasonarr`.
2. Pull the new image with `docker compose pull seasonarr`.
3. Run `docker compose run --rm seasonarr sync --preview`. Review all seasonal tags, **including those in season today**. Their files may be removed after the season ends.
4. For anything you want to keep, add `seasonarr-keep` or remove its seasonal tags. Repeat the preview.
5. If `config/state.sqlite3` exists, move it out of the config directory. For example, run `mv -i config/state.sqlite3 ./seasonarr-v0.1.sqlite3`. The new version checks only for this filename and blocks live syncs while it is present. It never reads the old database.
6. When you’re ready, run `docker compose up -d --force-recreate seasonarr`. The first live sync starts immediately.

## Troubleshooting

Run `docker compose run --rm seasonarr sync --preview` from the folder that contains `compose.yaml`. Check the output for each app. The preview reads your settings and library but makes no changes.

| What you see | What to check |
| --- | --- |
| Missing configured tags | The next live sync creates them. To include a title, assign the tag in Radarr or Sonarr. If you see unknown tag references, resolve stale tags in that app first. |
| `exceeds max_deletions` | Check the tag assignments and [server limit](#limits-for-each-server). No off-season cleanup ran on that server. |
| `0 matching entries` | Check the tag on the movie or series itself. The name must match a key under `seasons:`. The `seasonarr-keep` tag excludes the title. |
| A match, but no action | Seasonarr only lists necessary changes. A movie may already be available, queued, or unmonitored outside its season. Check the dates and time zone. |
| `HTTP 401` or `HTTP 403` | Check the API key for that app. If you use a proxy, check that it allows the API request. Don’t post the key in a support request. |
| `URLError`, a redirect, or `unexpected application` | Check the address, port, and any URL prefix. Use the [address the container can reach](#connecting-to-radarr-and-sonarr). |
| A search but no download | Seasonarr asks Radarr or Sonarr to search. Check that app’s availability settings, episode monitoring, quality profile, indexers, queue, and history. |
| `keep file` with `download in progress` | Seasonarr found a queue entry. It checks again at the next sync. |
| `Upgrading from v0.1` | Follow the [upgrade instructions](#upgrading-from-v01) before running a live sync. |
| `another sync is already running` | Wait for the current sync to finish. Run only one scheduler per library. |
| `PermissionError` | Check that the user in `compose.yaml` can read the settings and access the `config` directory. Only creation of the settings file requires write access. The [quick start](../README.md#quick-start) sets this user in `.env`. |

To get help, [open an issue](https://github.com/taylorcjensen/seasonarr/issues/new). Include what you expected, the versions of your apps, and relevant log lines. Remove API keys, private addresses, and personal paths first.

## Connecting to Radarr and Sonarr

Use the [starter file](../seasonarr/default.yml) for both apps. Remove an unused app and its indented settings. At least one app is required. Configuration validation checks the file, not the connection. Run `doctor` to check the connection, schedule, time zone, tags and recycle bin. It also checks if Sonarr automatically stops monitoring deleted episodes. Warnings do not change the exit code.

| Where the app runs | Example `base_url` |
| --- | --- |
| Another computer, or a host with a port available on your home network | `http://192.168.1.50:7878` |
| A container named `sonarr` on the same Docker network as Seasonarr | `http://sonarr:8989` |
| An HTTPS server with a URL prefix | `https://media.example.org/radarr` |

Replace these examples with your own addresses. The supplied [Compose file](../compose.yaml) does not automatically join another stack’s network. Use the server’s network address and published port if the containers are on separate networks. There’s no need to expose an app to the internet.

Use the final address, without `/api/v3`. Seasonarr adds that path and does not follow redirects. Use HTTPS outside trusted networks.

### More than one library

Add a name for each server under `radarr:` or `sonarr:`. Here, both movie libraries use the same dates. Only tagged movies in each library are affected.

```yaml
radarr:
  movies:
    base_url: http://radarr:7878
    api_key: !secret movies_key
  movies-4k:
    base_url: http://radarr-4k:7878
    api_key: !secret movies_4k_key

seasons:
  halloween:
    start: "10-01"
    end: "11-02"
```

Instance names identify each app in the logs. Don’t list the same server twice, even with different hostnames. Each instance has its own limits. If one is unreachable, the others still run. The command returns a nonzero exit code if any instance fails.

### Limits for each server

Both settings are optional. Add them next to the API key on the server you want to limit.

```yaml
radarr:
  movies:
    base_url: http://radarr:7878
    api_key: !secret movies_key
    max_deletions: 10
    search_delay_seconds: 5
```

- **`max_deletions`** counts files, not titles or episodes. The default is unlimited. With the example above, a plan to delete 11 files skips **all** off-season work on this server, including unmonitoring. It does not remove the first 10. In-season work can continue. A limit of `0` blocks any cleanup plan that includes a deletion. To unmonitor without deleting, use [`delete: false`](calendar.md#search-and-deletion) instead.
- **`search_delay_seconds`** pauses between live search requests on this server. Use a whole number of seconds. The default is `0`. Previews never pause. A Sonarr request can include multiple episodes.

The limit checks the plan before cleanup. If an API call fails during cleanup, previous changes are not rolled back.

### Keeping API keys private

You can enter keys directly in `config/seasonarr.yml`. You can also use either of these options for `api_key` or `base_url`:

- **Separate file:** For the example above, create `config/secrets.yml` next to `seasonarr.yml` and replace both placeholders:

  ```yaml
  movies_key: YOUR_MOVIES_API_KEY
  movies_4k_key: YOUR_4K_API_KEY
  ```

- **Environment variable:** Set `api_key: !env RADARR_API_KEY` in `seasonarr.yml`. Pass the value into the container by adding `RADARR_API_KEY: "${RADARR_API_KEY}"` under `environment:` in `compose.yaml`. Set the variable in your shell or Compose `.env` file.

Keep all files with keys private. The [YAML schema](../schema.json) provides editor hints. If you use the YAML language server, add `!secret scalar` and `!env scalar` to `yaml.customTags` for these optional references.

## Schedules and tags

- Use letters, numbers, and hyphens. Tag names match in full and ignore case. `christmas` does not match `christmas-kids`.
- Use quoted `"MM-DD"` dates. The first and last day both count. Equal dates select one day. A start date later than the end date continues into the next year.
- Each sync uses the current local date. If a title has several matching tags, one active season is enough to keep it in season.
- The starter seasons are examples. Seasonarr doesn’t add them back if you delete them. Removing the last matching season stops management for that title. `seasonarr-keep` overrides all seasons.
- Seasonarr changes monitoring for a **whole series**, not individual episode flags. In Sonarr, choose which episodes to monitor before you tag a series. If Sonarr automatically unmonitors deleted episodes, those episodes may not return next year.

See [season calendars](calendar.md) for multiple date ranges, public holidays and the `search` and `delete` switches. A missing or ambiguous holiday stops the sync before any changes. Use [notifications](notifications.md) to get a summary of live changes and errors.

### Change the run time

Set `TZ` and `CRON_SCHEDULE` in `compose.yaml`. For example, to run at 6 AM in New York:

```yaml
environment:
  TZ: America/New_York
  CRON_SCHEDULE: "0 6 * * *"
```

The five fields are minute, hour, day of month, month, and day of week. Run `docker compose up -d` to apply Compose changes. **Starting the service with an existing configuration runs a live sync immediately.** Without a settings file, the service creates one and waits for the next run.

Changes to `config/seasonarr.yml` take effect at the next sync without a restart. If you want to review changes before they take effect, stop the scheduler first with `docker compose stop seasonarr`. Run a preview, then start the service again when you’re ready.

## How file removal works

Each sync evaluates the tags and dates again. No previous run or download record is required.

| Current state | Default action |
| --- | --- |
| No configured tag, or `seasonarr-keep` is present | Leave monitoring and files alone. |
| At least one matching season is active | Enable monitoring. Ask Radarr to search for an available missing movie or Sonarr to search for missing, aired, monitored episodes. Skip queued items. |
| All matching seasons are inactive | Disable monitoring. Ask the app to delete the current movie file or all episode files for the tagged series. Keep the library entry and tags. |

If any matching season has `delete: false`, the files stay. To request a search, at least one active season must allow searches.

**Off-season removal applies on the first run and every run after that.** It includes files you imported yourself, upgrades, late arrivals, and files on already unmonitored titles. A Sonarr file that contains several episodes is removed once. Even unmonitored episodes in a tagged series lose their files, but Seasonarr does not request them when the season returns.

Before deletion, Seasonarr checks the library entry, configured tags, local date, file association, and queue. A pending download delays removal. Seasonarr does not cancel downloads. It requests deletion by file ID through the app, never by filesystem path.

**To keep a title**, add `seasonarr-keep` or remove every matching tag before cleanup. Leave it that way for as long as you want to keep the files. Set monitoring in the original app as needed. Seasonarr cannot restore a deleted copy or guarantee that a new copy will be available.

Keep your YAML files on persistent storage. Once they exist, you can mount the config directory read-only. Invalid settings stop the sync.

The checks use API metadata, not file contents. The final check and deletion are separate requests. Avoid competing automation or simultaneous edits on the same titles. Configure a recycle bin in Radarr or Sonarr if you want a recovery option.

## Commands

From your Compose directory, run `docker compose run --rm seasonarr` followed by a command. For example, `docker compose run --rm seasonarr sync sonarr --preview` checks only Sonarr.

| Command | Effect |
| --- | --- |
| `config create` | Create the settings file without overwriting one. |
| `config validate` | Check the settings without connecting to the apps. |
| `doctor` | Check your setup without making changes. |
| `status` | Show each season’s state, next change, tagged title counts and sizes. |
| `status christmas` | Show titles, files, missing items, queue state and exclusions for one tag. |
| `sync --preview --date 2027-01-06` | Preview local noon on that date using the current library and queue. A live sync rejects `--date`. |
| `sync --preview` | Show today’s plan for all configured apps. No changes. |
| `sync radarr --preview` | Preview only Radarr. |
| `sync sonarr --preview` | Preview only Sonarr. |
| `sync` | **Apply changes now** to all configured apps. |
| `sync radarr` or `sync sonarr` | **Apply changes now** to just that app. |
| `serve` | Start the scheduler. This is the default for `docker compose up -d`. |

A preview does not pause a running scheduler. It does not perform indexer searches, so it cannot tell you whether a release is available.

Add `--verbose` to `sync` for Sonarr series and episode IDs. Add `--json` to `doctor`, `status` or a manual `sync` (including previews) for one JSON object on standard output. Logs go to standard error. For example:

```sh
docker compose run --rm -T seasonarr sync --preview --json > plan.json
```

Check the exit code and `ok` before using the results. The sync report includes actions per instance, error messages, `removal_files` and `removal_bytes`. A preview lists planned actions; live results list accepted actions. Treat reports as private because they can contain titles and IDs.

Status counts include excluded titles. A title with multiple tags counts toward each season. Don't add season totals together. The next change is the first day of the new state. For a season through January 5, the first inactive day is January 6. Size totals are file sizes, **not space freed**. Hard links, snapshots and recycle bins can retain data. An unknown total is `null` in JSON.

### Install without Docker

On Linux or macOS with Python 3.12 or later and `uv`, run these commands from a checkout of the repository:

```sh
uv sync --frozen
uv run --frozen seasonarr --config-dir ./config config create
```

Edit `config/seasonarr.yml`, then run `uv run --frozen seasonarr --config-dir ./config sync --preview`. The default directory is `SEASONARR_CONFIG_DIR` if set, or the current directory otherwise.

### Images and releases

The [container image](https://github.com/taylorcjensen/seasonarr/pkgs/container/seasonarr) supports Linux on AMD64 and ARM64. To pull it directly, run `docker pull ghcr.io/taylorcjensen/seasonarr:latest`. To stay on a specific version, replace `latest` in `compose.yaml` with a [release tag](https://github.com/taylorcjensen/seasonarr/releases).

[GitHub Actions](../.github/workflows/ci.yml) tests pull requests and pushes to `main`. A version tag or a published GitHub release for that tag triggers the image build after tests pass. Stable releases get tags such as `v0.1.0`, `0.1.0`, and `latest`. Use a suffix such as `-rc.1` for prereleases to leave `latest` unchanged. Use a new version for each build.

### Development

Run `uv run --frozen python -m unittest discover -s tests -v`. Tests do not require a live library. After dependency changes, update `uv.lock` and run `uv export --no-dev --no-emit-project --frozen --output-file requirements.txt`.

Logo downloads: [Yearwheel SVG](../assets/seasonarr.svg) · [Transparent PNG](../assets/seasonarr.png)
