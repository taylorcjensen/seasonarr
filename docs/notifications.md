# Notifications

Notifications are off by default. Add a top-level `notifications` section to `seasonarr.yml`. Keep only the destinations you use. Each destination receives one summary when a live sync changes something or reports an error.

For example, to get a message in Discord:

```yaml
notifications:
  discord:
    url: !secret discord_webhook
```

Put the full webhook URL under `discord_webhook` in [`secrets.yml`](guide.md#keeping-api-keys-private). Keep this URL private. To use an environment variable instead, use `url: !env DISCORD_WEBHOOK` and pass the variable into the container.

## Destinations

You can use one of each type. Put all destinations under the same `notifications` key.

```yaml
notifications:
  webhook:
    url: !secret webhook_url
  discord:
    url: !secret discord_webhook
  ntfy:
    url: !secret ntfy_topic_url
    token: !secret ntfy_token
  apprise:
    url: !secret apprise_url
  notifiarr:
    api_key: !secret notifiarr_key
    channel: "123456789012345678"
```

- **Webhook:** Use the full URL of an endpoint that accepts a JSON POST. Return an HTTP 2xx response.
- **Discord:** Use a Discord webhook URL. Seasonarr disables mentions.
- **ntfy:** Use the full topic URL, including the topic name. Omit `token` if the server does not require bearer authentication.
- **Apprise:** Use one [Apprise service URL](https://github.com/caronc/apprise/wiki), not a configuration file. Use only trusted services.
- **Notifiarr:** Enable [Passthrough](https://notifiarr.wiki/pages/integrations/passthrough/) and enter a Notifiarr API key. Use a quoted Discord channel ID from the connected server.

Use HTTPS outside trusted networks. Use the final URL for HTTP destinations, not a redirect.

## What gets sent

A summary includes the date, instance names, action counts, sizes of removed files and errors. It does not list media titles, file paths or API keys. A search means the app accepted a search request, not that a download completed.

Example webhook payload:

```json
{
  "ok": true,
  "date": "2027-01-06",
  "errors": [],
  "instances": [
    {
      "service": "radarr",
      "name": "movies",
      "actions": {"unmonitor": 1, "delete": 1},
      "removal_bytes": 26900053,
      "errors": []
    }
  ]
}
```

There is no message for a successful run with no changes. Previews, `status` and `doctor` never send messages. If Seasonarr cannot load the settings or start the scheduler, check the container logs. It cannot use destinations from an invalid configuration.

If delivery fails, Seasonarr tries the other destinations, reports the failure and returns a nonzero exit code. It does not undo media changes or save messages for later delivery.
