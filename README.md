# quiet-cockpit

Read-only cockpit pages for a project and its servers. A cockpit writes one self-contained HTML page and prints nothing when everything is healthy. When something is wrong, it prints one line per problem. You can run it from cron or a timer and alert on any output.

Two kinds:

- **Server monitor** (`src/servers/`): reads one server and reports its containers, services and timers, its disk and memory, its daily snapshots, sign-in and certificate expiry, the state of its chat channels, runs that hold a slot past their limit, and services that no longer accept their key. `collect.py` gathers the facts, `read.py` runs on the server as root, and `build.py` writes the page and the exception lines. The facts' `generated_at` is the heartbeat: stale facts are a problem too. Exit codes: `0` healthy, `1` problems, `2` usage or settings error.
- **Project page** (`src/projects/`): shows a project's board, open questions, milestones, recent commits and file tree. It reads them through the commands your settings name, plus `git log` on local copies (it never fetches).

## Use

One settings file per project, kept in that project's own repo. Copy no code. Start from [`examples/settings.json`](examples/settings.json): its `server` part feeds the server monitor, its `project` part feeds the project page. A part you leave out turns that cockpit off.

```bash
python3 src/servers/build.py --config path/to/settings.json --out server.html
python3 src/projects/build.py "My Project" --config path/to/settings.json --out project.html
```

Without `--facts`, the server monitor collects first. Add `--via <ssh target>` to run the same checks from another machine. A server that is down or presents an unknown host key is then reported, where a monitor running on that server would go silent with it. With `"transport": "gcloud"` it reads a Google Cloud VM over IAP ssh in an existing gcloud session, and never signs in or renews anything. With `"transport": "local"` it reads the machine it runs on.

To keep the pages open in a browser, rebuild them from cron or a timer and serve their folder with `src/serve.py`. It answers only the clients you trust: `--allow <address>` on a private network address (a tailnet one), `--same-user` on `127.0.0.1` for the programs of the user it runs as (Linux), such as a browser that user runs, or `--user <name>` for the programs of another local user:

```bash
python3 src/serve.py --dir pages/ --bind 127.0.0.1 --port 8954 --same-user
```

Add `--refresh '<command>'` to put a Refresh button on the pages: a press runs that command (your rebuild) on the server and reloads the page when it exits 0. Only trusted clients can press it, and nothing from the request reaches the command.

Every settings key: [`docs/settings.md`](docs/settings.md).

## Rules it keeps

- **Read-only.** It writes only the `--out` page (and `--out` facts for `collect.py`). `serve.py` answers reads only.
- **No guesses.** A source it cannot read is shown as "not read" with the reason, and counts as a problem.
- **No secrets in settings.** Settings name things (a project, a VM, a file path), never a secret value.

## License

MIT, see [LICENSE](LICENSE).
