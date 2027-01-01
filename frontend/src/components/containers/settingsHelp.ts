// The help text of each setting of a container, for the (i) popups on the container page.
// Static help text: the API sends the values and the default labels.
import type { AlertConfigIn, HealthConfigIn } from "@/api/types";
import type { Help } from "@/components/ui/HelpButton";

export const HEALTH_HELP: Record<keyof HealthConfigIn, Help> = {
  uptime_url: {
    what: "WT opens this URL at each interval. A status of 200 to 399 is up. Another status, an error or no answer in 10 s is a failure. With an https URL, WT also sends a message 14 days before the certificate ends.",
    when: "Enter a URL that WT can open from its container, for example http://app:8080/health. To use a container name, WT and the app must share a Docker network. Clear the URL to stop the check.",
    why: "A container can run while the app in it does not answer. With a URL, WT shows the app as Up or Down and sends an alert when it goes down.",
  },
  uptime_interval_minutes: {
    what: "How often WT opens the uptime URL of this app. With no URL, it does nothing.",
    when: "Select a shorter interval for an important app. Select Default to use the interval of the Settings page.",
    why: "A short interval finds problems sooner, but it sends more requests to the app.",
  },
  uptime_failures: {
    what: "The number of failed uptime checks, one after the other, before WT shows this app as Down and sends an alert. After a failure, WT checks again in 1 minute.",
    when: "Enter a higher number if you get alerts for short problems. Enter 1 to get an alert on the first failure. Leave it empty to use the default.",
    why: "1 failed check can be a short network problem. Many failures in a row show a real problem.",
  },
  crash_alert: {
    what: "WT sends an alert when this container stops with an error (an exit code that is not 0) and does not start again in the wait time. A stop that you start is not a crash. WT also sends an alert at once when the kernel kills a process of this container because of too little memory, a maximum of 1 time in 1 hour. WT also sends an alert when this container crashes 5 times in 24 hours, and when this container ran before a restart of the server, or before WT lost the connection to Docker, and does not run after it.",
    when: "Select Off for a container that often stops with an error as a normal part of its work. Select Default to use the value of the Settings page.",
    why: "A crash can stop an app with no other sign. With Off, WT does not tell you about a crash of this container.",
  },
  crash_wait_minutes: {
    what: "After a crash, WT waits this number of minutes before it sends the alert. If the container starts again in this time, WT sends no alert. The out-of-memory alert does not wait.",
    when: "Enter a higher number if this app needs more time to start again. Enter a lower number to get the alert sooner. Leave it empty to use the default.",
    why: "You do not need an alert for a crash that Docker repairs in a short time.",
  },
};

export const ALERT_HELP: Record<keyof AlertConfigIn, Help> = {
  alert_errors: {
    what: "WT sends an alert when too many requests to this app fail with a server error (5xx). WT reads the requests from the Traefik access log.",
    when: "Select Off if this app often gives server errors and you do not want alerts for them.",
    why: "Server errors show that the app is down or has a problem. The 2 numbers below set the limit.",
  },
  alert_error_percent: {
    what: "WT sends the alert when this part of the requests, or more, fails in 10 minutes. From 50%, the alert is critical.",
    when: "Enter a higher number if you get too many alerts. Enter a lower number to know about small problems. Leave it empty to use the default.",
    why: "Some apps give a few errors in normal use. For these apps, a higher limit stops alerts that you do not need.",
  },
  alert_min_requests: {
    what: "The number of requests in 10 minutes that this app must get before WT can send a server errors alert or a slow responses alert.",
    when: "Enter a lower number for an app with few requests. Enter a higher number if some bad requests cause an alert. Leave it empty to use the default.",
    why: "With 2 requests, 1 failure is 50%, and that is not a real problem. If the app gets fewer requests than this number, WT sends no alert.",
  },
  alert_slow: {
    what: "WT sends an alert when this app answers many requests slowly, in 3 different minutes or more of the last 10. WT reads the response times from the Traefik access log. It does not use the time of uploads above 1 MB.",
    when: "Select Off if slow responses are normal for this app, for example for large downloads.",
    why: "Slow responses can show a problem before the app stops. The number below and the minimum requests of the server errors alert set the limit.",
  },
  alert_p95_ms: {
    what: "WT sends the alert when the p75 response time in 10 minutes is this number of milliseconds or more. The p75 is the time in which 75% of the requests are complete: 1 of 4 requests is slower.",
    when: "Enter a number if you know how fast this app must be, for example 800. The maximum is 5000, because WT does not measure a longer time: a larger number becomes 5000. Leave it empty to use the default.",
    why: "The default compares the app with its normal, which is its p75 in the last 24 hours. An app with fewer than 100 requests in this time has no normal, and gets a fixed limit. Your number replaces this rule with a fixed limit.",
  },
  alert_log_errors: {
    what: "WT sends an alert when this app writes too many error lines to its log.",
    when: "Select Off if this app writes many error lines that are not important.",
    why: "Many error lines can show a problem that you do not see in the app. The number below sets the limit.",
  },
  alert_error_lines: {
    what: "WT sends the alert when this app writes this number of error lines, or more, in 10 minutes.",
    when: "Enter a higher number for an app that writes many error lines in normal use. Enter a lower number for a quiet app. Leave it empty to use the default.",
    why: "The default increases if the app wrote many error lines in the last 24 hours (its normal). Your number replaces this rule with a fixed limit.",
  },
  alert_auth: {
    what: "WT sends an alert when this app rejects too many requests with a 401 or 403 response. WT reads the requests from the Traefik access log.",
    when: "Select Off if this app gives many 401 or 403 responses in normal use.",
    why: "Many failed logins can show that a person or a bot tries to find a password. The number below sets the limit.",
  },
  alert_failed_logins: {
    what: "WT sends the alert when this app gives this number of 401 or 403 responses, or more, in 10 minutes.",
    when: "Enter a lower number for an app that is open to the internet. Enter a higher number if normal use causes alerts. Leave it empty to use the default.",
    why: "The default increases if the app gave many of these responses in the last 24 hours (its normal). Your number replaces this rule with a fixed limit.",
  },
};
