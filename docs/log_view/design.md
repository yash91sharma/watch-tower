# Design: Log View

## Goal

Make the logs of all apps easy to read. The backend changes each log line into a standard record. The page shows the record.

### Scope
- A log record: time, level, message, fields and original line.
- Rows in columns, with clear stripes, yellow warnings and red errors.
- A legend that is also the level filter.
- Stack traces in one group, closed by default.
- Row details, and older lines when you scroll up.

### Not in scope
- Parsers for one app. Log storage in the DB. Search in lines that are not loaded.
- The colors that the app writes. WT removes them, so that a color has one meaning in all apps.
- Changes to the log counts, the error types and the alerts.

## Decisions

| # | Topic | Choice |
|---|---|---|
| D1 | Log model (approved) | The backend makes a standard record with general rules. If no rule matches, the message is the full line. |
| D2 | Row (approved) | Columns: time, level, message. On a phone, the time and the level are above the message. |
| D3 | Stack traces (approved) | One group, closed, with the number of hidden lines. Search also finds text in a closed group. |
| D4 | Features (approved) | Legend as level filter, row details, older lines. WT does not save the view settings. |
| D5 | Terminal codes | WT removes them in `parse_log_line`. The page, the search, the download, MCP and the LLM get clean text. |
| D6 | Time column | The Docker time, in the browser time zone. It is there for all apps. A line that is not from today also shows the date. |
| D7 | Time in the message | WT removes a time only if it is the same moment as the Docker time. So a date that is part of the message stays. |
| D8 | Group on arrival | WT sends each line immediately and marks it as a continuation. It does not wait for the end of the group. |
| D9 | `tail` with `until` | Docker applies `tail` first, so the two together can give no lines (checked on Docker 29.5.2). With `until`, WT does not send `tail` to Docker. It keeps the newest lines itself. This also corrects the time window (`?since=&until=`) of the Logs page. |
| D10 | Dependencies | None. |

## Backend

### Clean text (`wt/docker/logs.py`)

`parse_log_line` removes the ECMA-48 codes: CSI (colors, cursor), OSC (titles, links; the end is BEL or ST) and the 2-character codes. It also removes other control characters, but not the tab. The two `_ANSI` patterns in `wt/logs` go away.

### Record (`wt/logs/record.py`, pure)

```python
class LevelGroup(StrEnum):  # the text of the legend
    ERROR = "Error"      # error, fatal
    WARNING = "Warning"
    INFO = "Info"
    DEBUG = "Debug"      # debug, trace
    OTHER = "Other"      # no level

@dataclass(frozen=True)
class LogRecord:
    time: datetime | None
    stream: Stream
    level: Level | None
    group: LevelGroup
    message: str
    fields: dict[str, str]   # JSON and logfmt lines only
    summary: str             # the short fields, for example "job=thumbnail ms=53"
    text: str                # the clean original line
    continues: bool          # part of the record above
```

- **Level:** `line_level`, as now.
- **JSON and logfmt:** `message` is the message and the error, with the rules that `error_types.py` has now (one shared function). `fields` has the other fields. No message field: `message` is the full line.
- **Summary:** the row shows it in gray after the message. It has the first 5 fields with a text, a number or a boolean of max 40 characters. It does not have the level, the time, the message and the error. Search finds it too.
- **Text:** WT looks for a time in the first 80 characters. It removes the time if its minutes and seconds are the same as the Docker time (±2 s; time zones differ by a multiple of 15 minutes). Then it removes a level word at the start, or directly after the removed time.

Example (Immich): `[Nest] 21  - 12/26/2026, 2:07:34 PM     LOG [Api:RouterExplorer] Mapped ...` gives level `info` and message `[Nest] 21  - [Api:RouterExplorer] Mapped ...`.

### Groups (`wt/logs/record.py`, pure)

`RecordReader` keeps the state of each stream of one log. Docker reads stdout and stderr separately, so their lines can mix. A line continues the last record of its stream if that record is a warning or an error, the line comes in 1 second or less, and one of these is true:

- The line starts with a space or a tab.
- The line starts with `Traceback (most recent call last):`, `Caused by:` or `goroutine <n> [`, or it is the text between two Python tracebacks.
- The line is the exception (`ValueError: ...`, `java.io.IOException: ...`).

A continuation gets the level and the group of its record. A line with its own time, level or fields always starts a new record. Only warnings and errors have groups, so an indented info line is never hidden.

### API (`wt/api/logs.py`)

- `GET /containers/{name}/logs`: the same SSE. The event is a `LogRecord`.
- `GET /containers/{name}/logs/older?before=<time>`: `{records, more}`, the 500 lines before `before`. WT reads the last hour before it, then the last day, then the full log, and stops when it has 500 lines.
- `logs.txt`: no change, but the text is clean.
- MCP: no change to the format. The text is clean.

## Frontend

Split `LogView.tsx` into `LogView` (list and follow mode), `LogRow`, `LogDetails` and `LogLegend`.

```
Error 2 | Warning 1 | Info 480 | Debug 0 | Other 3                 Live  [Pause]
--------------------------------------------------------------------------------
  14:07:34  INFO   Mapped {/api/assets, POST} route
  14:07:34  INFO   Mapped {/api/uploads, GET} route                     (stripe)
| 14:07:35  WARN   Slow query: 2300 ms                                  (yellow)
| 14:07:36  ERROR  Unable to run job handler                               (red)
|                  > 12 more lines
```

- **Colors:** new tokens in `index.css` for the stripe, the error tint and the warning tint, light and dark. The text keeps the normal color. A bar on the left and the level word show the level too, so the color is not the only sign.
- **Contrast** (`theme.test.ts`): text on each tint 7:1 or more, bar on its tint 3:1 or more, stripe to normal row 1.15:1 or more (now 1.015:1 in light mode).
- **Stripes:** by record, not by line. A full buffer drops 1,000 old lines at once, so that the stripes do not change with each new line.
- **Follow:** only a scroll up by the user pauses it. Before, a row with wrapped text could pause it too.
- **Line breaks:** between words. Only a word that is longer than the row breaks. The columns keep continued lines below the message.
- **Legend:** one button for each group, with the number of loaded records. Click to hide or show. It replaces **Errors only**.
- **Details:** click a row to see the full time, the stream, the fields, the original line and **Copy**. It replaces **Format JSON**. Nested JSON values show formatted.
- **Search:** in the original line. If the match is not in the visible text, the current match opens its group or its details. In the live log, a search starts at the newest match, and Enter goes to the older ones. It pauses the log. When the search is empty again, the log follows again. In a time window, a search starts at the first match, and Enter goes to the next one.
- **Older lines:** at the top, the page loads 500 more and keeps the scroll position. It stops when the next 500 lines do not fit in the limit of 10,000 lines, and tells you to use **Download**. After an error, a button tries again. The first load is 500 lines. The **Tail** menu goes away.
- **Reconnect:** the page keeps all lines and continues after the newest one. A time window does not connect again after its end. It has no **Live** and no **Pause**, and it says when it has no lines.
- **Error:** the log says **Stopped**, not **Live**. **Try again** connects again and keeps the lines.
- **Phone:** check on Pixel 10 Pro, dark mode. Touch targets are 44 px.

## Limits

- An app that writes no level gives the group **Other**, with no color.
- An unusual stack trace format can stay as separate rows. No text is lost.
- Older lines go back only as far as the log that Docker keeps.
- Lines in the same microsecond as the oldest loaded line can be missing from the older lines.

## Tests (TDD)

- **Unit:** clean text for each code type, also in a split chunk. Records and groups for JSON, logfmt, Postgres, nginx, NestJS, Python, Java, Node and Go lines. Hypothesis: the parser never fails, and `text` always has the full clean line.
- **API:** record fields, older lines (each window, `more`, end of the log), 404, 422 and 503. The current stream tests stay.
- **Docker** (real engine): `tail` with `until`, and older lines. `FakeDocker` hides this problem now, because it applies `until` first. The new client does the same, so the fake is then correct.
- **Frontend:** row, legend filter, group, details, search in a closed group, older lines, reconnect.
- **E2E:** flow 9, a11y, and new visual baselines. New fixture mode with color codes, a warning and a stack trace.

## Phases

All phases are on one branch, with one commit or more for each phase. Each commit passes `check.sh`. The branch goes to `main` at the end.

1. Clean text (D5) and the `tail` with `until` correction (D9).
2. Records and groups in the backend, and the new API event. The page still shows `text`.
3. New rows, colors, legend and groups.
4. Row details and search.
5. Older lines and reconnect.
6. E2E, visual baselines, README text and the `logs.png` screenshot.
