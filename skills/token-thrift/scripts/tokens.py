#!/usr/bin/env python3
"""Show where Claude Code tokens went, from the session transcripts on this machine.

  tokens.py report [--days N] [--project NAME] [--session ID] [--top N] [--json]
  tokens.py sessions [--days N]           list sessions with their totals
  tokens.py compare BEFORE AFTER          two session ids (prefixes are fine)
  tokens.py file TEXT [--days N]          how often files whose path contains TEXT were read
  tokens.py tips                          the habits that matter most

Runs locally and sends nothing. It prints counts only: no prompts, replies, commands, file
names or tool output. The one exception is opt-in: report --names shows the paths of files
that were read repeatedly.

Two kinds of number appear. API usage is what Claude Code recorded from each response.
Figures marked ~ are estimates from text length (about 4 characters per token) and are
good for ranking, not for billing.
"""
import argparse
import calendar
import collections
import glob
import hashlib
import json
import os
import re
import sys
import time

C = collections.Counter

# Price relative to one base input token, from Anthropic's price table read on 2026-12-23.
# Output is 5x on every listed model, 5-minute cache writes 1.25x, 1-hour cache writes 2x.
OUT, W5, W60 = 5.0, 1.25, 2.0


def read_weight(model):
    m = model or ""
    if re.search(r"(?:fable|mythos)-5-[12](?!\d)", m):
        return 0.025
    if re.search(r"(?:opus|sonnet)-5-[56](?!\d)", m):
        return 0.05
    return 0.1


def is_claude(model):
    """Gateways can put other models behind Claude Code. Their prices are unknown, and they
    may report no caching, which would look like a giant cache failure."""
    return "claude" in (model or "").lower()


KNOWN_PROGRAMS = set(
    "git gh npm npx pnpm yarn bun node deno python pip uv poetry pytest tox ruff mypy black flake8 pylint cargo rustc go "
    "make cmake ninja gradle gradlew mvn dotnet msbuild docker docker-compose kubectl helm terraform aws gcloud az tsc "
    "eslint prettier jest vitest playwright curl wget cat head tail sed awk grep rg find fd ls tree wc sort uniq cut tr "
    "jq diff echo printf cp mv rm mkdir touch chmod ps kill sleep tar zip unzip ssh scp psql sqlite3 mysql ffmpeg java "
    "javac ruby bundle php composer swift xcodebuild claude powershell pwsh cmd for while if test export source timeout "
    "xargs tee du df which env date ".split())


def program(command):
    """First program name of a shell command, only if it is a well-known one."""
    text = re.sub(r"^\s*(?:cd\s+(?:\"[^\"]*\"|'[^']*'|\S+)\s*(?:&&|;)\s*|[A-Za-z_]\w*=\S*\s+|#[^\n]*\n)+", "", command or "")
    m = re.match(r"\s*[\"'&]*\s*([^\s\"';|&()]+)", text)
    if not m:
        return "other"
    name = re.split(r"[\\/]", m.group(1))[-1].lower()
    name = re.sub(r"\.(?:exe|cmd|bat)$", "", name)
    name = re.sub(r"^(python|pip)[\d.]+$", r"\1", name)
    return name if name in KNOWN_PROGRAMS else "other"


def est(chars):
    return int(round(chars / 4.0))


def result_size(content):
    """(characters, images) of a tool_result body as the model saw it."""
    if isinstance(content, str):
        return len(content), 0
    chars = images = 0
    for block in content if isinstance(content, list) else []:
        if isinstance(block, dict):
            if block.get("type") == "text":
                chars += len(block.get("text") or "")
            elif block.get("type") in ("image", "document"):
                images += 1
            else:
                chars += len(json.dumps(block.get("content", ""), ensure_ascii=False))
    return chars, images


def usage_of(message):
    u = message.get("usage") or {}

    def num(key, src=u):
        v = src.get(key)
        return v if isinstance(v, (int, float)) else 0
    write = num("cache_creation_input_tokens")
    split = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
    hour = min(write, num("ephemeral_1h_input_tokens", split))
    return {"input": num("input_tokens"), "write5": write - hour, "write60": hour,
            "read": num("cache_read_input_tokens"), "output": num("output_tokens")}


def weighted(u, model):
    return u["input"] + u["write5"] * W5 + u["write60"] * W60 + u["read"] * read_weight(model) + u["output"] * OUT


class Thread:
    """One transcript file: a main conversation or one subagent."""

    def __init__(self, path, session, sub):
        self.path, self.session, self.sub = path, session, sub
        self.requests = {}      # message id -> {usage, model, t, order}
        self.results = []       # tool results, in order
        self.compactions = []   # request counts at which a compaction happened
        self.bad = 0


def parse_time(text):
    try:
        return calendar.timegm(time.strptime(text[:19], "%Y-%m-%dT%H:%M:%S"))
    except (TypeError, ValueError):
        return 0


def load(path, session, sub, seen_messages, seen_results, since):
    th = Thread(path, session, sub)
    calls = {}
    try:
        fh = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return th
    with fh:
        for line in fh:
            if '"type"' not in line:
                continue
            try:
                rec = json.loads(line)
            except (ValueError, RecursionError):
                th.bad += 1
                continue
            if not isinstance(rec, dict) or rec.get("type") not in ("assistant", "user"):
                continue
            msg = rec.get("message")
            if not isinstance(msg, dict):
                continue
            when = parse_time(rec.get("timestamp"))
            if rec.get("isCompactSummary"):
                th.compactions.append(len(th.requests))
            blocks = msg.get("content") if isinstance(msg.get("content"), list) else []
            if rec["type"] == "assistant":
                for b in blocks:
                    if isinstance(b, dict) and b.get("type") == "tool_use":
                        calls[b.get("id")] = (b.get("name") or "?", b.get("input") if isinstance(b.get("input"), dict) else {})
                mid = msg.get("id") or rec.get("uuid")
                if msg.get("model") == "<synthetic>" or rec.get("isApiErrorMessage") or not msg.get("usage"):
                    continue
                use = usage_of(msg)
                if mid in th.requests:
                    # One response is stored as one record per content block, each repeating the
                    # usage. Keep the largest value: early records can hold a partial count.
                    old = th.requests[mid]["u"]
                    for k in old:
                        old[k] = max(old[k], use[k])
                elif mid not in seen_messages and when >= since:
                    # Resumed and forked sessions copy earlier records into a new file.
                    seen_messages.add(mid)
                    th.requests[mid] = {"u": use, "model": msg.get("model") or "?", "t": when}
            else:
                for b in blocks:
                    if not isinstance(b, dict) or b.get("type") != "tool_result":
                        continue
                    uid = b.get("tool_use_id")
                    if uid in seen_results or when < since:
                        continue
                    seen_results.add(uid)
                    name, inp = calls.get(uid, ("?", {}))
                    chars, images = result_size(b.get("content"))
                    th.results.append({"tool": name, "chars": chars, "images": images, "at": len(th.requests), "epoch": len(th.compactions),
                                       "error": bool(b.get("is_error")), "input": inp})
    return th


def config_dir():
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")


def discover(root, project=None, session=None, since=0):
    """Yield (path, session id, is_subagent)."""
    for path in sorted(glob.glob(os.path.join(glob.escape(root), "**", "*.jsonl"), recursive=True), key=os.path.getmtime):
        parts = os.path.relpath(path, root).split(os.sep)
        if len(parts) < 2 or os.path.getmtime(path) < since:
            continue
        sub = "subagents" in parts
        sid = parts[parts.index("subagents") - 1] if sub else parts[-1][:-6]
        if sub and not os.path.basename(path).startswith("agent-"):
            continue
        if project and re.sub(r"[^a-z0-9]", "-", project.lower()) not in parts[0].lower():
            continue
        if session and not sid.startswith(session):
            continue
        yield path, sid, sub


def collect(root, project=None, session=None, days=None):
    since = time.time() - days * 86400 if days else 0
    messages, results, threads = set(), set(), []
    for path, sid, sub in discover(root, project, session, since):
        th = load(path, sid, sub, messages, results, since)
        if th.requests or th.results:
            threads.append(th)
    return threads


def add_usage(total, u):
    for k, v in u.items():
        total[k] += v


def _file_key(inp):
    path = inp.get("file_path") or inp.get("notebook_path")
    return os.path.normcase(os.path.normpath(str(path))) if path else None


def analyse(threads, top=10, names=False):
    total, models, scope, cost = C(), {}, {"main": C(), "subagents": C()}, C()
    tools, programs, largest, rereads = {}, {}, [], C()
    reread_tokens, first_context, rebuilds = C(), [], C()
    rebuild_tokens = C()
    images = errors = requests = 0
    foreign = C()
    paths = {}
    for th in threads:
        reqs = list(th.requests.values())
        requests += len(reqs)
        prev = None
        for i, r in enumerate(reqs):
            u, name = r["u"], "subagents" if th.sub else "main"
            if not is_claude(r["model"]):
                foreign.update(requests=1, input=u["input"] + u["write5"] + u["write60"] + u["read"], output=u["output"])
                prev = None
                continue
            add_usage(total, u)
            add_usage(scope[name], u)
            scope[name]["requests"] += 1
            add_usage(models.setdefault(r["model"], C()), u)
            models[r["model"]]["requests"] += 1
            w = weighted(u, r["model"])
            cost["total"] += w
            cost[name] += w
            cost["output"] += u["output"] * OUT
            cost["read"] += u["read"] * read_weight(r["model"])
            cost["write"] += u["write5"] * W5 + u["write60"] * W60
            cost["input"] += u["input"]
            size = u["input"] + u["write5"] + u["write60"] + u["read"]
            if prev is None:
                if th.sub and i == 0:
                    first_context.append(size)
            elif prev["size"] > 5000 and u["read"] < prev["size"] * 0.5:
                # Most of the previous prefix was not read back from cache: it was paid for again.
                if i in th.compactions:
                    why = "after compaction (expected)"
                elif r["model"] != prev["model"]:
                    why = "model switch"
                elif r["t"] - prev["t"] > 3600:
                    why = "idle over 1 hour"
                elif r["t"] - prev["t"] > 300:
                    why = "idle over 5 minutes"
                else:
                    why = "prefix changed or other"
                rebuilds[why] += 1
                rebuild_tokens[why] += max(0, size - u["read"])
            prev = {"size": size, "model": r["model"], "t": r["t"]}
        files = {}
        for res in th.results:
            tokens = est(res["chars"])
            end = th.compactions[res["epoch"]] if res["epoch"] < len(th.compactions) else len(reqs)
            # A result stays in context, so each later request until compaction reads it again.
            carried = tokens * max(0, end - res["at"] - 1)
            images += res["images"]
            errors += res["error"]
            row = tools.setdefault(res["tool"], C())
            row.update(calls=1, tokens=tokens, carried=carried, errors=int(res["error"]))
            label = res["tool"]
            if res["tool"] in ("Bash", "PowerShell"):
                prog = program(str(res["input"].get("command", "")))
                programs.setdefault(prog, C()).update(calls=1, tokens=tokens, carried=carried)
                label += " (%s)" % prog
            largest.append((tokens, carried, label, th.session[:8], th.sub))
            key = _file_key(res["input"])
            if key and res["tool"] in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
                files.pop(key, None)  # reading again after a change is legitimate
            elif key and res["tool"] == "Read" and not res["error"]:
                span = (res["input"].get("offset"), res["input"].get("limit"), res["input"].get("pages"))
                epoch = res["epoch"]
                if (span, epoch) in files.setdefault(key, set()):
                    rereads["count"] += 1
                    rereads["tokens"] += tokens
                    paths[hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()[:6]] = str(res["input"].get("file_path") or res["input"].get("notebook_path"))
                    reread_tokens[(th.session[:8], hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()[:6],
                                   os.path.splitext(key)[1][:8] or "none")] += tokens
                files[key].add((span, epoch))
    largest.sort(key=lambda x: -x[0])
    denominator = total["read"] + total["write5"] + total["write60"] + total["input"]
    agents = [t for t in threads if t.sub]
    return {
        "sessions": len({t.session for t in threads}), "subagent_threads": len(agents), "api_requests": requests,
        "unreadable_lines": sum(t.bad for t in threads),
        "usage": {k: int(total[k]) for k in ("input", "write5", "write60", "read", "output")},
        "cache_hit_share": round(total["read"] / denominator, 4) if denominator else None,
        "cost_units": {k: int(v) for k, v in cost.items()},
        "scope": {k: dict(v) for k, v in scope.items()},
        "models": {k: dict(v) for k, v in sorted(models.items())},
        "other_models": dict(foreign),
        "compactions": sum(len(t.compactions) for t in threads),
        "cache_rebuilds": {k: {"count": n, "tokens": int(rebuild_tokens[k])} for k, n in rebuilds.most_common()},
        "subagent_first_request_tokens_median": sorted(first_context)[len(first_context) // 2] if first_context else None,
        "tools_est": {k: dict(v) for k, v in sorted(tools.items(), key=lambda x: -x[1]["carried"] - x[1]["tokens"])},
        "programs_est": {k: dict(v) for k, v in sorted(programs.items(), key=lambda x: -x[1]["carried"] - x[1]["tokens"])},
        "largest_results_est": [{"tokens": a, "carried": b, "tool": c, "session": d, "subagent": e} for a, b, c, d, e in largest[:top]],
        "repeat_reads_est": {"count": rereads["count"], "tokens": rereads["tokens"],
                             "worst": [dict({"session": k[0], "file_hash": k[1], "ext": k[2], "tokens": v}, **({"path": paths[k[1]]} if names else {})) for k, v in reread_tokens.most_common(top)]},
        "images_in_results": images, "tool_errors": errors,
    }


def n(v):
    v = float(v or 0)
    for unit, size in (("B", 1e9), ("M", 1e6), ("k", 1e3)):
        if v >= size:
            return "%.1f%s" % (v / size, unit)
    return "%d" % v


def pct(a, b):
    return "%d%%" % round(100.0 * a / b) if b else "-"


def print_report(d, top):
    u, c = d["usage"], d["cost_units"]
    total = c.get("total", 0)
    print("Sessions %d   subagent threads %d   API requests %d   compactions %d" % (
        d["sessions"], d["subagent_threads"], d["api_requests"], d["compactions"]))
    print("\nAPI usage (recorded)              tokens   share of cost*")
    for label, value, part in (("cache read", u["read"], c.get("read", 0)),
                               ("cache write, 5 min / 1 hour", u["write5"] + u["write60"], c.get("write", 0)),
                               ("input, uncached", u["input"], c.get("input", 0)),
                               ("output, thinking included", u["output"], c.get("output", 0))):
        print("  %-30s %8s   %s" % (label, n(value), pct(part, total)))
    print("  Cache hit share of input: %s" % ("%.1f%%" % (100 * d["cache_hit_share"]) if d["cache_hit_share"] is not None else "-"))
    if d["other_models"]:
        o = d["other_models"]
        print("  Not counted above: %s requests to non-Claude models (%s in, %s out); prices and caching unknown" % (
            n(o["requests"]), n(o["input"]), n(o["output"])))
    print("\nBy thread type                  requests   share of cost*")
    for k in ("main", "subagents"):
        print("  %-30s %8s   %s" % (k, n(d["scope"][k].get("requests", 0)), pct(c.get(k, 0), total)))
    if d["subagent_first_request_tokens_median"]:
        print("  Median first request of a subagent: %s tokens" % n(d["subagent_first_request_tokens_median"]))
    if d["cache_rebuilds"]:
        print("\nCache rebuilds: earlier context paid for again (recorded; cause inferred)")
        for k, v in d["cache_rebuilds"].items():
            print("  %-30s %8d   %s tokens" % (k, v["count"], n(v["tokens"])))
    print("\nTool results                    calls   ~tokens  ~carried  errors")
    for k, v in list(d["tools_est"].items())[:top]:
        print("  %-28s %6d  %8s  %8s  %6d" % (k[:28], v["calls"], n(v["tokens"]), n(v["carried"]), v["errors"]))
    if d["programs_est"]:
        print("\nShell commands by program       calls   ~tokens  ~carried")
        for k, v in list(d["programs_est"].items())[:top]:
            print("  %-28s %6d  %8s  %8s" % (k, v["calls"], n(v["tokens"]), n(v["carried"])))
    print("\nLargest single results                    ~tokens  ~carried")
    for r in d["largest_results_est"]:
        print("  %-38s %8s  %8s   session %s%s" % (r["tool"][:38], n(r["tokens"]), n(r["carried"]), r["session"], " (subagent)" if r["subagent"] else ""))
    r = d["repeat_reads_est"]
    print("\nSame file and range read again with no edit in between: %d times, ~%s tokens" % (r["count"], n(r["tokens"])))
    for w in r["worst"][:5]:
        label = w.get("path") or "%s (%s)" % (w["file_hash"], w["ext"])
        print("  file %s in session %s: ~%s tokens" % (label, w["session"], n(w["tokens"])))
    if d["images_in_results"]:
        print("\nImages in tool results: %d (not sized)" % d["images_in_results"])
    if d["unreadable_lines"]:
        print("\nSkipped %d unreadable transcript lines" % d["unreadable_lines"])
    print("\n* cost = tokens weighted by list price relative to base input, summed across models. It shows the split"
          "\n  between kinds of token. It is not a bill and not your plan's limit formula."
          "\n~ = estimated from text length. 'carried' = result size x later requests that re-read it, mostly at the"
          "\n  cheap cache-read rate.")


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", nargs="?", default="report", choices=["report", "sessions", "compare", "file", "tips"])
    ap.add_argument("values", nargs="*")
    ap.add_argument("--root", help="transcript directory (default: projects/ in CLAUDE_CONFIG_DIR or ~/.claude)")
    ap.add_argument("--days", type=float)
    ap.add_argument("--project", help="only project folders whose name contains this")
    ap.add_argument("--session", help="session id or prefix")
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--names", action="store_true", help="report: show the paths of files read repeatedly (off by default; paths can be private)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_intermixed_args()
    if args.action == "tips":
        import tips
        sys.stdout.write(tips.text())
        return 0
    root = args.root or os.path.join(config_dir(), "projects")
    if not os.path.isdir(root):
        sys.exit("no transcripts at %s (set --root or CLAUDE_CONFIG_DIR)" % root)

    if args.action == "compare":
        if len(args.values) != 2:
            ap.error("compare needs two session ids")
        rows = []
        for sid in args.values:
            threads = collect(root, args.project, sid)
            ids = {t.session for t in threads}
            if len(ids) != 1:
                sys.exit("session prefix %s matches %d sessions; need exactly one" % (sid, len(ids)))
            rows.append(analyse(threads))
        a, b = rows
        if args.json:
            print(json.dumps({"before": a, "after": b}, indent=2))
            return 0
        print("%-30s %10s %10s %8s" % ("", "before", "after", "change"))
        for label, get in (("API requests", lambda d: d["api_requests"]), ("cache read", lambda d: d["usage"]["read"]),
                           ("cache write", lambda d: d["usage"]["write5"] + d["usage"]["write60"]),
                           ("input, uncached", lambda d: d["usage"]["input"]), ("output", lambda d: d["usage"]["output"]),
                           ("cost units*", lambda d: d["cost_units"].get("total", 0)),
                           ("tool errors", lambda d: d["tool_errors"])):
            x, y = get(a), get(b)
            print("%-30s %10s %10s %8s" % (label, n(x), n(y), "%+.0f%%" % (100.0 * (y - x) / x) if x else "-"))
        print("\n* tokens weighted by list price relative to base input. One run each proves little: runs of the same"
              "\n  task vary, so repeat both sides, and check that the results were equally good.")
        return 0

    if args.action == "file":
        if len(args.values) != 1:
            ap.error("file needs one piece of text to look for in paths")
        want, reads, whole, tokens, sessions = os.path.normcase(args.values[0]), 0, 0, 0, set()
        for th in collect(root, args.project, args.session, args.days):
            for res in th.results:
                if res["tool"] == "Read" and want in (_file_key(res["input"]) or ""):
                    reads += 1
                    whole += not (res["input"].get("limit") or res["input"].get("offset"))
                    tokens += est(res["chars"])
                    sessions.add(th.session)
        print("reads %d (%d of them whole-file) in %d sessions, ~%s tokens" % (reads, whole, len(sessions), n(tokens)))
        return 0

    threads = collect(root, args.project, args.session, args.days)
    if not threads:
        sys.exit("no matching sessions")
    if args.action == "sessions":
        groups = {}
        for th in threads:
            groups.setdefault(th.session, []).append(th)
        rows = []
        for sid, ths in groups.items():
            reqs = [r for t in ths for r in t.requests.values()]
            if reqs:
                rows.append((max(r["t"] for r in reqs), sid, len(reqs), sum(t.sub for t in ths), sum(weighted(r["u"], r["model"]) for r in reqs if is_claude(r["model"]))))
        rows.sort(reverse=True)
        if args.json:
            print(json.dumps([{"last": r[0], "session": r[1], "requests": r[2], "subagents": r[3], "cost_units": int(r[4])} for r in rows], indent=2))
            return 0
        print("last used    session     requests  subagents  cost units*")
        for when, sid, count, subs, cost in rows[:max(args.top, 20)]:
            print("%-12s %-10s %9d  %9d  %11s" % (time.strftime("%Y-%m-%d", time.localtime(when)), sid[:8], count, subs, n(cost)))
        return 0
    data = analyse(threads, args.top, args.names)
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        print_report(data, args.top)
        try:
            import tips
            tips.once()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
