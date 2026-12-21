# Season calendars

Use `start` and `end` for one date range. For more than one range, use `dates`.
The season is active in any of the specified ranges. Each range includes both
endpoints and repeats each year. If `end` is earlier than `start`, the range
continues into the next year.

```yaml
seasons:
  winter:
    start: "12-15"
    end: "01-05"
  birthdays:
    dates:
      - {start: "03-15", end: "03-15"}
      - {start: "09-23", end: "09-25"}
```

## Public holidays

Use `holiday` and `country` instead of a fixed date range. For example, these
seasons include US Thanksgiving and the days around it, New Year's Eve and
New Year's Day, and Epiphany in Bavaria.

```yaml
seasons:
  thanksgiving:
    holiday: Thanksgiving Day
    country: US
    before: 7
    after: 3
  new-year:
    holiday: New Year's Day
    country: US
    before: 1
  epiphany:
    holiday: Heilige Drei Könige
    country: DE
    subdiv: BY
    language: de
```

Use a two-letter country code. For regional holidays, specify `subdiv`.
The default language is `en_US`. Select a language that the country supports.
See the [Python holidays calendars](https://holidays.readthedocs.io/en/latest/).

Use the exact holiday name in that language, including capitalization. Seasonarr
requests actual holidays, not extra observed dates. Each name must identify
exactly one date in each year needed for the check. An unknown name or a name
with multiple dates causes a configuration error, not an inactive season.

`before` and `after` add calendar days on each side of the holiday. Each value
must be an integer from 0 to 366. Both default to 0. The range can cross January 1.

## Search and deletion

Set `search` and `delete` on the season, not on individual date ranges. Both
settings default to `true`. Use `search: false` to disable searches for the
season. Use `delete: false` to keep files outside the season.

```yaml
seasons:
  winter:
    start: "12-15"
    end: "01-05"
    search: false
    delete: false
```

When more than one configured tag applies, a search needs at least one
**active** tag that allows it. Deletion needs **all** matching tags to be
inactive and to allow deletion. Neither switch disables monitoring changes.
To opt out of all changes, apply `seasonarr-keep` or remove all seasonal tags.

Example with the defaults:

```yaml
seasons:
  autumn: {start: "09-01", end: "11-30"}
```
