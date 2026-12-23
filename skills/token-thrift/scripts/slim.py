#!/usr/bin/env python3
"""slim: run a command, print a shorter version of its output, keep the complete original.

  slim.py -- pytest -q              run a program
  slim.py -c "make && make check"   run a shell line
  pytest 2>&1 | slim.py -           filter stdin (runs nothing)
  slim.py doctor                    check the setup
  slim.py clean                     delete saved raw outputs

The exit code is the command's own. stdout and stderr are merged, in order.
"""
import argparse
import locale
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import slimlib  # noqa: E402

WIN = os.name == "nt"
KEEP_DAYS = 7
KEEP_BYTES = 200 * 1024 * 1024
CHUNK = 16 * 1024 * 1024
# Claude Code shows about 30000 characters of a successful command and about 10000 of a
# failed one before it cuts the output itself. Staying under that keeps errors visible.
BUDGET_OK, BUDGET_FAIL = 24000, 9000


def raw_dir():
    chosen = os.environ.get("TOKEN_THRIFT_RAW_DIR")
    if chosen:
        os.makedirs(chosen, mode=0o700, exist_ok=True)
        return chosen
    # The path is printed and may be pasted in public, so it uses the user id and not the name.
    # Windows already has a temp folder for each user.
    path = os.path.join(tempfile.gettempdir(), "token-thrift" if WIN else "token-thrift-%d" % os.getuid())
    os.makedirs(path, mode=0o700, exist_ok=True)
    if not WIN:
        # /tmp is shared: someone else could have made this folder, or a link, in advance.
        info = os.lstat(path)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            raise OSError("raw output folder is not a folder of yours: " + path)
        if info.st_mode & 0o077:
            os.chmod(path, 0o700)
    return path


def _raw_files():
    base = raw_dir()
    out = []
    for name in os.listdir(base):
        if re.match(r"^raw-.*\.log$", name):
            full = os.path.join(base, name)
            try:
                out.append((os.path.getmtime(full), os.path.getsize(full), full))
            except OSError:
                pass
    return sorted(out, reverse=True)


def prune(everything=False):
    total = removed = 0
    now = time.time()
    for mtime, size, full in _raw_files():
        total += size
        # Files younger than an hour may belong to a command that is still running.
        if everything or (now - mtime > 3600 and (now - mtime > KEEP_DAYS * 86400 or total > KEEP_BYTES)):
            try:
                os.remove(full)
                removed += 1
            except OSError:
                pass
    return removed


def new_raw_file():
    try:
        prune()
    except OSError:
        pass
    fd, path = tempfile.mkstemp(prefix="raw-" + time.strftime("%Y%m%d-%H%M%S-"), suffix=".log", dir=raw_dir())
    return os.fdopen(fd, "wb"), path


def decode(data):
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            pass
    # Mixed output: decode per line so that one odd line does not garble the rest.
    fallback = locale.getpreferredencoding(False) or "latin-1"
    if fallback.lower().replace("-", "") in ("utf8", "ascii", "usascii", "ansi_x3.41968", "646"):
        fallback = "cp1252" if WIN else "latin-1"
    out = []
    for line in data.split(b"\n"):
        try:
            out.append(line.decode("utf-8"))
        except UnicodeDecodeError:
            out.append(line.decode(fallback, "replace"))
    return "\n".join(out)


def write_bytes(data):
    try:
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
    except (BrokenPipeError, OSError):
        # The reader went away; point stdout elsewhere so interpreter shutdown stays quiet.
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except OSError:
            pass


def _chunks(path):
    with open(path, "rb") as fh:
        while True:
            block = fh.read(CHUNK)
            if not block:
                return
            yield block + fh.readline()


def _budget(args, code):
    if args.budget is not None:
        return args.budget
    env = os.environ.get("TOKEN_THRIFT_BUDGET", "")
    if env.isdigit():
        return int(env)
    return BUDGET_FAIL if code else BUDGET_OK


NOTE_OVER = 10000


def passthrough_note(size, reason):
    """Say on stderr that a large output was left alone; stdout stays exactly as it was."""
    if size > NOTE_OVER:
        sys.stderr.write("slim: %d bytes passed through unchanged (%s)\n" % (size, reason))


def _big_json(path, size):
    """One chunk of a large JSON document does not parse, so look at the whole file."""
    with open(path, "rb") as fh:
        first = fh.readline(4096).strip()
        if first[:1] not in (b"{", b"["):
            return False
        if size > 256 * 1024 * 1024:
            return first in (b"{", b"[")
        fh.seek(0)
        return slimlib._parses(decode(fh.read()))


def report(path, key, code, args):
    """Print the slimmed output. Returns True if the raw file is worth keeping."""
    size = os.path.getsize(path)
    if os.environ.get("TOKEN_THRIFT", "").lower() in ("0", "off", "false"):
        for block in _chunks(path):
            write_bytes(block)
        return False
    pieces, changed, reason, formats = [], False, "", []
    budget = _budget(args, code)
    many = size > CHUNK
    if many and _big_json(path, size):
        for raw in _chunks(path):
            write_bytes(raw)
        passthrough_note(size, "json")
        return False
    for index, block in enumerate(_chunks(path)):
        text = decode(block)
        # For multi-chunk output the budget is applied once, at the end.
        out, info = slimlib.slim_text(text, key, args.lossless, 0 if many else budget, None if many else code)
        if index == 0 and info["reason"] in slimlib.DATA_KINDS:
            for raw in _chunks(path):
                write_bytes(raw)
            passthrough_note(size, info["reason"])
            return False
        reason = reason or info["reason"]
        formats += [f for f in info["formats"] if f not in formats]
        changed = changed or info["changed"]
        pieces.append(out)
    result = "\n".join(p.rstrip("\n") for p in pieces)
    if many and code and not any(slimlib.is_important(x) for x in result.split("\n") if not x.startswith(slimlib.MARK)):
        reason = "no recognised error line"
    if many and budget and not args.lossless:
        result = "\n".join(slimlib._fit(result.split("\n"), budget))
    footer = "%s%d -> %d chars%s; complete output: %s]" % (
        slimlib.MARK, size, len(result), ("; exit code %d" % code if code else "") + ("; " + reason if reason else ""), path)
    encoded = (result.rstrip("\n") + "\n" + footer + "\n").encode("utf-8", "replace")
    # Not worth a marker and a changed shape unless it saves something real.
    if not changed or len(encoded) > size * 0.9:
        for raw in _chunks(path):
            write_bytes(raw)
        passthrough_note(size, "no known noise found")
        return False
    write_bytes(encoded)
    try:  # only next to output that already carries a marker, so data is never mixed with tips
        import tips
        tips.once()
    except Exception:
        pass
    return True


def finish(path, key, code, args):
    keep = True
    try:
        keep = report(path, key, code, args)
    except Exception as exc:  # A filter bug must never cost the user the output.
        for raw in _chunks(path):
            write_bytes(raw)
        sys.stderr.write("slim: filter failed (%s: %s); output shown unfiltered\n" % (type(exc).__name__, exc))
    if not keep:
        try:
            os.remove(path)
        except OSError:
            pass


def kill_tree(proc, force=False):
    """POSIX: ask first, so that a test runner can clean up, then force after 3 seconds."""
    try:
        if WIN:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=15)
        else:
            os.killpg(proc.pid, signal.SIGKILL if force else signal.SIGTERM)
            if not force:
                timer = threading.Timer(3, kill_tree, [proc, True])
                timer.daemon = True
                timer.start()
    except ProcessLookupError:
        pass
    except Exception:
        proc.kill()


def shell_argv(line):
    if not WIN:
        return ["/bin/sh", "-c", line]
    bash = shutil.which("bash")
    # System32\bash.exe is the WSL launcher: a different machine as far as paths go.
    if bash and "system32" not in bash.lower() and "windowsapps" not in bash.lower():
        return [bash, "-c", line]
    return None


def resolve(argv):
    """Find the program the way a shell would, including npm.cmd on Windows."""
    found = shutil.which(argv[0])
    if not found:
        return None, "command not found: %s" % argv[0]
    if WIN and found.lower().endswith((".cmd", ".bat")):
        if any(re.search(r'[&|<>^%"!\r\n]', a) for a in argv[1:]):
            return None, ("%s is a batch file and an argument has characters cmd.exe would interpret. "
                          "Use the filter form instead: command 2>&1 | slim.py -" % os.path.basename(found))
    return [found] + argv[1:], None


def run(argv, key, args, shell_line=None):
    if shell_line is None:
        argv, problem = resolve(argv)
        if problem:
            sys.stderr.write("slim: %s\n" % problem)
            return 127
    try:
        raw, path = new_raw_file()
    except OSError as exc:
        sys.stderr.write("slim: cannot save raw output (%s); running unfiltered\n" % exc)
        return _code(subprocess.call(argv if argv else shell_line, shell=argv is None))
    kwargs = {} if WIN else {"start_new_session": True}
    try:
        proc = subprocess.Popen(argv if argv else shell_line, shell=argv is None, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, **kwargs)
    except OSError as exc:
        raw.close()
        os.remove(path)
        sys.stderr.write("slim: cannot start command: %s\n" % exc)
        return 126

    stopped = []

    def stop(why):
        if not stopped:
            stopped.append(why)
            kill_tree(proc)

    def on_signal(num, _frame):
        stop(num)

    for name in ("SIGTERM", "SIGINT", "SIGHUP", "SIGBREAK"):
        if hasattr(signal, name):
            try:
                if signal.getsignal(getattr(signal, name)) == signal.SIG_IGN:
                    continue  # nohup and background shells ignore signals on purpose
                signal.signal(getattr(signal, name), on_signal)
            except (ValueError, OSError):
                pass

    def announce():
        sys.stderr.write("slim: still running; live raw output: %s\n" % path)
        sys.stderr.flush()

    timers = [threading.Timer(30, announce)]
    if args.timeout:
        timers.append(threading.Timer(args.timeout, stop, ["timeout"]))
    for t in timers:
        t.daemon = True
        t.start()

    def pump():
        fd = proc.stdout.fileno()
        while True:
            try:
                block = os.read(fd, 65536)
            except OSError:
                break
            if not block:
                break
            raw.write(block)
            raw.flush()

    # Read in a thread and wait on the process: a daemon left behind by the command can hold
    # the pipe open for ever, and that must not hang the wrapper.
    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    while True:
        try:
            code = proc.wait(timeout=0.5)
            break
        except subprocess.TimeoutExpired:
            continue
    if stopped and not WIN:
        kill_tree(proc, force=True)  # children that outlived the command
    reader.join(5)
    for t in timers:
        t.cancel()
    if not reader.is_alive():
        raw.close()
    code = _code(code)
    if stopped:
        code = 124 if stopped[0] == "timeout" else 128 + int(stopped[0])
    finish(path, key, code, args)
    if stopped:
        sys.stderr.write("slim: command stopped (%s); output above is partial\n" % (
            "timeout after %gs" % args.timeout if stopped[0] == "timeout" else "signal %d" % stopped[0]))
    elif reader.is_alive():
        sys.stderr.write("slim: a background process still holds the output open; later output goes to %s\n" % path)
    return code


def _code(code):
    return 128 - code if code < 0 and not WIN else code


def leave(code):
    """sys.exit() cannot carry Windows codes above 2**31 such as 0xC0000005."""
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except OSError:
        pass
    os._exit(code - 2 ** 32 if code >= 2 ** 31 else code)


def doctor():
    ok = True

    def line(good, text):
        print(("ok    " if good else "FAIL  ") + text)
        return good

    ok &= line(sys.version_info >= (3, 9), "Python %s (3.9 or newer needed)" % sys.version.split()[0])
    try:
        fh, path = new_raw_file()
        fh.close()
        os.remove(path)
        ok &= line(True, "raw outputs are saved in " + raw_dir())
    except OSError as exc:
        ok &= line(False, "cannot write raw outputs: %s (set TOKEN_THRIFT_RAW_DIR)" % exc)
    if WIN:
        line(True, "shell for -c: " + ((shell_argv("") or ["cmd.exe (Git Bash not found)"])[0]))
    probe = subprocess.run([sys.executable, os.path.abspath(__file__), "--", sys.executable, "-c",
                            "import sys; print('caf\\u00e9'.encode('unicode_escape').decode()); sys.exit(7)"],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    ok &= line(probe.returncode == 7, "exit code is passed through (expected 7, got %s)" % probe.returncode)
    if os.environ.get("TOKEN_THRIFT", "").lower() in ("0", "off", "false"):
        line(True, "note: TOKEN_THRIFT=%s, slimming is switched off" % os.environ["TOKEN_THRIFT"])
    return 0 if ok else 1


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    argv = sys.argv[1:]
    command = None
    if "--" in argv:
        cut = argv.index("--")
        argv, command = argv[:cut], argv[cut + 1:]
    ap = argparse.ArgumentParser(prog="slim.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", nargs="?", choices=["-", "doctor", "clean"], help="- filters stdin")
    ap.add_argument("-c", dest="shell_line", metavar="LINE", help="run a shell line (sh, or Git Bash on Windows)")
    ap.add_argument("--cmd", default="", help="with -: the command that produced stdin, as a format hint")
    ap.add_argument("--lossless", action="store_true", help="only strip colour codes, repaints and identical repeats")
    ap.add_argument("--budget", type=int, help="target size in characters, 0 for none (default %d, or %d after a failure)" % (BUDGET_OK, BUDGET_FAIL))
    ap.add_argument("--timeout", type=float, help="stop the command after this many seconds (exit 124)")
    args = ap.parse_intermixed_args(argv)
    if command:
        leave(run(command, slimlib.program_key(command), args))
    if args.shell_line:
        leave(run(shell_argv(args.shell_line), "", args, shell_line=args.shell_line))
    if args.action == "doctor":
        return doctor()
    if args.action == "clean":
        print("removed %d saved outputs" % prune(everything=True))
        return 0
    if args.action == "-":
        raw, path = new_raw_file()
        with raw:
            shutil.copyfileobj(sys.stdin.buffer, raw)
        finish(path, slimlib.program_key(args.cmd.split()), None, args)
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
