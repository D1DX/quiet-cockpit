# The doors: every reading the cockpit page shows, each returned as (value, reason) and never raised.
# Doors: the registers and board commands the settings "bin" names (registers, board, Properties) and `git log` on local repository copies (never fetches).
import datetime as dt, fnmatch, glob, json, os, re, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))


def run(argv, cwd=None, timeout=120, parse=False):
    """One door call -> (value, reason); exactly one of them is None."""
    try:
        p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except Exception as ex:  # a missing binary or a timeout is a reading that failed, not a crash
        return None, f"{type(ex).__name__}: {ex}"[:200]
    if p.returncode:
        lines = [l for l in (p.stderr or p.stdout).strip().splitlines() if l.strip()]
        return None, (lines[-1] if lines else f"exit {p.returncode}")[:200]
    if not parse:
        return p.stdout, None
    try:
        return json.loads(p.stdout), None
    except ValueError:
        return None, "the door answered nothing" if not p.stdout.strip() else "the answer was not JSON"

def candidates(cfg):
    yield (run(["git", "-C", HERE, "rev-parse", "--show-toplevel"])[0] or "").strip()
    for root in cfg["repo_roots"]:
        for depth in range(cfg["repo_depth"] + 1):
            for g in sorted(glob.glob(os.path.expanduser(root) + "/*" * depth + "/.git")):
                yield os.path.dirname(g)

def find_repo(cfg, repo):
    """(local path, remote name) of the first local copy whose remote url ends in <repo>."""
    pat = re.compile(r"[/:]" + re.escape(repo) + r"(\.git)?/?$")
    for c in candidates(cfg):
        for line in (run(["git", "-C", c, "remote", "-v"])[0] or "").splitlines():
            name, url = (line.split() + ["", ""])[:2]
            if pat.search(url):
                return c, name
    return None, None

def read_repo(c, entry):
    path, remote = find_repo(c.cfg, entry["repo"])
    if not path:
        return None, c.L["no_local_copy"].format(repo=entry["repo"])
    spec = list(entry.get("paths") or ["."]) + [f":(exclude,glob){x}" for x in entry.get("excludes") or []]
    out, err = run(["git", "-C", path, "log", f"{remote}/{c.cfg['main_branch']}", "-n", str(c.cfg["changes_shown"]),
                    "--format=%aI%x1f%s", "--", *spec])
    if err:
        return None, err
    common, _ = run(["git", "-C", path, "rev-parse", "--path-format=absolute", "--git-common-dir"])
    try:
        fetched = dt.datetime.fromtimestamp(os.path.getmtime(os.path.join(common.strip(), "FETCH_HEAD")), c.tz)
    except (OSError, AttributeError):
        fetched = None
    return {"rows": [l.split("\x1f", 1) for l in out.splitlines() if l], "fetched": fetched}, None

def properties(text):
    m = re.search(r"```json\s*(.*?)```", text or "", re.S)
    try:
        return (json.loads(m.group(1)), None) if m else (None, "the Properties document holds no JSON block" if (text or "").strip() else "the Properties document is empty")
    except ValueError as ex:
        return None, f"Properties JSON: {ex}"

def document_signoffs(c, project):
    """Use the document door's current state, not register hashes keyed by another path form."""
    docdoor = os.path.expanduser(c.cfg["bin"]["documents"])
    out, err = run([docdoor, "governed"], timeout=c.cfg["door_timeout_seconds"])
    if err:
        return None, err
    entries = []
    for line in out.splitlines():
        parts = line.split("\t", 2)
        if len(parts) != 3:
            return None, "the document door returned a malformed governed-document row"
        repo, path, owner = parts
        if owner == project:
            if os.path.isabs(path) or ".." in path.split("/"):
                return None, f"the governed path is not repository-relative: {path}"
            entries.append((repo, path))
    owed = []
    reasons = {
        "edited-after-approval": "changed since it was signed",
        "reopened": "changed since it was reviewed",
        "reviewed": "reviewed but not signed",
        "invalid": "invalid sign-off",
        "unsigned": "never signed",
    }
    for repo, path in entries:
        root, _ = find_repo(c.cfg, repo)
        if not root:
            return None, c.L["no_local_copy"].format(repo=repo)
        state_out, state_err = run([docdoor, "state", os.path.join(root, path)], cwd=root,
                                   timeout=c.cfg["door_timeout_seconds"])
        if state_err:
            return None, f"{path}: {state_err}"
        first = (state_out.splitlines() or [""])[0]
        status = re.search(r"\b(approved-clean|edited-after-approval|reviewed|reopened|invalid|unsigned)\b", first)
        if not status:
            return None, f"{path}: the document door returned an unrecognized state"
        state = status.group(1)
        if state != "approved-clean":
            owed.append({"document": path, "reason": reasons[state]})
    return {"signoffs": owed, "bounds": []}, None


def gather(c, project):
    cfg, R = c.cfg, {}
    db = lambda *a: run([os.path.expanduser(cfg["bin"]["registers"]), *a], c.door_cwd, cfg["door_timeout_seconds"], True)
    ap = lambda *a, parse=True: run([os.path.expanduser(cfg["bin"]["board"])] + (["--team", c.team] if c.team else []) + list(a),
                                   None, cfg["door_timeout_seconds"], parse)
    R["project"] = ap("get", project)
    c.team = c.team or ((R["project"][0] or {}).get("teams") or [None])[0]
    for k in ("latest-update", "links", "issues"):
        R[{"latest-update": "update"}.get(k, k)] = ap(k, project)
    text, err = ap("milestones", project, parse=False)
    R["milestones"] = (None, err) if err else ([], None)
    for line in (text or "").splitlines():
        mid, _, name = line.partition("\t")
        got_, gerr = ap("milestone-get", project, mid)
        R["milestones"][0].append((name, (got_ or {}).get("target"), gerr))
    text, err = ap("doc", "get", project, "Properties", parse=False)
    R["props"] = (None, err) if err else properties(text)
    for en in ((R["props"][0] or {}).get("owns") or {}).get("repos") or []:   # the registers door resolves a project's repo from its cwd
        path, _ = find_repo(cfg, en["repo"])
        if path:
            c.door_cwd = path
            break
    for k, a in (("questions", ("open-questions", "list", project, "--open")), ("actions", ("actions", "list", project, "--open")),
                 ("asks", ("asks", "list", "--open")), ("crs", ("change-requests", "list", "--open")), ("directives", ("directives", "list", "--open")),
                 ("regressions", ("regressions", project)), ("chores", ("chores", project)),
                 ("debt", ("debt", project)), ("reqs", ("requirement-issues", project)), ("adr", ("adr", "list", project)),
                 ("rulings", ("rulings", "list", project))):
        R[k] = db(*a)
    R["signoffs"] = document_signoffs(c, project)
    for k in ("adr", "rulings"):   # what stands but no folded document cites yet: the open part of a Registry
        rows, err = R[k]
        if err or c.door_cwd is None:
            R[k + "_open"] = (None, err or "no checkout")
            continue
        rows = rows if isinstance(rows, list) else next((v for v in (rows or {}).values() if isinstance(v, list)), [])
        text = "".join(open(f, encoding="utf-8").read() for g in cfg["fold_documents"] for f in glob.glob(os.path.join(c.door_cwd, g)))
        R[k + "_open"] = ([r for r in rows if r.get("status") not in ("voided", "void") and not re.search(re.escape(r["id"]) + r"\b", text)], None)
    # Defects: the project's open rows of the Defects register, each a requirement that worked and stopped working
    rows, err = db("defects", "list", project, "--open")
    R["defects"] = (None, err) if err else (rows if isinstance(rows, list) else next((v for v in (rows or {}).values() if isinstance(v, list)), []), None)
    rows, err = db("checks", "list")   # failing checks folded into a requirement: the Debt rows they belong to are tagged
    R["checks"] = (None, err) if err else ([x for x in rows or [] if x.get("issue") == project and x.get("overall") == "FAIL"], None)
    R["git"] = [(en["repo"], *read_repo(c, en)) for en in ((R["props"][0] or {}).get("owns") or {}).get("repos") or []]
    R["files"], R["slop"] = read_code(c, ((R["props"][0] or {}).get("owns") or {}).get("repos") or [])
    return R

def git_lines(path, ref, roots):
    """{tracked file: lines} at ref under roots; a binary or empty file counts 0. An empty root is the whole repository."""
    roots = [r or "." for r in roots]
    names, err = run(["git", "-C", path, "ls-tree", "-r", "--name-only", ref, "--", *roots])
    if err:
        return None, err
    lines = dict.fromkeys(names.splitlines(), 0)
    for l in (run(["git", "-C", path, "grep", "-I", "-c", "", ref, "--", *roots])[0] or "").splitlines():
        f, _, n = l[len(ref) + 1:].rpartition(":")
        lines[f] = int(n)
    return lines, None

def match(f, p, root):
    """A path from the file-tree document: a bare name matches anywhere, a folder matches all under it, globs as written."""
    return fnmatch.fnmatchcase(os.path.basename(f), p) if "/" not in p else fnmatch.fnmatchcase(f, root + p + ("*" if p.endswith("/") else ""))

def file_rows(doc, lines, fc):
    """Each row of the document's table, resolved to the tracked files it names, its lines then and now.
    A folder yields to a deeper folder another row names: `memory/configs/` leaves `memory/configs/trial/` to its own row."""
    root, rows, parsed = fc["root"], [], []
    under = [f for f in lines if f.startswith(root)]
    for l in [l for l in doc.splitlines() if l.startswith("|")][2:]:   # past the header and its rule
        cells = [x.strip() for x in l.strip().strip("|").split("|")]
        ticks = re.findall(r"`([^`]+)`", cells[0])
        tail = re.sub(r"\(\d+\)", "", cells[0].rsplit("`", 1)[-1]).strip(" ,") if ticks else ""   # "`dir/` a, b" names files in dir/
        parsed.append((cells, ticks[:-1] + ([ticks[-1] + n.strip() for n in tail.split(",")] if tail else ticks[-1:])))
    folders = {p for _, ps in parsed for p in ps if p.endswith("/")}
    for cells, pats in parsed:
        deeper = lambda p, f: any(q != p and q.startswith(p) and q not in pats and match(f, q, root) for q in folders) if p.endswith("/") else False
        hit = {p: [f for f in under if match(f, p, root) and not deeper(p, f)] for p in pats}
        files, said = sorted({f for v in hit.values() for f in v}), int(cells[2]) if cells[2].isdigit() else None
        rows.append({"name": cells[0].replace("`", ""), "said": said, "now": None if said is None else sum(lines[f] for f in files),
                     "source": cells[3], "files": files, "missing": [p for p, v in hit.items() if not v]})
    covered = {f for r in rows for f in r["files"]}
    return {"rows": rows, "uncovered": [f for f in under if f not in covered and any(fnmatch.fnmatchcase(f, g) for g in fc["uncovered"])]}

def slop(path, ref, lines, sc, team, now):
    """Per tracked file: commits in the window (side branches and reverted work included) and the recent part, fixes, issue ids, lines added plus removed."""
    out, err = run(["git", "-C", path, "log", ref, "--no-merges", "--no-renames", f"--since={sc['days']} days ago", "--format=%x1e%ct%x1f%s",
                    "--numstat", "--", *sc["paths"], *[f":(exclude,glob){x}" for x in sc["excludes"]]])
    if err:
        return None, err
    per, recent = {}, now.timestamp() - sc["recent_days"] * 86400
    for rec in out.split("\x1e")[1:]:
        head, *stat = rec.strip("\n").split("\n")
        t, s = head.split("\x1f", 1)
        for a, r, f in (x.split("\t", 2) for x in stat if x):
            if f in lines:
                per.setdefault(f, []).append((int(t), s, sum(int(n) for n in (a, r) if n != "-")))
    ids = lambda cs: sorted({i for _, s, _ in cs for i in re.findall(rf"\b{re.escape(team)}-\d+\b", s)} if team else [], key=lambda i: int(i.split("-")[1]))
    stat = lambda f, cs: {"file": f, "lines": lines[f], "n": len(cs), "m": sum(t >= recent for t, _, _ in cs), "ids": ids(cs),
                          "fix": sum(bool(re.match(r"fix\b", s)) for _, s, _ in cs), "churn": sum(x for *_, x in cs)}
    return {"files": [stat(f, cs) for f, cs in per.items()],
            "patches": [stat(f, per.get(f, [])) for f in sorted(lines) if f.startswith(sc["patches"])]}, None

def read_code(c, repos):
    """(Files, Slop map) readings from the first local copy of the project's repositories, at its origin/main (never fetches)."""
    fc, sc = c.cfg["files"], c.cfg["slop"]
    for en in repos:
        path, remote = find_repo(c.cfg, en["repo"])
        if not path:
            continue
        ref = f"{remote}/{c.cfg['main_branch']}"
        lines, err = git_lines(path, ref, sorted({fc["root"].rstrip("/"), *sc["paths"]}))
        if err:
            return (None, err), (None, err)
        doc, derr = run(["git", "-C", path, "show", f"{ref}:{fc['doc']}"])
        return ((None, derr) if derr else (file_rows(doc, lines, fc), None)), slop(path, ref, lines, sc, c.team, c.now)
    why = c.L["no_local_copy"].format(repo=", ".join(r["repo"] for r in repos)) if repos else c.L["no_repo"]
    return (None, why), (None, why)
