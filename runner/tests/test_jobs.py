"""Job execution: worktree, branch, diff, AGENTS.md refusal, tests, notes, cancel, caps, stream, restart."""
from __future__ import annotations

import json
import sys
import time

from conftest import fake_log, git, process_gone, starts, submit, wait_status, wait_until


def test_worktree_branch_and_diff(client, workspace, tmp_path):
    repo = workspace / "proj"
    head = git("rev-parse", "HEAD", cwd=repo)
    job_id = submit(client, "STDERR:working on it\nEDIT:new.txt=hello\nEDIT:README.md=changed")
    job = wait_status(client, job_id, "completed")

    start = starts(tmp_path, "claude")[0]
    worktree = tmp_path / "data" / "runs" / job_id
    assert start["cwd"] == str(worktree)
    argv = start["argv"]
    assert argv[argv.index("--dir") + 1] == str(worktree)
    assert argv[argv.index("--timeout") + 1] == "45m"
    assert "--json" in argv and "--resume" not in argv and argv[-1] == "-"
    assert start["prompt"] == "STDERR:working on it\nEDIT:new.txt=hello\nEDIT:README.md=changed"
    assert start["pgid"] == start["pid"]  # its own process group

    result = job["result"]
    assert result["report"] == "report of claude-delegate"
    assert job["session_id"] == argv[argv.index("--session-id") + 1]  # scelto dal runner prima della prima esecuzione
    assert "new.txt" in result["diff_stat"] and "README.md" in result["diff_stat"]
    assert result["diff_stat"].startswith(" "), "the first stat line keeps its indentation"
    assert "+hello" in result["patch"] and "-hello" in result["patch"] and "+changed" in result["patch"]
    assert sorted(result["changed_paths"]) == ["README.md", "new.txt"]
    assert result["tests"] is None
    assert any(e["kind"] == "output" and e["data"]["line"] == "working on it" for e in job["events"])

    # the worktree is gone, the branch stays with the changes, committed by the runner
    assert not worktree.exists()
    assert str(worktree) not in git("worktree", "list", cwd=repo)
    branch = f"agent/{job_id}"
    assert job["branch"] == branch and job["base_sha"] == head
    assert git("rev-parse", f"{branch}~1", cwd=repo) == head
    assert git("log", "-1", "--format=%an <%ae>", branch, cwd=repo) == "agent-runner <agent-runner@localhost>"
    assert git("show", f"{branch}:new.txt", cwd=repo) == "hello"
    assert result["commit"] == git("rev-parse", branch, cwd=repo)
    # the checkout the user works in is untouched
    assert git("rev-parse", "HEAD", cwd=repo) == head
    assert git("status", "--porcelain", cwd=repo) == ""
    assert (repo / "README.md").read_text() == "hello\n"


def test_base_ref(client, workspace):
    repo = workspace / "proj"
    first = git("rev-parse", "HEAD", cwd=repo)
    (repo / "later.txt").write_text("later\n")
    git("add", "-A", cwd=repo)
    git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "later", cwd=repo)
    job = wait_status(client, submit(client, "EDIT:b.txt=1", cli="agy", base_ref=first[:10]), "completed")
    assert job["base_sha"] == first
    assert job["result"]["changed_paths"] == ["b.txt"]  # diff against the base, not HEAD


def test_agents_md_refused(make_app, workspace, tmp_path):
    repo = workspace / "proj"
    head = git("rev-parse", "HEAD", cwd=repo)
    tests = {"proj": [[sys.executable, "check.py"]]}
    with make_app(test_commands=tests) as client:
        for path in ("AGENTS.md", "docs/agents.md"):
            job_id = submit(client, f"EDIT:ok.txt=1\nEDIT:{path}=new rules", test_command=[sys.executable, "check.py"])
            job = wait_status(client, job_id, "failed")
            assert "AGENTS.md" in job["reason"] and path in job["reason"]
            assert path in job["result"]["changed_paths"] and "new rules" in job["result"]["patch"]
            assert job["result"]["tests"] is None
            assert job["result"]["commit"] is None
            assert git("rev-parse", f"agent/{job_id}", cwd=repo) == head  # nothing lands on the branch
    assert not (tmp_path / "check-argv.json").exists()


def test_tests_run_as_argv_without_shell(make_app, tmp_path):
    marker = tmp_path / "pwned"
    command = [sys.executable, "check.py", "a b", f"$(touch {marker})", ";", "touch", str(marker)]
    with make_app(test_commands={"proj": [command]}) as client:
        job = wait_status(client, submit(client, "EDIT:a.txt=1", cli="agy", test_command=command), "completed")
    tests = job["result"]["tests"]
    assert tests["command"] == command
    assert tests["exit_code"] == 5 and tests["timed_out"] is False
    assert tests["output_tail"].rstrip().endswith("line 2999")
    assert len(tests["output_tail"].encode()) <= 8 * 1024
    assert json.loads((tmp_path / "check-argv.json").read_text()) == command[2:]
    assert not marker.exists()


def test_test_timeout(make_app, workspace, tmp_path):
    command = [sys.executable, "-c", "import time; print('start', flush=True); time.sleep(30)"]
    with make_app(test_commands={"proj": [command]}, limits={"test_timeout_seconds": 1}) as client:
        began = time.monotonic()
        job = wait_status(client, submit(client, "EDIT:a.txt=1", cli="agy", test_command=command), "completed")
    assert time.monotonic() - began < 10
    assert job["result"]["tests"]["timed_out"] is True
    assert "start" in job["result"]["tests"]["output_tail"]


def test_wrapper_failure_is_failed_with_diff(client):
    job = wait_status(client, submit(client, "EDIT:half.txt=1\nFAIL", cli="grok"), "failed")
    assert job["reason"] == "il wrapper grok è uscito con codice 3"
    assert job["result"]["changed_paths"] == ["half.txt"]


def test_a_failure_says_what_the_cli_complained_about(client):
    prompt = ("STDERR:Error: Not signed in at https://me:secret@example.org/x\nSTDERR:  grok login --device-code\n"
              "STDERR:0 errors in the last run\nFAIL")
    job = wait_status(client, submit(client, prompt, cli="grok"), "failed")
    assert job["reason"] == "il wrapper grok è uscito con codice 3: Error: Not signed in at https://example.org/x"


def test_note_for_claude_resumes_the_session(client, tmp_path):
    job_id = submit(client, "SLEEP:30")
    wait_until(lambda: starts(tmp_path, "claude"), what="first invocation")
    # the runner chooses the session id before the first run: a note interrupts it at once
    began = time.monotonic()
    first = client.post(f"/jobs/{job_id}/notes", json={"text": "SLEEP:30\nEDIT:n1.txt=1"})
    assert first.status_code == 202 and first.json()["mode"] == "interrupt"
    wait_until(lambda: len(starts(tmp_path, "claude")) == 2, what="resume with the first note")
    second = client.post(f"/jobs/{job_id}/notes", json={"text": "EDIT:n2.txt=2"})
    assert second.json()["mode"] == "interrupt"
    job = wait_status(client, job_id, "completed")
    assert time.monotonic() - began < 20

    runs = starts(tmp_path, "claude")
    assert len(runs) == 3
    session = runs[0]["argv"][runs[0]["argv"].index("--session-id") + 1]
    assert "--resume" not in runs[0]["argv"] and len(session) == 36
    assert job["session_id"] == session
    for run, note in zip(runs[1:], ("SLEEP:30\nEDIT:n1.txt=1", "EDIT:n2.txt=2"), strict=True):
        assert run["argv"][run["argv"].index("--resume") + 1] == session
        assert "--session-id" not in run["argv"]
        assert run["prompt"] == note
        assert run["cwd"] == runs[0]["cwd"]  # same worktree
    sigints = [e for e in fake_log(tmp_path) if e["event"] == "sigint"]
    assert [e["pid"] for e in sigints] == [runs[0]["pid"], runs[1]["pid"]]
    assert job["result"]["changed_paths"] == ["n2.txt"]
    invocations = job["result"]["invocations"]
    assert [inv["interrupted_for_note"] for inv in invocations] == [True, True, False]
    assert [n["delivered_at"] is not None for n in job["notes"]] == [True, True]
    assert [e["data"]["mode"] for e in job["events"] if e["kind"] == "note"] == ["interrupt", "interrupt"]


def test_note_for_agy_is_a_second_invocation(client, tmp_path):
    job_id = submit(client, "SLEEP:1\nEDIT:a.txt=1", cli="agy")
    wait_until(lambda: starts(tmp_path, "agy"), what="first invocation")
    response = client.post(f"/jobs/{job_id}/notes", json={"text": "EDIT:n.txt=1"})
    assert response.json()["mode"] == "queued"
    job = wait_status(client, job_id, "completed")
    runs = starts(tmp_path, "agy")
    assert len(runs) == 2
    assert runs[1]["prompt"].startswith("Nota dell'utente arrivata durante il lavoro: EDIT:n.txt=1")
    assert "--resume" not in runs[1]["argv"]
    assert not [e for e in fake_log(tmp_path) if e["event"] == "sigint"]  # the first one was not stopped
    assert sorted(job["result"]["changed_paths"]) == ["a.txt", "n.txt"]
    assert client.post(f"/jobs/{job_id}/notes", json={"text": "late"}).status_code == 409


def test_cancel_stops_the_process_group(client, tmp_path):
    job_id = submit(client, "EDIT:partial.txt=x\nSPAWN_CHILD\nIGNORE_SIGINT\nSLEEP:60", cli="grok")
    child = wait_until(lambda: [e for e in fake_log(tmp_path) if e["event"] == "child"], what="child")[0]["pid"]
    wrapper = starts(tmp_path, "grok")[0]["pid"]
    began = time.monotonic()
    response = client.post(f"/jobs/{job_id}/cancel")
    assert response.status_code == 202
    job = wait_status(client, job_id, "canceled")
    elapsed = time.monotonic() - began
    assert 0.8 < elapsed < 8  # SIGINT ignored, SIGTERM after the grace period
    assert [e["pid"] for e in fake_log(tmp_path) if e["event"] == "sigterm"] == [wrapper]
    assert job["result"]["changed_paths"] == ["partial.txt"]  # the partial diff is reported
    assert wait_until(lambda: process_gone(child), 5, "child gone")
    assert process_gone(wrapper)
    assert not [e for e in fake_log(tmp_path) if e["event"] == "end"]
    assert client.post(f"/jobs/{job_id}/cancel").json()["detail"]["code"] == "job_finished"
    assert client.post(f"/jobs/{job_id}/notes", json={"text": "x"}).status_code == 409


def test_cancel_submitted_job_never_runs(make_app, tmp_path):
    with make_app(limits={"max_parallel_total": 1}) as client:
        first = submit(client, "SLEEP:30", cli="agy")
        queued = submit(client, "EDIT:a.txt=1", cli="grok")
        assert client.get(f"/jobs/{queued}").json()["status"] == "submitted"
        assert client.post(f"/jobs/{queued}/cancel").json()["status"] == "canceled"
        client.post(f"/jobs/{first}/cancel")
        wait_status(client, first, "canceled")
    assert not starts(tmp_path, "grok")


def test_parallel_caps_and_fifo(make_app, tmp_path):
    with make_app() as client:  # 2 in total, 1 per CLI
        c1 = submit(client, "SLEEP:30", cli="claude")
        c2 = submit(client, "EDIT:c2.txt=1", cli="claude")
        a1 = submit(client, "SLEEP:30", cli="agy")
        g1 = submit(client, "EDIT:g1.txt=1", cli="grok")
        status = {j: client.get(f"/jobs/{j}").json()["status"] for j in (c1, c2, a1, g1)}
        assert status == {c1: "working", c2: "submitted", a1: "working", g1: "submitted"}
        wait_until(lambda: len(starts(tmp_path)) == 2, what="both wrappers running")
        client.post(f"/jobs/{c1}/cancel")
        wait_status(client, c2, "completed")  # the oldest queued job takes the free slot
        assert client.get(f"/jobs/{g1}").json()["status"] in ("submitted", "working")
        client.post(f"/jobs/{a1}/cancel")
        wait_status(client, g1, "completed")
    order = [e["cli"] for e in fake_log(tmp_path) if e["event"] == "start"]
    assert sorted(order[:2]) == ["agy-call", "claude-delegate"] and order[2:] == ["claude-delegate", "grok-delegate"]


def test_stream(client):
    job_id = submit(client, "STDERR:one\nSLEEP:0.5\nSTDERR:two", cli="agy")
    with client.stream("GET", f"/jobs/{job_id}/stream") as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        body = response.read().decode()
    kinds = [line[len("event: "):] for line in body.splitlines() if line.startswith("event: ")]
    assert kinds[0] == "status" and kinds[-1] == "job"
    assert kinds.count("job") == 1
    assert "output" in kinds and "invocation" in kinds
    last = json.loads(body.strip().splitlines()[-1][len("data: "):])
    assert last["status"] == "completed" and last["job_id"] == job_id
    assert body.index('"one"') < body.index('"two"')

    with client.stream("GET", f"/jobs/{job_id}/stream") as response:
        finished = response.read().decode()
    assert [line for line in finished.splitlines() if line.startswith("event: ")] == ["event: job"]
    assert client.get("/jobs/nope/stream").status_code == 404


def test_restart_recovery(make_app, workspace, tmp_path):
    with make_app(limits={"max_parallel_total": 1}) as client:
        running = submit(client, "SLEEP:60", cli="claude")
        queued = submit(client, "EDIT:q.txt=1", cli="agy")
        wait_until(lambda: starts(tmp_path, "claude"), what="first job running")
        assert client.get(f"/jobs/{queued}").json()["status"] == "submitted"
        pid = starts(tmp_path, "claude")[0]["pid"]
    assert wait_until(lambda: process_gone(pid), 5, "process stopped at shutdown")

    with make_app(limits={"max_parallel_total": 1}) as client:
        job = client.get(f"/jobs/{running}").json()
        assert job["status"] == "failed" and job["reason"] == "interrotto dal riavvio"
        assert not (tmp_path / "data" / "runs" / running).exists()
        wait_status(client, queued, "completed")
    assert len(starts(tmp_path, "claude")) == 1


def test_delete_branch(client, workspace, tmp_path):
    repo = workspace / "proj"
    job_id = submit(client, "SLEEP:30", cli="agy")
    wait_until(lambda: starts(tmp_path, "agy"), what="running")
    response = client.delete(f"/jobs/{job_id}/branch")
    assert response.status_code == 409 and response.json()["detail"]["code"] == "job_running"
    client.post(f"/jobs/{job_id}/cancel")
    wait_status(client, job_id, "canceled")
    assert git("branch", "--list", f"agent/{job_id}", cwd=repo)
    response = client.delete(f"/jobs/{job_id}/branch")
    assert response.status_code == 200 and response.json()["deleted"] is True
    assert git("branch", "--list", f"agent/{job_id}", cwd=repo) == ""
    assert client.get(f"/jobs/{job_id}").json()["branch_deleted"] is True
    assert client.delete(f"/jobs/{job_id}/branch").status_code == 404
    assert git("rev-parse", "--abbrev-ref", "HEAD", cwd=repo) == "main"
