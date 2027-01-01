// The help text of each setting and each part of the Settings page, for the (i) popups.
// Static help text: the API sends the values, the presets and the default of each setting.
import type { Settings } from "@/api/types";
import type { Help } from "@/components/ui/HelpButton";

export const FIELD_HELP: Record<keyof Settings, Help> = {
  alert_preset: {
    what: "Sets when WT sends an alert for the CPU, memory, load, swap and disk of the Docker VM, and for an app that uses too much CPU or memory.",
    when: "Select High if WT tells you about problems too late. Select Low if you get too many alerts. Select Off to stop these alerts.",
    why: "Each preset has its own limits and wait times. The text under the select shows them.",
  },
  traffic_alert_preset: {
    what: "Sets when WT sends an alert for server errors (5xx), slow responses, error lines in the logs and failed logins. WT reads the requests from the Traefik access log.",
    when: "Select High if WT tells you about problems too late, or Low if you get too many alerts. To change the limits of one app, use Traffic alerts and Log alerts on the page of the app.",
    why: "The preset gives the limits for all apps. A busy app and a quiet app can need different limits.",
  },
  uptime_interval_minutes: {
    what: "How often WT opens the uptime URL of an app. Only apps with an uptime URL get this check. Set the URL on the page of the app.",
    when: "Use a shorter interval to find an app that is down sooner. Use a longer interval for apps that are not important.",
    why: "Each check is 1 request to the app. A short interval finds problems sooner, but it sends more requests.",
  },
  uptime_failures: {
    what: "The number of failed uptime checks, one after the other, before WT shows the app as Down and sends an alert.",
    when: "Increase it if an app fails for a short time and then works again, and you get alerts that you do not need.",
    why: "1 failed check can be a short network problem. Many failures in a row show a real problem.",
  },
  crash_alert: {
    what: "WT sends an alert when a container stops with an error (an exit code that is not 0). A stop that you start is not a crash. WT also sends an alert at once when the kernel kills a process of the container because of too little memory, a maximum of 1 time in 1 hour. WT also sends an alert when a container crashes 5 times in 24 hours, and when a container ran before a restart of the server, or before WT lost the connection to Docker, and does not run after it.",
    when: "Set it to Off if you do not want crash alerts. You can change it for one app on the page of the app.",
    why: "A crash can stop an app with no other sign. The alert tells you about it.",
  },
  crash_wait_minutes: {
    what: "After a crash, WT waits this number of minutes before it sends the alert. If the container starts again in this time, WT sends no alert. The out-of-memory alert does not wait.",
    when: "Increase it if Docker restarts your apps (a restart policy) and they need more time to start again.",
    why: "You do not need an alert for a crash that Docker repairs in a short time.",
  },
  restart_count: {
    what: "WT sends a restart loop alert when a container starts this number of times in the restart loop window. Your own restarts do not count.",
    when: "Increase it if an app restarts many times as a normal part of its work.",
    why: "An app that starts again and again does not work, but it can look as if it runs.",
  },
  restart_window_minutes: {
    what: "The time in which WT counts the starts of a container for the restart loop alert. The loop ends when the container has no start in this time.",
    when: "Increase it to find slow restart loops. Decrease it if you get alerts for normal restarts.",
    why: "A short window finds only fast loops. A long window also finds slow loops.",
  },
  check_interval_hours: {
    what: "How often WT looks for new versions of the images of your apps, on GitHub and Docker Hub.",
    when: "Use a shorter interval to know about updates sooner. Use a longer interval if WT gets GitHub rate limit errors.",
    why: "Each check sends requests to GitHub and Docker Hub. With no GitHub token, GitHub permits only 60 requests in 1 hour.",
  },
  metrics_interval_seconds: {
    what: "How often WT reads the CPU, memory, disk and network values of the Docker VM and of each app.",
    when: "Use a longer interval if WT uses too much CPU on a small host. Use a shorter interval to see short spikes.",
    why: "A short interval shows more detail, but WT reads the values from Docker more often.",
  },
  llm_url: {
    what: "The URL of an OpenAI-compatible LLM server, for example llama.cpp or LM Studio. WT uses it for the release note summaries and for the text of the alert and health pushes.",
    when: "Set it if you have an LLM server. Clear it to stop all LLM requests. Then WT uses fixed texts.",
    why: "WT sends release notes, alert values and container log lines to this server. Use a server on your own network to keep this data private.",
  },
  llm_model: {
    what: "The name of the model on the LLM server, for example qwen3:4b.",
    when: "Change it when you install a different model on the server. Click Test connection after a change.",
    why: "A small model gives fast answers. A large model can give better texts, but it is slower. WT waits a maximum of 15 s for the text of a push.",
  },
};

export const PART_HELP = {
  llm_api_key: {
    what: "The API key of the LLM server. Set it in the env var WT_LLM_API_KEY.",
    when: "Set it only if your LLM server needs a key. Restart WT after a change.",
    why: "With a key, WT sends requests to the LLM server only over HTTPS, so that the key stays secret.",
  },
  github_token: {
    what: "A GitHub token with no scopes. Set it in the env var WT_GITHUB_TOKEN.",
    when: "Set it if you have many apps, or if WT gets GitHub rate limit errors. Restart WT after a change.",
    why: "With a token, GitHub permits 5,000 requests in 1 hour, not 60.",
  },
  push_token: {
    what: "A token for scripts that send notifications through POST /api/push/send. Set it in the env var WT_PUSH_TOKEN.",
    when: "Set it if a script (for example a backup job) must send a notification to your devices. Restart WT after a change.",
    why: "WT accepts a notification from a script only with this token.",
  },
  secret_key: {
    what: "A key that encrypts the TOTP key and the Web Push keys in the database. Set it in the env var WT_SECRET_KEY.",
    when: "Set it 1 time, before or after the first setup. Do not change it later: then WT cannot read the encrypted values.",
    why: "With no key, these values are plain text in the database. Keep a copy of the key with your backups.",
  },
  passkeys: {
    what: "A passkey lets you log in with your fingerprint, face, phone or security key, with no password and no TOTP code.",
    when: "Add a passkey on each device that you use to log in. Remove the passkey of a device that you lost.",
    why: "A passkey is safer than a password, and it is faster.",
  },
  mcp: {
    what: "MCP lets an LLM client (for example Open WebUI) read the data of WT. Each client uses its own token.",
    when: "Create a token for each client. Give log access only to a client on your own network. Revoke a token that you do not use.",
    why: "The tools read the state of your apps. Container logs can have private data.",
  },
  devices: {
    what: "WT sends alerts and update news as push notifications to the devices in this list.",
    when: "Turn on notifications on each phone or computer that must get alerts. Remove a device that you do not use.",
    why: "With no device, you see the alerts only in the bell in WT.",
  },
  export: {
    what: "Export makes a file with the settings, the release sources and the settings of each app. The file has no secrets. Import reads the file and shows the changes before it saves them.",
    when: "Export before a large change, or to move WT to a new host.",
    why: "The file is a fast way to get your settings back. For a full backup, copy the wt-data volume.",
  },
} satisfies Record<string, Help>;
