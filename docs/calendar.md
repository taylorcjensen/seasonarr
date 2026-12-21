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
