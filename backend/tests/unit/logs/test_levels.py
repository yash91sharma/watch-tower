"""Unit tests for the level of a log line.

Most text cases are a port of the Dozzle tests (internal/container/logparse/
level_guesser_test.go, https://github.com/amir20/dozzle).

MIT License. Copyright (c) 2025 Amir Raminfar.
Permission is hereby granted, free of charge, to any person obtaining a copy of this
software and associated documentation files (the "Software"), to deal in the Software
without restriction, including without limitation the rights to use, copy, modify, merge,
publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons
to whom the Software is furnished to do so, subject to the following conditions: The above
copyright notice and this permission notice shall be included in all copies or
substantial portions of the Software. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY
OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL
THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY,
WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION
WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
"""

import time

import pytest

from wt.logs.levels import Level, is_error, line_level

E, W, I, D, T, F = (
    Level.ERROR,
    Level.WARN,
    Level.INFO,
    Level.DEBUG,
    Level.TRACE,
    Level.FATAL,
)

# Dozzle text cases. None is "unknown".
DOZZLE_TEXT: list[tuple[str, Level | None]] = [
    ("2024/12/30 12:21AM INF this is a test", I),
    ("2025-01-07 22:00:08,059: DEBUG/MainProcess TaskPool: ", D),
    ("Some test with error-test", E),
    ("2024-12-30T17:43:16Z DBG loggging debug from here", D),
    ('2025-01-07 15:40:15,784 LL="ERROR" some message', E),
    ('2025-01-07 15:40:15,784 LL="WARN" some message', W),
    ('2025-01-07 15:40:15,784 LL="INFO" some message', I),
    ('2025-01-07 15:40:15,784 LL="DEBUG" some message', D),
    ("ERROR: Something went wrong", E),
    ("WARN: Something might be wrong", W),
    ("INFO: Something happened", I),
    ("debug: Something happened", D),
    ("debug Something happened", D),
    ("TRACE: Something happened", T),
    ("FATAL: Something happened", F),
    ("fail: Microsoft.AspNetCore.Server.Kestrel[13]", E),
    ("crit: Microsoft.Hosting.Lifetime[0]", F),
    ("dbug: Microsoft.AspNetCore.Routing[1]", D),
    ("trce: Microsoft.AspNetCore.Hosting[2]", T),
    ("2025-01-07 12:00:00 [FAIL] check", E),
    ("Connection failed: timeout", None),
    ("INFO: entering fail-safe mode", I),
    ("[ERROR] Something went wrong", E),
    ("[error] Something went wrong", E),
    ("[ ERROR ] Something went wrong", E),
    ("[test] [error] Something went wrong", E),
    ("[foo] [ ERROR] Something went wrong", E),
    ("123 ERROR Something went wrong", E),
    ("123 Something went wrong", None),
    ("DBG Something went wrong", D),
    ("DBG with more error=msg", D),
    ("inf Something went wrong", I),
    ("crit: Something went wrong", F),
    ("[21:01:45] [WRN] this is a test", W),
    (
        (
            "[2026-09-28 09:58:00.046 ERR] [MalwareBlocker] [Radarr] Error creating"
            " download service for qBittorrent"
        ),
        E,
    ),
    ("[09:58:00 INF] Starting up", I),
    ("[09:58:00 WRN] Retrying", W),
    ("[2026-09-28 09:58:00.046 +00:00 DBG] handler started", D),
    ("[09:58:00 FTL] Shutting down", F),
    ("[09:58:00 VRB] tick", T),
    ("7:00AM TRC tick", T),
    ("7:00AM FTL cannot start", F),
    ("7:00AM PNC boom", F),
    ("7:00AM INF FTL started", I),
    ("2026-12-23 07:00:00.123 CET [58] INFO: FTL branch: master", I),
    (
        "2026-12-23 07:00:00.123 CET [58] INFO: ########## FTL started on pihole! #####",
        I,
    ),
    ("payment sent via PNC bank", None),
    ("TRC-20 token", None),
    ('[07:00:00] [Server thread/INFO]: Done (3.2s)! For help, type "help"', I),
    ("[07:00:00] [Server thread/WARN]: Can't keep up! Is the server overloaded?", W),
    ("[07:00:00] [Worker-Main-1/ERROR]: Failed to load chunk", E),
    (
        "[23Dec2026 07:00:00.123] [main/INFO] [mixin/]: error: compatibility level set",
        I,
    ),
    ("[07:00:00] [Server thread/INFO]: [WARN] said a plugin", I),
    ("[deploy] [see docs/ERROR] for help", None),
    ("[Connection error] retrying", None),
    (
        (
            "[2026-10-25 06:44:27] ERROR[1]: res_config_ldap.c:1769 load_module: Cannot"
            " load LDAP RealTime driver."
        ),
        E,
    ),
    (
        (
            "[2026-10-25 06:44:27] WARNING[1]: res_odbc.c:577 load_odbc_config: Unable to"
            " load config file res_odbc.conf"
        ),
        W,
    ),
    (
        (
            "[2026-10-25 06:44:27] NOTICE[1]: res_statsd.c:399 load_module: Could not load"
            " statsd config; using defaults"
        ),
        I,
    ),
    (
        (
            "[2026-10-25 06:44:27] DEBUG[871]: res_pjsip_session.c:4027 new_invite: Call is"
            " being authenticated"
        ),
        D,
    ),
    (
        (
            "[2026-10-25 07:12:03] WARNING[2271][C-0000000a]: chan_pjsip.c:2567 request:"
            " Failed to authenticate, error 401"
        ),
        W,
    ),
    (
        (
            "[Oct 25 06:44:27] ERROR[1]: config_options.c:710 aco_process_config: Unable to"
            " load config file 'statsd.conf'"
        ),
        E,
    ),
    ("[2026-10-25 06:44:28]     -- Reloading module 'extconfig' (Configuration)", None),
    (
        (
            "E0806 14:55:55.980915       1 fsHandler.go:121] failed to collect filesystem"
            " stats"
        ),
        E,
    ),
    (
        (
            "W0806 14:54:52.068675       1 info.go:52] Couldn't collect info from any of"
            " the files"
        ),
        W,
    ),
    (
        (
            "I0808 13:37:10.853121       1 cadvisor.go:182] Starting cAdvisor version:"
            " v0.60.5"
        ),
        I,
    ),
    ("F0806 14:55:55.980915       1 main.go:10] exiting", F),
    ("E0806 is not a klog line", None),
    ("Warning0806 14:55:55.980915 not klog either", W),
    (
        (
            "2026-01-05 12:13:24,566 - retry.api                        (7fd8ad34eb30) :"
            "  WARNING (api:40) - HTTPSConnectionPool(host='podnapisi.net', port=443): Max"
            " retries exceeded"
        ),
        W,
    ),
    (
        (
            "2026-01-05 08:21:16,511 - root                             (7fd8bf822b30) :"
            "  INFO (get_providers:408) - Throttling podnapisi for 10 minutes"
        ),
        I,
    ),
    ("[2025-12-22 12:00:00] info: \tz2m: started", I),
    ("[2025-12-22 12:00:00] warn: \tz2m: queue full", W),
    ("[2025-12-22 12:00:00] error: \tz2m: connection failed", E),
    ("[2025-12-22 12:00:00] debug: \tz2m: handling message", D),
    ("Zigbee2MQTT:info  2025-12-22 12:00:00: started", I),
    ("Zigbee2MQTT:warn  2025-12-22 12:00:00: queue full", W),
    ("Zigbee2MQTT:error  2025-12-22 12:00:00: failure", E),
    (
        (
            "2026-08-22 21:29:25,119::INFO::[newswrapper:229] Connecting"
            " 1@news.newshosting.com finished"
        ),
        I,
    ),
    (
        (
            "2026-08-22 21:29:25,119::ERROR::[newswrapper:229] Connecting"
            " 1@news.newshosting.com failed"
        ),
        E,
    ),
    ("2026-08-22 21:29:25,119::WARNING::[newswrapper:229] Connecting slowly", W),
    ("2026-08-22 21:29:25,119::DEBUG::[newswrapper:229] Connecting", D),
    (
        (
            "[8/21/2026] [9:58:28 PM] [SSL      ] \u203a \u2139  info      Renewing SSL"
            " certs expiring within 30 days ..."
        ),
        I,
    ),
    (
        "[8/22/2026] [12:58:28 AM] [Nginx    ] \u203a \u26a0  warning   Reloading Nginx",
        W,
    ),
    ("[8/22/2026] [12:58:28 AM] [SSL      ] \u203a \u2716  error     Renew failed", E),
    (
        (
            "[8/22/2026] [12:58:28 AM] [SSL      ] \u203a \u2139  info      Fetch failed"
            " with error: timeout"
        ),
        I,
    ),
    ("2024-01-01 12:00:00 | ERROR | something went wrong", E),
    ("2024-01-01 12:00:00 | INFO | starting up", I),
    ("app INFO| starting up", I),
    ("[I] starting up", I),
    ("[E] something went wrong", E),
    ("[W] something might be wrong", W),
    ("[D] debugging info", D),
    ("[F] fatal error", F),
    ("[T] trace message", T),
    ("[V] verbose message", T),
    ("12:00:00 [I] starting up", I),
    (
        (
            "   at NzbDrone.Common.Http.HttpClient.GetAsync[T](HttpRequest request) in"
            " ./HttpClient.cs:line 333"
        ),
        None,
    ),
    ("value = items[I] + 1", None),
    ("INFO: connection established, retrying after error: timeout", I),
    ("INFO handling request failed with error: bad gateway", I),
    ("2024-12-30T17:43:16Z INF some message about an error: foo", I),
    ("INFO request completed but contained ERROR token", I),
    ("WARN: connection error: retrying", W),
    ("ERROR: handler failed, info: will retry", E),
    ("Information: service started", I),
    ("[Information] service started", I),
    ("2024-12-30T17:43:16Z Information starting up", I),
    ("saw info: here and error: there", None),
    ("[INFO] [DEBUG] both bracketed", None),
    (
        (
            '[2026-12-23T07:00:00.123456+00:00] app.DEBUG: Notified event "kernel.request"'
            " [] []"
        ),
        D,
    ),
    (
        (
            "[2026-12-23T07:00:00.123456+00:00] request.INFO: Matched route"
            ' "home". {"route":"home"} []'
        ),
        I,
    ),
    ("[2026-12-23 07:00:00] local.NOTICE: Cache rebuilt", I),
    ("[2026-12-23 07:00:00] production.WARNING: Slow query", W),
    ("[2026-12-23 07:00:00] production.ERROR: Undefined variable $order", E),
    ("[2026-12-23 07:00:00] production.CRITICAL: Payment gateway unreachable", F),
    ("[2026-12-23 07:00:00] production.ALERT: Disk almost full", F),
    ("[2026-12-23 07:00:00] production.EMERGENCY: Database is down", F),
    ("production.ERROR: Undefined variable $order", E),
    ("[2026-12-23 07:00:00] production.INFO: retrying after error: timeout", I),
    ("[2026-12-23 07:00:00] see config.ERROR: section", None),
    ("An alert.ALERT was raised", None),
    (
        (
            "2026-10-04 08:30:00,124 fail2ban.server         [1]: INFO    Starting"
            " Fail2ban v1.1.0"
        ),
        I,
    ),
    (
        (
            "2026-10-04 08:31:02,111 fail2ban.filters        [1]: NOTICE  [sshd] Ready to"
            " monitor log file /var/log/auth.log"
        ),
        I,
    ),
    (
        (
            "2026-10-04 08:32:15,004 fail2ban.filter         [1]: DEBUG   [sshd] Processing"
            " line: Oct  4 08:32:14 server sshd[1234]: Failed password for invalid user"
            " admin from 192.168.1.150 port 54321 ssh2"
        ),
        D,
    ),
    (
        (
            "2026-10-04 08:32:15,005 fail2ban.filter         [1]: TRACEDEBUG [sshd] Regex"
            " match found for <HOST> (192.168.1.150)"
        ),
        T,
    ),
    (
        (
            "2026-10-04 08:32:15,006 fail2ban.filter         [1]: HEAVYDEBUG [sshd] Current"
            " failures for 192.168.1.150: 1"
        ),
        T,
    ),
    (
        (
            "2026-10-04 08:35:40,299 fail2ban.filter         [1]: WARNING [sshd]"
            " 'ignoreregex' not defined in 'Definition'. Using default one: ''"
        ),
        W,
    ),
    (
        (
            "2026-10-04 08:40:12,842 fail2ban.filter         [1]: INFO    [sshd] Found"
            " 192.168.1.150 - 2026-10-04 08:40:12"
        ),
        I,
    ),
    (
        (
            "2026-10-04 08:40:14,210 fail2ban.actions        [1]: NOTICE  [sshd] Ban"
            " 192.168.1.150"
        ),
        I,
    ),
    (
        (
            "2026-10-04 08:40:14,350 fail2ban.action         [1]: ERROR   [sshd] Failed to"
            " execute ban action 'iptables-multiport' for 192.168.1.150: command returned 1"
        ),
        E,
    ),
    (
        (
            "2026-10-04 08:45:00,001 fail2ban.database       [1]: CRITICAL Database"
            " connection lost unexpectedly. Attempting emergency SQLite recovery."
        ),
        F,
    ),
    (
        (
            "2026-10-04 08:30:00,124 fail2ban.server         [1]: INFO    retrying after"
            " error: timeout"
        ),
        I,
    ),
    ("fail2ban.server         [1]: INFO    Starting Fail2ban v1.1.0", I),
    (
        (
            "fail2ban                [1]: INFO    Using socket file"
            " /var/run/fail2ban/fail2ban.sock"
        ),
        I,
    ),
    ("fail2ban.actions        [1]: NOTICE  Ban 192.168.1.150", I),
    (
        (
            "[Nest] 7  - 10/12/2026, 10:00:00 AM     LOG [Api:EventRepository] Websocket"
            " Connect: abc"
        ),
        I,
    ),
    (
        (
            "[Nest] 7  - 10/12/2026, 10:00:00 AM    WARN [Microservices:StorageService]"
            " Error: EROFS: read-only file system, unlink '/x'"
        ),
        W,
    ),
    (
        (
            "[Nest] 25  - 10/11/2026, 10:30:32 PM   DEBUG [Api:Bootstrap] Socket error:"
            " read ECONNRESET"
        ),
        D,
    ),
    (
        (
            "[Nest] 7  - 10/12/2026, 10:00:00 AM   ERROR [Microservices:JobService] Unable"
            " to run job handler"
        ),
        E,
    ),
    (
        (
            "[Nest] 7  - 10/12/2026, 10:00:00 AM VERBOSE [Api:LoggingInterceptor] GET"
            " /api/server/ping 200"
        ),
        T,
    ),
    (
        (
            "[Nest] 7  - 10/12/2026, 10:00:00 AM     LOG [Microservices:MetadataService]"
            " Error reading exif, falling back"
        ),
        I,
    ),
    (
        (
            "2026-10-08 19:37:00.681 UTC [61] LOG:  database system is ready to accept"
            " connections"
        ),
        I,
    ),
    (
        (
            "2026-10-08 19:37:00.681 UTC [61] LOG:  could not receive data from client:"
            " Connection reset by peer"
        ),
        I,
    ),
    (
        "2026-10-08 19:37:00.681 UTC [61] WARNING:  there is no transaction in progress",
        W,
    ),
    ('2026-10-08 19:37:00.681 UTC [61] ERROR:  relation "x" does not exist', E),
    ("2026-10-05 01:35:24.746 EDT [148304] FATAL:  connection to client lost", F),
    (
        (
            "2026-10-08 19:37:00.681 UTC [61] PANIC:  could not write to file"
            ' "pg_wal/xlogtemp.1": No space left on device'
        ),
        F,
    ),
    ("2026-10-08 19:37:00.681 +03 [61] LOG:  checkpoint starting: time", I),
    ("2026-10-08 19:37:00.681 UTC [61] STATEMENT:  select * from users", None),
    ("LOG:  database system is ready to accept connections", I),
    ("PANIC:  could not locate a valid checkpoint record", F),
    ("Login failed for user", None),
    ("[api] info: upstream returned ERROR 502", I),
    ("[worker] warn: retrying, FAIL count=2", W),
    ("panic: runtime error: index out of range [3] with length 3", E),
    ("http: recovered from panic: runtime error: invalid memory address", E),
    ("2026-10-12 10:00:00 0 [Note] mariadbd: ready for connections.", I),
    (
        (
            'nginx: [emerg] host not found in upstream "app" in'
            " /etc/nginx/conf.d/default.conf:3"
        ),
        F,
    ),
    (
        (
            "2026/12/23 06:00:00 [emerg] 1#1: bind() to 0.0.0.0:80 failed (98: Address"
            " already in use)"
        ),
        F,
    ),
    ("2026/12/23 06:00:00 [alert] 1#1: worker process 7 exited on signal 11", F),
    ("2026/12/23 06:00:00 [crit] 7#7: *1 connect() to unix:/run/app.sock failed", F),
    ("[EMERGENCY] shutting down", F),
    ("[INFO] [alert] rule evaluated", I),
    ("12:00:00 INFO [alert] rule evaluated", I),
    ("Alert: disk usage is back to normal", None),
    ("sending alert: disk usage", None),
    ("Emergency contact updated", None),
    ("ordinary prose containing notice", None),
    ("ordinary prose containing critical", None),
    ("ordinary prose containing note", None),
    ("ordinary prose containing panic", None),
    ("failed to write log: disk full", None),
    ("ordinary prose containing fail", None),
    ("msg: error handling enabled", None),
    ("config loaded: critical=false", None),
    ("user: info requested", None),
]

# Dozzle field cases, as JSON lines.
DOZZLE_JSON: list[tuple[str, Level | None]] = [
    ('{"@l": "FTL"}', F),
    ('{"key": "value", "level": "info"}', I),
    ('{"key": "value", "severity": "info"}', I),
    ('{"severityText": "ERROR"}', E),
    ('{"severityNumber": "17"}', E),
    ('{"severityNumber": "not-a-number"}', None),
    ('{"severityText": "WARN2"}', W),
    ('{"severityText": "Notice", "severityNumber": "9"}', I),
    ('{"key": "value", "@l": "info"}', I),
    ('{"key": "value", "@l": "debug"}', D),
    ('{"@l": "error", "@t": "2024-01-01T00:00:00Z"}', E),
    ('{"level": "Information"}', I),
    ('{"@l": "Information"}', I),
    ('{"key": "value", "level": "warning"}', W),
    ('{"level": "emerg"}', F),
    ('{"severity": "ALERT"}', F),
    ('{"severity": "EMERGENCY"}', F),
]

# The rules that WT adds.
WT_CASES: list[tuple[str, Level | None]] = [
    ('{"lvl": "error", "msg": "x"}', E),
    ('{"log.level": "warn"}', W),
    ('{"log": {"level": "error"}}', E),
    ('{"level": 30, "msg": "pino"}', I),
    ('{"level": 40}', W),
    ('{"level": 50}', E),
    ('{"level": 60}', F),
    ('{"level": 10}', T),
    ('{"level": 20}', D),
    ('{"severityNumber": 21}', F),
    ('{"severityNumber": 13}', W),
    ('{"level": true}', None),
    ('{"msg": "ERROR: in the message only"}', None),
    ('{"severityNumber": 99}', None),
    ("[1, 2]", None),
    ("{not json", None),
    ('time=2026-12-23T07:00:00Z level=error msg="db down"', E),
    ('time=2026-12-23T07:00:00Z lvl=warn msg="slow"', W),
    ('ts=1 severity=INFO msg="error: x"', I),
    ("level=foo ERROR: not a logfmt level", E),
    ("a ERROR b ERROR c", E),
    ("[ERROR] a [ERROR] b", E),
    ("Traceback (most recent call last):", E),
    ("", None),
]


@pytest.mark.parametrize(("text", "expected"), DOZZLE_TEXT + DOZZLE_JSON + WT_CASES)
def test_line_level(text: str, expected: Level | None) -> None:
    assert line_level(text) == expected


def test_error_and_fatal_are_errors() -> None:
    assert {level for level in Level if is_error(level)} == {E, F}
    assert not is_error(None)


@pytest.mark.parametrize(
    "line",
    [
        # Too deep for the JSON parser.
        '{"level": "error", "data": ' + "[" * 100_000 + "]" * 100_000 + "}",
        # A digit that is not a number, and a number with too many digits.
        '{"severityNumber": "²"}',
        '{"severityNumber": "' + "9" * 5000 + '"}',
    ],
)
def test_an_unusual_json_line_has_no_level(line: str) -> None:
    assert line_level(line) is None


@pytest.mark.parametrize(
    ("text", "level"),
    [
        ("› ✖ error  Cannot connect", E),
        ("[1] › › ⚠ warning  Slow", W),
        ("›" * 8000 + " error", E),
        ("›" * 8000, None),
    ],
)
def test_a_line_with_many_markers_is_not_slow(text: str, level: Level | None) -> None:
    """A visitor can put text into the log of an app. While `re` runs, all of WT waits."""
    start = time.thread_time()

    assert line_level(text) is level

    assert time.thread_time() - start < 0.5
