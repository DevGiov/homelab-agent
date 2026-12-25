"""A stand-in for the workspace wrappers (claude-delegate, agy-call, grok-delegate). Never calls a real CLI.

It logs every start and end to the JSONL file in FAKE_LOG (SIGINT ends it with 130, logged as "sigint") and follows
directives found in the prompt, one per line:

    EDIT:<path>=<content>   write a file inside --dir
    SLEEP:<seconds>         sleep
    IGNORE_SIGINT           ignore SIGINT from now on (SIGTERM is logged as "sigterm" and ends with 143)
    SPAWN_CHILD             start `sleep 60` in the same process group, log its pid
    STDERR:<text>           print a line on stderr
    ANSWER:<text>           print this on stdout in place of the usual answer
    FAIL                    exit 3 without an answer

With --json (claude) it prints a JSON result with a session id: the --resume one, or "sess-1".
"""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

NOTE_PREFIX = "Nota dell'utente arrivata durante il lavoro: "
BRIEF_MARK = "Il compito originale, già in corso in questa cartella:"


def opt(argv, name):
    return argv[argv.index(name) + 1] if name in argv else None


def log(entry):
    with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")


def on_sigterm(name):
    def handler(signum, frame):
        log({"event": "sigterm", "cli": name, "pid": os.getpid()})
        os._exit(143)
    return handler


def main():
    name = Path(sys.argv[0]).name
    signal.signal(signal.SIGTERM, on_sigterm(name))
    signal.signal(signal.SIGINT, signal.default_int_handler)  # a suite started with `&` in a shell inherits it ignored
    try:
        return run(name, sys.argv[1:])
    except KeyboardInterrupt:  # also right after "start", before the sleep: a test sends it as soon as it reads the log
        log({"event": "sigint", "cli": name, "pid": os.getpid()})
        return 130


def run(name, argv):
    prompt = sys.stdin.read() if argv[-1:] == ["-"] else ""
    workdir = Path(opt(argv, "--dir"))
    log({"event": "start", "cli": name, "argv": argv, "prompt": prompt, "cwd": os.getcwd(),
         "pid": os.getpid(), "pgid": os.getpgid(0), "sid": os.getsid(0)})
    answer = None
    for raw in prompt.splitlines():
        if raw.startswith(BRIEF_MARK):
            break
        line = raw.removeprefix(NOTE_PREFIX).removeprefix("Nota dell'utente: ")
        if line.startswith("EDIT:"):
            path, _, content = line[5:].partition("=")
            target = workdir / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content + "\n", encoding="utf-8")
        elif line.startswith("SLEEP:"):
            time.sleep(float(line[6:]))
        elif line == "IGNORE_SIGINT":
            signal.signal(signal.SIGINT, signal.SIG_IGN)
        elif line == "SPAWN_CHILD":
            child = subprocess.Popen(["sleep", "60"])
            log({"event": "child", "cli": name, "pid": child.pid})
        elif line.startswith("ANSWER:"):
            answer = line[7:]
        elif line.startswith("STDERR:"):
            print(line[7:], file=sys.stderr, flush=True)
        elif line == "FAIL":
            log({"event": "end", "cli": name, "code": 3})
            return 3
    if answer is not None:
        print(answer)
    elif "--json" in argv:
        print(json.dumps({"session_id": opt(argv, "--resume") or opt(argv, "--session-id") or "sess-1", "result": f"report of {name}",
                          "usage": {"output_tokens": 7}, "total_cost_usd": 0}))
    else:
        print(f"report of {name}")
    log({"event": "end", "cli": name, "code": 0})
    return 0


if __name__ == "__main__":
    sys.exit(main())
