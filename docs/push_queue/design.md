# Design: Push queue (retry of failed notifications)

## Goal

A short internet or push server fault must not lose a notification. Before this change, WT tried each push only 1 time.

## Decisions

| # | Topic | Choice |
|---|---|---|
| D1 | Queue | In memory, 1 queue for each subscribed device (`PushQueue` in `wt/notify/queue.py`). No table. A restart of WT clears it: the bell still has the health and alert messages. |
| D2 | Retries | The first try is immediate. If it fails, WT tries again after 1 min, then 15 min, then 60 min. After the last try, WT drops the push for that device and logs a warning. |
| D3 | Temporary faults | Network error, DNS error, timeout, HTTP `408`, `429` and `5xx`. Only these get a retry. |
| D4 | Permanent faults | `404` and `410` delete the device (as before). Other HTTP answers, bad keys and an endpoint that is not on the allowlist get no retry. |
| D5 | Order | Oldest first. A temporary fault stops the queue of that device, so "crashed" always comes before "runs again". |
| D6 | New message | It starts a try of the full queue of the device. This does not use a retry of the messages that wait. |
| D7 | `Retry-After` | WT sends nothing to that device before this time (at most 60 min). |
| D8 | Time | The push has the time of the event (`timestamp`), and the phone shows it. The TTL is 24 h minus the age of the message. |
| D9 | Limit | WT keeps the newest 100 messages for each device. |
| D10 | DNS check | At send time, WT checks the allowlist only. The HTTP client does the DNS and SSRF check when it connects (`wt.net`), so a DNS fault is a temporary fault. |

## Sources

| Source | Retry | Result |
|---|---|---|
| Health and resource alerts | Yes | The bell has the message at once, as before. `notified_at` of an alert is the time when the first device gets it. |
| Updates | Yes | WT marks the updates and adds the bell message when the first device gets the push. While the push waits, a new check does not send the same updates again. If all tries fail, the next check sends them again. |
| `POST /api/push/send` | Yes | `204` sent, `202` WT will try again, `409` no device, `502` permanent fault. The bell has the message for `204` and `202`. |
| `wt notify` | No | It is a different process that stops after the send. It exits with 1 on a fault, as before. |
| Test button | No | The user needs the result immediately. |

## Worker

`push_worker` looks at the queues each 10 s. It opens the database only when a retry is due.

## Settings page

`GET /api/push` gives `delivery_status` for each device: `"2 waiting"`, `"Last push failed"` or `null`. The page shows it as a badge.
