<p align="center">
  <img src="assets/seasonarr.svg" alt="Seasonarr: a play button surrounded by the four seasons" width="144" height="144">
</p>
<h1 align="center">Seasonarr</h1>
<p align="center"><strong>Tag a movie or show once. Bring it back every year.</strong></p>
<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#make-your-own-calendar">Custom dates</a> ·
  <a href="docs/guide.md">User guide</a> ·
  <a href="https://github.com/taylorcjensen/seasonarr/releases">Releases</a>
</p>

Seasonarr puts **Radarr movies** and **Sonarr series** on a yearly schedule. You choose what comes and goes with tags. There’s no new dashboard to learn.

Want *Elf* in December but not all summer? Tag it `christmas` in Radarr.

| When | What happens to *Elf* |
| --- | --- |
| November 15 through January 5 | Seasonarr turns on monitoring and asks Radarr to find the movie if it’s missing. |
| January 6 | Seasonarr turns off monitoring and asks Radarr to delete the movie file. |
| Next November 15 | The movie entry and tag are still there. Seasonarr looks for the movie again. |

**No matching tag, no changes.** Each sync uses your calendar and the current state of Radarr and Sonarr. Seasonarr has no database and doesn’t track who downloaded a file.

> [!WARNING]
> **A seasonal tag authorizes deletion, even for files you already have.** If none of a title’s matching seasons are active, the next live sync removes its media files. In Sonarr this means **the whole tagged series**, including unmonitored episodes. Only monitored, aired episodes are requested when the season returns. A new download isn’t guaranteed.
>
> Upgrading from v0.1? [Review your tags before enabling the new behavior.](docs/guide.md#upgrading-from-v01)

## Quick start

You’ll need Docker Compose and at least one working Radarr or Sonarr setup. Seasonarr uses your existing download client. You don’t need to open any ports or give it access to your media folders.

### 1. Create the settings file

On the computer that runs Docker, open a Linux or macOS terminal. These commands download the [Compose file](compose.yaml) and create your settings. **The scheduler stays off.**

```sh
mkdir seasonarr && cd seasonarr
curl -fsSL https://raw.githubusercontent.com/taylorcjensen/seasonarr/main/compose.yaml -o compose.yaml
mkdir -m 700 config
printf 'SEASONARR_UID=%s\nSEASONARR_GID=%s\n' "$(id -u)" "$(id -g)" > .env
docker compose run --rm seasonarr config create
```

### 2. Connect your apps

Open `config/seasonarr.yml` in a text editor. Remove the whole section for any app you don’t use. For each remaining app, fill in two settings:

- **`base_url`** — Use your server’s address and port. Don’t use `localhost` as it points to Seasonarr inside the container. [Connection examples](docs/guide.md#connecting-to-radarr-and-sonarr)
- **`api_key`** — Copy it from **Settings → General → Security → API Key** in [Radarr](https://wiki.servarr.com/radarr/settings#security) or [Sonarr](https://wiki.servarr.com/sonarr/settings#security). Keep this file private.

Here’s a complete Radarr-only example. Replace the IP address and API key with yours:

```yaml
radarr:
  movies:
    base_url: http://192.168.1.50:7878
    api_key: YOUR_RADARR_API_KEY

seasons:
  christmas:
    start: "11-15"
    end: "01-05"
```

In `compose.yaml`, set `TZ` to your time zone. The example runs daily at **3 AM** in `America/Chicago`.

### 3. Preview one title

Start with a tag that isn’t already in use. If you’ve tagged a whole collection `christmas`, pick a different name like `winter-movies` in the settings first.

Edit one title in Radarr or Sonarr, add the matching tag, and save. Seasonarr works with titles in your library. If you add a new movie outside its season, turn off the initial search to avoid downloading a file that will be deleted.

Run these two checks:

```sh
docker compose run --rm seasonarr config validate
docker compose run --rm seasonarr sync --preview
```

The preview is **read-only**. In December, if *Elf* is missing and monitoring is off, you might see:

```text
INFO [preview] movies: 'Elf' (movie 42): monitor
INFO [preview] movies: 'Elf' (movie 42): search for missing file
INFO radarr.movies: 1 matching entries
```

Outside the season, look for `unmonitor` and `delete file`. If the title is already unmonitored and has no file, only the match count appears. **Check every planned deletion before you continue.**

### 4. Start the schedule

**The first live sync runs immediately.** If the preview looks right, run:

```sh
docker compose up -d
docker compose logs -f seasonarr
```

Look for `Next sync:` in the log. Press **Ctrl+C** to leave the log view. Seasonarr keeps running. To pause it, run `docker compose stop seasonarr`.

## Make your own calendar

The [starter file](seasonarr/default.yml) includes four examples. Change them or remove any you don’t want.

| Tag | First day | Last day |
| --- | --- | --- |
| `christmas` | Nov 15 | Jan 5 |
| `halloween` | Oct 1 | Nov 2 |
| `thanksgiving` | Nov 1 | Dec 1 |
| `valentines` | Feb 1 | Feb 16 |

For your own season, add a tag and dates under the existing `seasons:` line:

```yaml
  special-night:
    start: "10-14"
    end: "12-11"
```

Now `special-night` runs from October 14 through December 11 every year. Both dates count. Seasons can cross New Year’s Day. If two tags match, the title stays in season while **either** is active.

## What if I want to keep something?

Add **`seasonarr-keep`** or remove all matching tags before the next live sync. Seasonarr ignores the title while that’s true. Set monitoring the way you want it in Radarr or Sonarr. Turning monitoring off by itself does **not** protect a file.

Seasonarr never deletes the movie or series entry. [See how file removal works](docs/guide.md#how-file-removal-works).

## Need a hand?

- [Connection problems, missing downloads, or unexpected results](docs/guide.md#troubleshooting)
- [Multiple servers, API keys, scheduling, and commands](docs/guide.md)
- [Report a problem or suggest a feature](https://github.com/taylorcjensen/seasonarr/issues) — please leave API keys out of logs and screenshots.

## License

Seasonarr is available under the [MIT License](LICENSE).
