#!/usr/bin/env python3
# Project cockpit: one self-contained HTML page for the project named on the command line.
# Run: python3 src/projects/build.py "<project name>" --config <settings.json> --out <page.html> [--team KEY] [--door-cwd DIR]
# Reads only the doors the settings "bin" names: registers, board (get, latest-update, milestones, issues, links, doc get Properties)
# and `git log` on local copies of the repositories Properties owns (never fetches).
# Inputs: the "project" part of the project's settings file (labels, thresholds, section order),
# the shared look (../look.json, ../template.html) and doors.py (the readings) beside this file.
# Writes only --out.
import argparse, datetime as dt, html, json, os, re
from types import SimpleNamespace as NS
from zoneinfo import ZoneInfo
from doors import gather

HERE = os.path.dirname(os.path.abspath(__file__))
LOOK = os.path.join(os.path.dirname(HERE), "look.json")
TEMPLATE = os.path.join(os.path.dirname(HERE), "template.html")
CLASSES = ("done", "work", "notstarted", "blocked", "unclassified")
e = lambda s: html.escape("" if s is None else str(s))

# ---- helpers
def nr(c, what, reason):
    return f'<p class="nr">{e(c.L["not_read"].format(what=c.L["what"][what], reason=reason))}</p>'

def got(c, key):
    """(value, nr-line): the reading's value, or None and the muted line saying why it is missing."""
    v, err = c.R[key]
    return (None, nr(c, key, err)) if err else (v, "")

def bounded(c, key, field):
    """(rows, nr-line, partial) of a door answer that carries `bounds`; non-empty bounds make the reading partial."""
    v, line = got(c, key)
    if v is None:
        return [], line, True
    b = v.get("bounds") or []
    return v.get(field) or [], (nr(c, key, b[0] + (f" (+{len(b) - 1} more)" if len(b) > 1 else "")) if b else ""), bool(b)

def ack_debt(c, project):
    """The operator's acknowledgment (settings "debt_ack") closes a project's older Debt rows of one kind."""
    ack, (v, _) = (c.cfg.get("debt_ack") or {}).get(project), c.R.get("debt", (None, None))
    if ack and isinstance(v, dict) and isinstance(v.get("debt"), list):
        v["debt"] = [r for r in v["debt"] if not (r.get("kind") == ack["kind"] and str(r.get("since") or "") <= ack["until"])]

def date(c, ts):
    try:
        return dt.datetime.fromisoformat(ts).astimezone(c.tz).strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        return ""

def row(body, tag=""):
    return '<div class="row">' + (f'<div class="tag">{e(tag)}</div>' if tag else "") + body + "</div>"

def fold(summary, inner, open_=False):
    return f'<details{" open" if open_ else ""}><summary>{summary}</summary>{inner}</details>'

def link(url, text):
    return f'<a href="{e(url)}">{e(text)}</a>' if url else e(text)

def bar(c, parts):
    """parts: (css class, words, n). One bar split by n, each part labeled with its words and number."""
    live, total = [p for p in parts if p[2]], sum(p[2] for p in parts)
    segs = "".join(f'<i class="{k}" style="width:{100 * n / total:.2f}%"></i>' for k, _, n in live)
    return (f'<div class="bar">{segs}</div><div class="legend">' + "".join(f"<span><b>{n}</b> {e(w)}</span>" for _, w, n in live) + "</div>") if live else ""

def klass(c, status):
    return c.cfg["status_class"].get(status, "unclassified")

def live_issues(c):
    return [i for i in (c.R["issues"][0] or []) if klass(c, i["status"]) != "canceled"]

# ---- the sections: each returns (html, empty)
def s_needs(c):
    rows, lines = [], []
    for key, kind in (("questions", "question"), ("actions", "action")):
        v, line = got(c, key)
        lines.append(line)
        rows += [(r.get("created_at") or "", kind, r) for r in v or []]
    out = "".join(row(fold(e(r.get("title")), f'<div class="body">{e(r.get("body") or r.get("question"))}</div>'),
                     f'{c.L[k]} · {c.L["age"].format(n=(c.now - dt.datetime.fromisoformat(t)).days)}')
                  for t, k, r in sorted(rows, key=lambda x: x[0]))
    owed, line, partial = bounded(c, "signoffs", "signoffs")
    if owed:
        docs = "".join(row(link(c.doc_url(d["document"]), d["document"]) + f' <span class="tag">'
                           f'{e(c.L["doc_changed"] if "changed" in d.get("reason", "") else c.L["doc_never"])}</span>') for d in owed)
        out += row(fold(e(c.L["docs_owed"].format(n=len(owed))), docs))
    c.needs = None if any(c.R[k][1] for k in ("questions", "actions")) or partial else len(rows) + len(owed)
    return out + "".join(lines) + line, c.needs == 0

def s_update(c):
    u, line = got(c, "update")
    if u is None:
        return line, False
    body, cut = (u.get("body") or "").strip(), c.cfg["fold_chars"]
    cut = (body.rfind(" ", 0, cut) if len(body) > cut else len(body)) + 1
    head = f'<div class="tag">{e(c.L["update_by"].format(date=date(c, u.get("createdAt")), author=u.get("author")))}</div>'
    md = lambda t: re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", e(t))   # the update's own bold, escaped first
    return head + f'<div class="body">{md(body[:cut])}</div>' + (fold(e(c.L["show_rest"]), f'<div class="body">{md(body[cut:])}</div>') if body[cut:] else ""), not body

def s_releases(c):
    iss, line = got(c, "issues")
    if iss is None:
        return line, False
    ms, mline = got(c, "milestones")
    names = [m[0] for m in ms] if ms is not None else list(dict.fromkeys(i["milestone"] for i in iss if i["milestone"]))
    target = {m[0]: (c.L["not_read_tile"] if m[2] else m[1]) for m in ms or []}
    out = [mline, c.bound_note]
    for name in names + [None]:
        mine = [i for i in live_issues(c) if i["milestone"] == name]
        if mine or name:
            n = lambda k: sum(klass(c, i["status"]) == k for i in mine)
            out.append(row(f'<b>{e(name or c.L["no_release"])}</b> <span class="tag">{e(target.get(name) or "")} · '
                           f'{e(c.L["issues_n"].format(n=len(mine)))}</span>' + bar(c, [(k, c.L["classes"][k], n(k)) for k in CLASSES])))
    return "".join(out), len(out) == 2 and not any(out)

def s_board(c):
    iss, line = got(c, "issues")
    if iss is None:
        return line, False
    groups = {}
    for i in live_issues(c):
        if klass(c, i["status"]) != "done":
            groups.setdefault(i["status"], []).append(i)
    order = c.cfg["status_order"]
    rank = lambda s: ({"blocked": 0, "unclassified": 2}.get(klass(c, s), 1), order.index(s) if s in order else 99, s)
    out = [c.bound_note, f'<p><b>{e(c.L["open_n"].format(n=sum(map(len, groups.values()))))}</b></p>' if groups else ""]
    for st in sorted(groups, key=rank):
        k = klass(c, st)
        rows = "".join(row(link(c.issue_url(i["identifier"]), i["title"]) + f' <span class="tag">{e(i["identifier"])}'
                           + (f' · {e(i["milestone"])}' if i["milestone"] else "") + "</span>") for i in groups[st])
        out.append(fold(f'<b>{e(st + " · " + c.L["unclassified_group"] if k == "unclassified" else st)}</b> · {len(groups[st])}',
                        rows, k not in c.cfg["folded_classes"]))
    return "".join(out), not groups

def s_problems(c):
    out, total, whole, folded = [], 0, True, {}
    dl, derr = c.R.get("defects", (None, "not read"))
    if dl is None:
        out.append(row(f'<span class="muted">{e(c.L["not_read"].format(what=c.L["defects_label"], reason=derr))}</span>')); whole = False
    else:
        total += len(dl)
        for d in sorted(dl, key=lambda d: d.get("last_seen") or d.get("created_at") or "", reverse=True):
            tags = "".join(f' <span class="tag">{e(str(x))}</span>' for x in (d.get("id"), d.get("requirement")) if x)
            seen = d.get("last_seen") or d.get("created_at")
            out.append(row(fold(e(d.get("title") or d.get("id")) + tags, f'<div class="body">{e(d.get("body") or "")}</div>'),
                           e(c.L["age"].format(n=(c.now - dt.datetime.fromisoformat(seen)).days)) if seen else ""))
    for d in c.R.get("checks", (None, None))[0] or []:
        if str(d.get("proof_state") or "").startswith("folded:"):
            req = d["proof_state"].split(":", 1)[1]
            folded[req] = folded.get(req, 0) + 1
    served = {r["requirement"]: r["open"] for r in (c.R["reqs"][0] or {}).get("requirements", [])}
    since = lambda r: c.L["since"].format(date=date(c, r.get("since")))
    for key in ("regressions", "chores", "debt"):
        rows, line, partial = bounded(c, key, key)
        out.append(line)
        whole &= not partial
        total += len(rows)
        if key == "regressions":
            out += [row(e(r["requirement"]) + (f' <span class="tag">{e(c.L["served_by"].format(ids=", ".join(served[r["requirement"]])))}</span>'
                                               if served.get(r["requirement"]) else ""),
                        f'{c.L["stopped" if r.get("state") == "not-run" else "failing"]} · {since(r)}') for r in rows]
        elif key == "chores":
            out += [row(f'{e(r.get("source"))}: {e(r.get("subject"))}', f'{c.L["chore"]} · {since(r)}') for r in rows]
        elif rows:
            rows = sorted(rows, key=lambda r: -folded.get(r.get("id"), 0))
            tag = lambda r: f' <span class="tag">{e(c.L["folded_defects"].format(n=folded[r["id"]]))}</span>' if folded.get(r.get("id")) else ""
            out.append(row(fold(e(c.L["debt"].format(n=len(rows))), "".join(row(e(f'{r.get("kind")} · {r.get("id") or r.get("from")}') + tag(r)) for r in rows))))
    c.problems = None if dl is None else len(dl)
    return "".join(out), whole and total == 0

def s_requirements(c):
    v, line = got(c, "reqs")
    if v is None:
        return line, False
    rs = v.get("requirements") or []
    n = lambda f: sum(f(r) for r in rs)
    parts = [("done", c.L["req_runs"], n(lambda r: not r.get("pending"))),
             ("work", c.L["req_served"], n(lambda r: bool(r.get("pending") and r.get("open")))),
             ("notstarted", c.L["req_unserved"], n(lambda r: bool(r.get("pending") and not r.get("open"))))]
    groups = (("done", lambda r: not r.get("pending")), ("work", lambda r: bool(r.get("pending") and r.get("open"))),
              ("notstarted", lambda r: bool(r.get("pending") and not r.get("open"))))
    name = lambda r: e(r.get("requirement") or r.get("key") or r.get("id")) + (f' <span class="muted">{e(r["title"])}</span>' if r.get("title") else "")
    lists = "".join(fold(f'{e(label)} · {n}', "".join(row(name(r) + "".join(f' <span class="tag">{e(i)}</span>' for i in r.get("open") or []))
                                                      for r in rs if f(r)))
                    for (k, label, n), (_, f) in zip(parts, groups) if n)
    return f'<p><b>{e(c.L["req_total"].format(n=len(rs)))}</b></p>' + bar(c, parts) + lists, not rs

def sub(text):
    return f'<div class="tag">{e(text)}</div>'

def listing(c, key, items):
    """A short list under its count, or the one line saying it is empty."""
    return fold(e(c.L[key].format(n=len(items))), "".join(items), True) if items else f'<p class="empty">{e(c.L[key + "_none"])}</p>'

def s_files(c):
    v, line = got(c, "files")
    if v is None:
        return line, False
    fl, L, rows = c.cfg["files"]["flag"], c.L, v["rows"]
    counted = [r for r in rows if r["said"] is not None]
    off = [r for r in counted if abs(r["now"] - r["said"]) > max(fl["lines"], r["said"] * fl["percent"] / 100)]
    one = lambda r: row(f'<b>{e(r["name"])}</b>' + (f' <b class="warn">{e(L["file_off"].format(**fl))}</b>' if r in off else "") + sub(
                        (L["not_counted"] if r["said"] is None else L["file_nums"].format(said=r["said"], now=r["now"], diff=f'{r["now"] - r["said"]:+d}'))
                        + f' · {r["source"]}'))
    rest = [r for r in rows if r not in off]
    return (f'<p><b>{e(L["files_total"].format(rows=len(rows), said=sum(r["said"] for r in counted), now=sum(r["now"] for r in counted), off=len(off)))}</b></p>'
            + "".join(map(one, off)) + (fold(e(L["files_within"].format(n=len(rest))), "".join(map(one, rest))) if rest else "")
            + listing(c, "files_missing", [row(e(p) + sub(r["name"])) for r in rows for p in r["missing"]])
            + listing(c, "files_uncovered", [row(e(f)) for f in v["uncovered"]])), not rows

def s_slop(c):
    v, line = got(c, "slop")
    if v is None:
        return line, False
    sc, L = c.cfg["slop"], c.L
    measure = lambda s: {"commits": s["n"], "fixes": s["fix"], "churn": s["churn"] / max(s["lines"], 1)}
    why = lambda s: [L["hot_why"][k].format(n=n, days=sc["days"]) for k, n in sc["hot"].items() if measure(s)[k] >= n]
    fs = sorted(v["files"], key=lambda s: (-s["n"], -s["fix"], s["file"]))
    hot, top = [s for s in fs if why(s)], max([s["n"] for s in fs] or [1])
    nums = lambda s: L["slop_nums"].format(**{**s, "days": sc["days"], "recent": sc["recent_days"], "churn": measure(s)["churn"]}) + (" · " + L["slop_ids"].format(n=len(s["ids"]), ids=", ".join(s["ids"])) if s["ids"] else "")
    hrow = lambda s: row(f'<b>{e(s["file"])}</b><div class="bar"><i class="work" style="width:{100 * s["n"] / top:.1f}%"></i></div>'
                         f'<div class="legend">{e(nums(s))}</div><div class="warn tag">{e(L["slop_hot"].format(why="; ".join(why(s))))}</div>')
    rest = [row(e(s["file"]) + sub(nums(s))) for s in fs if s not in hot]
    pat = [row(e(s["file"][len(sc["patches"]):]) + sub(L["patch_nums"].format(days=sc["days"], **s))) for s in v["patches"]]
    k = sc["hot_shown"]
    return (f'<p><b>{e(L["slop_total"].format(hot=len(hot), n=len(fs), days=sc["days"]))}</b></p>' + "".join(map(hrow, hot[:k]))
            + (fold(e(L["slop_more"].format(n=len(hot[k:]))), "".join(map(hrow, hot[k:]))) if hot[k:] else "")
            + (fold(e(L["slop_rest"].format(n=len(rest))), "".join(rest)) if rest else "")
            + (fold(e(L["patches"].format(dir=sc["patches"], n=len(pat))), "".join(pat), True) if pat else "")), not fs and not pat

def s_decisions(c):
    rows, lines = [], []
    for key, kind in (("adr", "decision"), ("rulings", "ruling")):
        v, line = got(c, key)
        lines.append(line)
        rows += [(r.get("when") or "", r.get("created_at") or "", kind, r) for r in v or []]
    out = "".join(row(fold(f'{e(w)} · {e(c.L[k])} · {e(r.get("short_name"))}',
                           f'<div class="body">{e(r.get("adr") or r.get("body") or r.get("words"))}</div>'))
                  for w, _, k, r in sorted(rows, key=lambda x: x[:2], reverse=True)[:c.cfg["decisions_shown"]])
    return out + "".join(lines), not rows and not any(lines)

def s_changes(c):
    p, line = got(c, "props")
    if p is None:
        return line, False
    out = []
    for repo, v, err in c.R["git"]:
        if err:
            out.append(nr(c, "git", f"{repo}: {err}"))
            continue
        f = v["fetched"]
        known = c.L["known_up_to"].format(time=f.strftime("%H:%M"), zone=c.cfg["timezone_label"], date=f.strftime("%-d %b")) if f else c.L["never_fetched"]
        rows = "".join(row(e(s), date(c, t)) for t, s in v["rows"]) or f'<p class="empty">{e(c.L["no_changes"])}</p>'
        out.append(f'<div class="panel"><b>{e(repo)}</b> <span class="tag">{e(known)}</span>{rows}</div>')
    return "".join(out), not out

def server_name(x):
    """A server a project owns: its name, whether written as a name or as a record ({"server"|"name"|"host"|"id": ...})."""
    if isinstance(x, dict):
        return next((str(x[k]) for k in ("server", "name", "host", "id") if x.get(k)), json.dumps(x, ensure_ascii=False))
    return str(x)

def s_places(c):
    lk, l1 = got(c, "links")
    pr, l2 = got(c, "props")
    out = [l1, l2] + [row(link(x["url"], x["label"])) for x in lk or []]
    if pr:
        servers, svcs = (pr.get("owns") or {}).get("servers") or [], pr.get("services") or {}
        svc = [f'{x.get("platform")} · {x.get("feature")}' for k in svcs for x in svcs[k]]
        if servers:
            out.append(row(f'<b>{e(c.L["servers"])}</b> {e(", ".join(map(server_name, servers)))}'))
        if svc:
            out.append(row(f'<b>{e(c.L["services"])}</b> ' + (fold(str(len(svc)), "".join(row(e(s)) for s in svc))
                                                           if len(svc) > c.cfg["list_fold"] else e(", ".join(svc)))))
    return "".join(out), not "".join(out)

SECTIONS = {k[2:]: v for k, v in globals().items() if k.startswith("s_")}

def tile(c, t):
    p, v, s, cls = c.R["project"][0], c.L["not_read_tile"], "", ""
    if t["id"] == "status" and p:
        h = c.cfg["health"].get(p.get("health"), [p.get("health") or "", ""])
        v, s = p.get("status"), f"{h[1]} {h[0]}".strip()
    elif t["id"] == "target" and p:
        v = p.get("target") or c.L["no_date"]
        if p.get("target") and p.get("status_type") not in c.cfg["finished_status_types"]:
            n = (dt.date.fromisoformat(p["target"]) - c.now.date()).days
            s = c.L["days_left"].format(n=n) if n > 0 else c.L["due_today"] if n == 0 else "⚠ " + c.L["days_late"].format(n=-n)
            cls = "warn" if n < 0 else ""
    elif t["id"] in ("needs", "problems") and getattr(c, t["id"], None) is not None:
        v = getattr(c, t["id"])
    tag, href = ("a", f' href="#{t["link"]}"') if t.get("link") else ("div", "")
    return f'<{tag} class="tile"{href}><div class="k">{e(t["label"])}</div><div class="v {cls}">{e(v)}</div><div class="s">{e(s)}</div></{tag}>'

def main():
    ar = argparse.ArgumentParser(description=__doc__)
    ar.add_argument("project")
    ar.add_argument("--out", required=True)
    ar.add_argument("--team")
    ar.add_argument("--config", required=True)
    ar.add_argument("--door-cwd")
    a = ar.parse_args()
    cfg = json.load(open(a.config))["project"]
    tz = ZoneInfo(cfg["timezone"])
    c = NS(cfg=cfg, L=cfg["labels"], tz=tz, now=dt.datetime.now(tz), door_cwd=a.door_cwd or cfg["door_cwd"], team=a.team)
    c.R = gather(c, a.project)
    ack_debt(c, a.project)
    proj = c.R["project"][0] or {}
    m = re.match(r"(https://[^/]+/[^/]+)/project/", proj.get("url") or "")
    c.issue_url = lambda i: f"{m.group(1)}/issue/{i}" if m else None
    c.doc_url = lambda d: next((x["url"] for x in c.R["links"][0] or [] if x["url"].endswith("/" + d.split("/", 1)[-1])), None)
    n = len(c.R["issues"][0] or [])
    c.bound_note = nr(c, "issues", c.L["bound_hit"].format(n=n)) if n and n >= cfg["issue_bound"] else ""
    body = {s["id"]: SECTIONS[s["id"]](c) for s in cfg["sections"]}  # before the tiles: they count what the sections read
    secs = "".join(f'<section id="{s["id"]}"><h2>{i}. {e(s["title"])}</h2><p class="q">{e(s["question"])}</p><div class="panel">'
                   + (f'<p class="empty">{e(s["empty"])}</p>' if body[s["id"]][1] else body[s["id"]][0]) + "</div></section>"
                   for i, s in enumerate(cfg["sections"], 1))
    pal = lambda k: ";".join(f"--{n}:{v}" for n, v in json.load(open(LOOK))["colors"][k].items())
    colors = (f":root{{{pal('light')}}}@media(prefers-color-scheme:dark){{:root:not([data-theme=light]){{{pal('dark')}}}}}"
              f":root[data-theme=dark]{{{pal('dark')}}}:root[data-theme=light]{{{pal('light')}}}")
    t, name = c.now, proj.get("project_name") or a.project
    head = (f'<header><h1>{e(name)}</h1><div class="sub">{e(proj.get("description") or "")}</div>'
            + ("" if proj else nr(c, "project", c.R["project"][1]))
            + f'<div class="hrow"><span>{e(c.L["read_at"].format(time=t.strftime("%H:%M"), zone=cfg["timezone_label"], date=t.strftime("%-d %b")))}</span> '
            + (link(proj.get("url"), c.L["board_link"]) if proj.get("url") else "")
            + f'<button id="tg" type="button">{e(c.L["toggle"])}</button></div></header>')
    tiles = '<div class="tiles">' + "".join(tile(c, x) for x in cfg["tiles"]) + "</div>"
    head = statusbar(c, name) + head
    page = open(TEMPLATE).read()
    open(a.out, "w").write(page.replace("{{COLORS}}", colors).replace("{{TITLE}}", e(name)).replace("{{BODY}}", head + tiles + secs))

def statusbar(c, project):
    """Every register in one row, the open ones first: a chip per register with its open count, linked to its rows."""
    def n(key, mine=False):
        rows, err = c.R.get(key, (None, "not read"))
        if rows is None:
            return None
        if isinstance(rows, dict):
            rows = next((v for v in rows.values() if isinstance(v, list)), [])
        if mine:
            rows = [r for r in rows if r.get("unit") == project]
        return len(rows)
    defects = c.R.get("defects", (None, ""))[0]
    chips = [(lab, cnt, anchor) for lab, cnt, anchor in (
        (c.L["bar"]["questions"], n("questions"), "needs"), (c.L["bar"]["actions"], n("actions"), "needs"),
        (c.L["bar"]["asks"], n("asks", True), "needs"), (c.L["bar"]["crs"], n("crs", True), "needs"),
        (c.L["bar"]["directives"], n("directives", True), "needs"),
        (c.L["bar"]["defects"], None if defects is None else len(defects), "problems"),
        (c.L["bar"]["regressions"], n("regressions"), "problems"), (c.L["bar"]["chores"], n("chores"), "problems"),
        (c.L["bar"]["debt"], n("debt"), "problems"), (c.L["bar"]["signoffs"], n("signoffs"), "needs"),
        (c.L["bar"]["adr"], n("adr_open"), "decisions"), (c.L["bar"]["rulings"], n("rulings_open"), "decisions"))]
    chips.sort(key=lambda x: (not x[1], x[1] is None))
    chip = lambda lab, cnt, anchor: (f'<a class="chip{" open" if cnt else ""}" href="#{anchor}">{e(lab)} '
                                     f'<b>{"—" if cnt is None else cnt}</b></a>')
    return '<nav class="regbar">' + "".join(chip(*x) for x in chips) + "</nav>"

if __name__ == "__main__":
    main()
