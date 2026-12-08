# Settings

One JSON file per project, with up to two parts. A builder whose part is missing exits `2`.

## `server` (server monitor)

| Key | Meaning |
|---|---|
| `name`, `subtitle` | the page's title and its one-line description |
| `timezone` | IANA zone the page shows times in |
| `transport` | `gcloud` (read a VM over IAP ssh), `ssh` (read over plain ssh) or `local` (read this machine) |
| `ssh` | `target` (an ssh destination, best an alias from your ssh config, so no host is named here) and optional `options` (extra ssh arguments). Only known hosts are read: an unknown or changed host key fails the read |
| `gcloud` | `project`, `zone`, `region`, `vm`, and optionally `schedule` (the snapshot policy; enables the daily-copies check), `account` (enables the sign-in check), `session_file` (path to a file holding the gcloud config folder; `{uid}` becomes the running uid) |
| `read.programs` | name → command whose output is that program's version |
| `read.units` | systemd units whose state to show |
| `read.timer_prefix` | show the systemd timers whose name starts with this |
| `read.channels_file` | a chat gateway's state file; enables the channels check |
| `read.certs` | certificates to watch: `name`, `path`, `kind` (`x509` default, or `ssh`), optional `min_left_s`, optional `where`: `local` reads it on the machine the collector runs on instead of the server |
| `read.held` | runs that must not hold a slot too long: `name`, `glob` (the files or folders a run holds, e.g. `/srv/app/runs/*/lock`), `max_age_s` (age by modification time) |
| `read.probes` | services whose key must still work: `name`, `url`, optional `method` (`GET`), `key_file` (a file on the server holding the key, read at each run, so the key is never in settings), `header` (`Authorization`), `scheme` (`Bearer`), `expect` (status codes that count as good; `[200]`) |
| `channels` | `[id, label]` pairs: the channels expected to be connected |
| `allow_stopped` | container name patterns that may be stopped without counting as a problem. A container whose restart policy is `no` and that exited 0 has finished its run and is never a problem; one that exited otherwise is |
| `thresholds` | `mem_warn`, `mem_bad`, `disk_warn`, `disk_bad` (fractions); `backup_max_age_s`, `signin_min_left_s`, `cert_min_left_s`, `heartbeat_max_age_s` (seconds). Every one is required |

## `project` (project page)

| Key | Meaning |
|---|---|
| `bin` | the commands it reads through: `registers`, `board`, `documents` |
| `door_cwd`, `door_timeout_seconds` | where those commands run, and their time limit |
| `timezone`, `timezone_label` | display zone |
| `repo_roots`, `repo_depth`, `main_branch` | where to look for local copies of the project's repositories |
| `changes_shown`, `decisions_shown`, `fold_chars`, `list_fold`, `issue_bound` | how much each section shows |
| `files`, `slop` | the file-tree and code-churn sections; an empty `files.root` covers the whole repository |
| `sections`, `tiles`, `labels` | the page's sections, top tiles and every word it prints |
| `status_class`, `status_order`, `folded_classes`, `finished_status_types` | how issue statuses group |
| `health`, `debt_ack`, `fold_documents` | the health bar, acknowledged debt, and documents folded into the page |

The colors both kinds share are in `src/look.json`.
