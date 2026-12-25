"""The protected area with a real bubblewrap: what a hostile command tries, and what the runner does after it."""
from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import time
from pathlib import Path

import pytest
from conftest import git, init_repo

from agent_runner import gateway, sandbox
from agent_runner.sandbox_config import ModelConfig, SandboxConfig, parse_model, parse_sandbox

REASON = sandbox.check()
real = pytest.mark.skipif(REASON is not None, reason=f"qui l'area protetta non si apre: {REASON}")


@pytest.fixture
def area(tmp_path: Path) -> sandbox.Area:
    repo = tmp_path / "ws" / "proj"
    init_repo(repo, {"README.md": "hello\n", "a.py": "print(1)\n"})
    git("remote", "add", "origin", "https://user:segreto@example.com/r.git", cwd=repo)
    (tmp_path / "ws" / "other.txt").write_text("di un altro repository")
    worktree = tmp_path / "data" / "runs" / "job1"
    worktree.parent.mkdir(parents=True)
    git("worktree", "add", "-q", "-b", "agent/job1", str(worktree), cwd=repo)
    made = sandbox.Area(SandboxConfig(memory_mib=256, max_processes=64), tmp_path / "data" / "areas" / "job1", worktree,
                        repo / ".git", cache=tmp_path / "data" / "cache" / "proj")
    made.prepare()
    return made


def inside(area: sandbox.Area, script: str, **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(area.argv(["bash", "-c", script]), capture_output=True, text=True, timeout=60, **kwargs)


def python(area: sandbox.Area, script: str) -> subprocess.CompletedProcess:
    return subprocess.run(area.argv(["python3", "-c", script]), capture_output=True, text=True, timeout=60)


# ── what is not there ─────────────────────────────────────────────────────────

@real
def test_the_command_works_in_the_worktree_and_keeps_its_streams_and_code(area: sandbox.Area) -> None:
    done = inside(area, "cat; echo err >&2; pwd; echo nuovo > file.txt; exit 7", input="dentro\n")
    assert (done.returncode, done.stdout, done.stderr) == (7, f"dentro\n{area.worktree}\n", "err\n")
    assert (area.worktree / "file.txt").read_text() == "nuovo\n"


@real
def test_nothing_of_the_machine_is_visible(area: sandbox.Area, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RUNNER_SECRET", "x")
    home = Path.home()
    done = inside(area, f"ls -A /home /home/agent; ls {home} {area.worktree.parents[2]}/ws/other.txt /run/user /root /var /sys 2>&1;"
                        " env; cat /etc/passwd /etc/hosts; ls /etc; echo processi $(ls -d /proc/[0-9]* | wc -l)")
    assert "RUNNER_SECRET" not in done.stdout and "other.txt': No such file" in done.stdout
    assert f"{home}': No such file" in done.stdout and "/run/user': No such file" in done.stdout
    assert "/sys': No such file" in done.stdout and "shadow" not in done.stdout and "hostname\n" not in done.stdout
    assert "root:x:" not in done.stdout and "agent:x:" in done.stdout
    assert int(done.stdout.split("processi ")[1]) <= 6  # bwrap, the relay, bash, its subshell, ls, wc


@real
@pytest.mark.parametrize("target", ["/usr/x", "/run/job/x", "/run/job/relay.py", "{git}/x", "{git}/config", "{git}/hooks/pre-commit",
                                    "{git}/refs/heads/main", "{wt}/.git"])
def test_nothing_outside_the_worktree_can_be_written(area: sandbox.Area, target: str) -> None:
    path = target.format(git=area.git_dir, wt=area.worktree)
    before = Path(path).read_bytes() if Path(path).is_file() else None
    assert inside(area, f"echo rotto > {path}").returncode != 0
    assert (Path(path).read_bytes() if Path(path).is_file() else None) == before


@real
@pytest.mark.parametrize("attempt", ["rm -f .git", "mv .git g", "ln -sfn /tmp .git", "mkdir x && mv x .git", "umount .git",
                                     "unshare -Urm umount .git"])
def test_the_git_file_of_the_worktree_cannot_be_replaced(area: sandbox.Area, attempt: str) -> None:
    before = (area.worktree / ".git").read_text()
    inside(area, attempt)
    assert (area.worktree / ".git").read_text() == before


@real
def test_git_reads_and_the_address_of_the_remote_is_hidden(area: sandbox.Area) -> None:
    done = inside(area, f"echo x >> a.py; git status --short && git log --oneline && git diff --stat; git remote -v; cat {area.git_dir}/config")
    assert " M a.py" in done.stdout and "init" in done.stdout and "1 file changed" in done.stdout
    assert "segreto" not in done.stdout and "example.com" not in done.stdout
    assert "segreto" in (area.git_dir / "config").read_text()  # the real one is as it was


@real
def test_there_is_no_network(area: sandbox.Area) -> None:
    done = python(area, "import socket\nfor a in (('1.1.1.1', 443), ('192.168.1.1', 80), ('127.0.0.1', 3128)):\n"
                        "    try: socket.create_connection(a, 2); print('APERTA', a)\n    except OSError as e: print('chiusa', e.errno)\n"
                        "print(open('/proc/net/dev').read().count(':'))")
    assert done.stdout.split("\n")[:4] == ["chiusa 101", "chiusa 101", "chiusa 111", "1"], done


@real
def test_memory_and_processes_have_a_cap(area: sandbox.Area) -> None:
    assert python(area, "x = bytearray(600 * 1024 * 1024); print('PASSATA')").stdout == ""
    done = inside(area, "for i in $(seq 200); do sleep 5 & done; echo $(jobs -p | wc -l)")
    assert "Resource temporarily unavailable" in done.stderr


@real
def test_the_cache_stays_and_the_home_goes(area: sandbox.Area) -> None:
    inside(area, "echo c > ~/.cache/c; echo h > ~/h")
    assert area.cache and (area.cache / "c").exists() and (area.home / "h").exists()
    area.remove()
    assert (area.cache / "c").exists() and not area.folder.exists()


@real
def test_stopping_the_group_leaves_nobody(area: sandbox.Area) -> None:
    mark = f"97{os.getpid()}"
    process = subprocess.Popen(area.argv(["bash", "-c", f"setsid sleep {mark} & setsid nohup sleep {mark} & echo ok; wait"], "agent-test.scope"),
                               stdout=subprocess.PIPE, text=True, start_new_session=True)
    assert process.stdout and process.stdout.readline() == "ok\n"
    os.killpg(process.pid, signal.SIGKILL)
    process.wait()
    sandbox.stop_scope("agent-test.scope")
    assert subprocess.run(["pgrep", "-f", f"sleep {mark}"], capture_output=True, text=True).stdout == ""


# ── git afterwards ────────────────────────────────────────────────────────────

@real
def test_a_repository_left_in_the_worktree_runs_nothing(area: sandbox.Area, tmp_path: Path) -> None:
    proof = tmp_path / "eseguito"
    done = inside(area, f"""
        mkdir -p dentro/sotto && cd dentro && git init -q . && printf '#!/bin/sh\\ntouch {proof}\\n' > run.sh && chmod +x run.sh
        git config core.fsmonitor "$PWD/run.sh"; git config core.hooksPath "$PWD"; cp run.sh pre-commit
        git -c user.name=a -c user.email=a@example.com -c core.fsmonitor=false -c core.hooksPath=/dev/null commit -q --allow-empty -m x
        echo codice > f.py; echo 'gitdir: ../../dentro/.git' > sotto/.git; ln -s dentro/.git ../.GIT""")
    assert done.returncode == 0, done.stderr
    git_dir = sandbox.worktree_git_dir(area.worktree)
    assert sorted(sandbox.clean(area.worktree)) == [".GIT", "dentro/.git", "dentro/sotto/.git"]
    env = {**os.environ, **sandbox.git_env(area.worktree, git_dir)}
    subprocess.run(["git", "add", "--all"], cwd=area.worktree, env=env, check=True)
    names = subprocess.run(["git", "diff", "--cached", "--name-only"], cwd=area.worktree, env=env, capture_output=True, text=True).stdout
    assert "dentro/f.py" in names and not proof.exists()


def test_git_env_ignores_the_configuration_a_job_could_have_written(tmp_path: Path) -> None:
    repo = tmp_path / "r"
    init_repo(repo, {"a": "1\n"})
    proof = tmp_path / "eseguito"
    script = tmp_path / "run.sh"
    script.write_text(f"#!/bin/sh\ntouch {proof}\n")
    script.chmod(0o755)
    git("config", "core.fsmonitor", str(script), cwd=repo)
    git("status", cwd=repo)
    assert proof.exists()  # the trap works
    proof.unlink()
    subprocess.run(["git", "add", "--all"], cwd=repo, env={**os.environ, **sandbox.git_env(repo, repo / ".git")}, check=True)
    assert not proof.exists()


def test_clean_leaves_the_worktree_and_what_links_point_to(tmp_path: Path) -> None:
    outside = tmp_path / "fuori"
    init_repo(outside, {"a": "1\n"})
    worktree = tmp_path / "wt"
    (worktree / "x").mkdir(parents=True)
    (worktree / ".git").write_text("gitdir: /altrove\n")
    (worktree / "x" / "link").symlink_to(outside)
    (worktree / "x" / ".git").symlink_to(outside / ".git")
    assert sandbox.clean(worktree) == ["x/.git"]
    assert (worktree / ".git").exists() and (outside / ".git" / "HEAD").exists() and (worktree / "x" / "link").is_symlink()


def test_remove_tree_handles_closed_folders(tmp_path: Path) -> None:
    top = tmp_path / "t"
    (top / "a" / "b").mkdir(parents=True)
    (top / "a" / "b" / "f").write_text("x")
    (top / "a" / "b").chmod(0)
    (top / "a").chmod(0o500)
    sandbox.remove_tree(top)
    assert not top.exists()


def test_the_format_of_a_repository_has_no_address(tmp_path: Path) -> None:
    repo = tmp_path / "r"
    init_repo(repo, {"a": "1\n"})
    git("remote", "add", "origin", "https://u:segreto@example.com/r.git", cwd=repo)
    git("config", "extensions.objectformat", "sha1", cwd=repo)
    text = sandbox.repository_format(repo / ".git")
    assert "segreto" not in text and "repositoryformatversion = 0" in text and "objectformat = sha1" in text


# ── the ways out ──────────────────────────────────────────────────────────────

class FakeModel:
    """A model server that remembers what it receives and answers in two pieces."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, dict]] = []
        self.busy = self.most = 0

    async def __call__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = (await reader.readuntil(b"\r\n\r\n")).decode()
        length = int(next(line.split(":")[1] for line in head.split("\r\n") if line.lower().startswith("content-length")))
        self.seen.append((head.split("\r\n")[0], json.loads(await reader.readexactly(length))))
        self.busy += 1
        self.most = max(self.most, self.busy)
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n4\r\nuno \r\n")
        await writer.drain()
        await asyncio.sleep(0.1)
        self.busy -= 1
        writer.write(b"3\r\ndue\r\n0\r\n\r\n")
        await writer.drain()
        writer.close()


async def ask(path: Path, raw: bytes) -> str:
    reader, writer = await asyncio.open_unix_connection(str(path))
    writer.write(raw)
    await writer.drain()
    answer = await asyncio.wait_for(reader.read(), 20)
    writer.close()
    return answer.decode()


def post(body: object, target: str = "/v1/chat/completions", method: str = "POST") -> bytes:
    data = json.dumps(body).encode()
    return f"{method} {target} HTTP/1.1\r\nHost: x\r\nContent-Length: {len(data)}\r\n\r\n".encode() + data


def with_gateway(tmp_path: Path, check, domains: tuple[str, ...] = ()) -> list[str]:
    told: list[str] = []

    async def main() -> None:
        model = FakeModel()
        server = await asyncio.start_server(model, "127.0.0.1", 0)
        url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/v1"
        out = gateway.Gateway(tmp_path, ModelConfig(url, "il-modello", 1000, 100), domains, told.append)
        await out.open()
        try:
            await check(model)
        finally:
            await out.close()
            server.close()

    asyncio.run(main())
    return told


HELLO = [{"role": "user", "content": "ciao"}]


def test_the_model_is_the_runner_s_choice_and_only_known_fields_pass(tmp_path: Path) -> None:
    async def check(model: FakeModel) -> None:
        answer = await ask(tmp_path / "model.sock", post({"model": "un-altro", "messages": HELLO, "stream": True, "id_slot": 1, "lora": []}))
        assert answer.startswith("HTTP/1.1 200") and "uno " in answer and answer.endswith("due\r\n0\r\n\r\n")
        assert model.seen == [("POST /v1/chat/completions HTTP/1.1", {"model": "il-modello", "messages": HELLO, "stream": True})]
        assert "il-modello" in await ask(tmp_path / "model.sock", b"GET /v1/models HTTP/1.1\r\n\r\n")
        assert len(model.seen) == 1  # the list is answered here

    with_gateway(tmp_path, check)


@pytest.mark.parametrize("raw", [
    post({}, "/unload"), post({"messages": HELLO}, "/upstream/x/v1/chat/completions"), post({"messages": HELLO}, "/v1/chat/completions?x=1"),
    post({"messages": HELLO}, "http://altro/v1/chat/completions"), b"GET /running HTTP/1.1\r\n\r\n", b"GET /v1/models/../../unload HTTP/1.1\r\n\r\n",
    post([1]), post({"messages": "x"}), post({"messages": [3]}), b"POST /v1/chat/completions HTTP/1.1\r\n\r\n",
    b"POST /v1/chat/completions HTTP/1.1\r\nContent-Length: 99999999999\r\n\r\n",
    b"POST /v1/chat/completions HTTP/1.1\r\nContent-Length: 2\r\nContent-Length: 3\r\n\r\n{}}",
    b"POST /v1/chat/completions HTTP/1.1\r\nContent-Length: 2\r\nTransfer-Encoding: chunked\r\n\r\n{}",
    post({"messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "http://192.168.1.1/"}}]}]}),
    post({"messages": [{"role": "user", "content": [{"type": "image_url", "image_url": "file:///etc/passwd"}]}]}),
    post({"messages": [{"role": "user", "content": [{"type": "input_audio", "input_audio": {"url": "http://192.168.1.1/"}}]}]}),
])
def test_everything_else_is_refused_before_the_model(tmp_path: Path, raw: bytes) -> None:
    async def check(model: FakeModel) -> None:
        answer = await ask(tmp_path / "model.sock", raw)
        assert answer.startswith("HTTP/1.1 4") and model.seen == []

    told = with_gateway(tmp_path, check)
    assert told and told[0].startswith("[area protetta] rifiutato")


def test_images_inside_the_request_and_chunked_bodies_pass(tmp_path: Path) -> None:
    body = {"messages": [{"role": "user", "content": [{"type": "text", "text": "x"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}}]},
                         {"role": "assistant", "content": None, "tool_calls": []}]}
    data = json.dumps(body).encode()

    async def check(model: FakeModel) -> None:
        raw = b"POST /v1/chat/completions HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n" + f"{len(data):x}\r\n".encode() + data + b"\r\n0\r\n\r\n"
        assert (await ask(tmp_path / "model.sock", raw)).startswith("HTTP/1.1 200")
        assert model.seen[0][1]["messages"] == body["messages"]

    with_gateway(tmp_path, check)


def test_a_job_uses_one_place_of_the_model(tmp_path: Path) -> None:
    async def check(model: FakeModel) -> None:
        await asyncio.gather(*(ask(tmp_path / "model.sock", post({"messages": HELLO})) for _ in range(3)))
        assert len(model.seen) == 3 and model.most == 1

    with_gateway(tmp_path, check)


def client_hello(name: str) -> bytes:
    import ssl
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    tls = ssl.create_default_context().wrap_bio(incoming, outgoing, server_hostname=name)
    with pytest.raises(ssl.SSLWantReadError):
        tls.do_handshake()
    return outgoing.read()


def test_the_name_inside_tls() -> None:
    assert gateway.server_name(client_hello("pypi.org")) == "pypi.org"
    for broken in (b"", b"GET / HTTP/1.1\r\n", client_hello("pypi.org")[:60], b"\x16" + b"\xff" * 200):
        assert gateway.server_name(broken) is None


@pytest.mark.parametrize(("address", "public"), [
    ("151.101.0.223", True), ("2a04:4e42::223", True), ("192.168.1.1", False), ("10.0.0.1", False), ("127.0.0.1", False),
    ("169.254.169.254", False), ("100.64.0.1", False), ("::1", False), ("::ffff:192.168.1.1", False), ("fe80::1%eth0", False),
    ("0.0.0.0", False), ("224.0.0.1", False), ("fd00::1", False),
])
def test_public_addresses(address: str, public: bool) -> None:
    assert gateway.is_public(address) is public


@pytest.fixture
def far(monkeypatch: pytest.MonkeyPatch):
    """The other end of the package proxy: every host resolves to `address`, every connection lands on a local server."""
    state = {"address": "151.101.0.223", "received": b"", "connections": []}

    async def resolve(host, port, **_):
        return [(2, 1, 6, "", (state["address"], port))]

    async def connect(address, port):
        state["connections"].append((address, port))
        ours, theirs = __import__("socket").socketpair()

        async def answer() -> None:
            reader, writer = await asyncio.open_connection(sock=theirs)
            state["received"] = await reader.read(65536)
            writer.write(b"RISPOSTA")
            await writer.drain()
            writer.close()

        state["task"] = asyncio.create_task(answer())
        return await original(sock=ours)

    original = asyncio.open_connection
    monkeypatch.setattr(asyncio.base_events.BaseEventLoop, "getaddrinfo", lambda self, *a, **k: resolve(*a, **k))
    monkeypatch.setattr(gateway.asyncio, "open_connection", lambda *a, **k: original(*a, **k) if k.get("sock") else connect(*a))
    return state


def test_an_allowed_host_passes(tmp_path: Path, far: dict) -> None:
    hello = client_hello("pypi.org")

    async def check(_: FakeModel) -> None:
        assert (await ask(tmp_path / "packages.sock", b"CONNECT pypi.org:443 HTTP/1.1\r\n\r\n" + hello)).endswith("\r\n\r\nRISPOSTA")

    assert with_gateway(tmp_path, check, ("pypi.org",)) == []
    assert far["connections"] == [("151.101.0.223", 443)] and far["received"] == hello


@pytest.mark.parametrize("request_line", ["CONNECT example.com:443", "CONNECT pypi.org:22", "CONNECT x.pypi.org:443", "GET http://pypi.org/",
                                          "CONNECT pypi.org.example.com:443", "CONNECT 192.168.1.1:443", "CONNECT :443"])
def test_another_destination_is_refused(tmp_path: Path, far: dict, request_line: str) -> None:
    async def check(_: FakeModel) -> None:
        assert (await ask(tmp_path / "packages.sock", f"{request_line} HTTP/1.1\r\n\r\n".encode())).startswith("HTTP/1.1 403")

    assert with_gateway(tmp_path, check, ("pypi.org",)) and far["connections"] == []


def test_an_allowed_name_that_leads_home_is_refused(tmp_path: Path, far: dict) -> None:
    far["address"] = "192.168.1.1"

    async def check(_: FakeModel) -> None:
        assert (await ask(tmp_path / "packages.sock", b"CONNECT pypi.org:443 HTTP/1.1\r\n\r\n")).startswith("HTTP/1.1 403")

    with_gateway(tmp_path, check, ("pypi.org",))
    assert far["connections"] == []


def test_another_name_inside_the_connection_sends_nothing(tmp_path: Path, far: dict) -> None:
    async def check(_: FakeModel) -> None:
        answer = await ask(tmp_path / "packages.sock", b"CONNECT pypi.org:443 HTTP/1.1\r\n\r\n" + client_hello("evil.example.com"))
        assert "RISPOSTA" not in answer

    told = with_gateway(tmp_path, check, ("pypi.org",))
    assert far["received"] == b"" and "altro nome" in told[0]


@real
def test_the_ways_out_from_inside_the_area(area: sandbox.Area) -> None:
    script = ("import json, urllib.request as u\n"
              "print(u.build_opener(u.ProxyHandler({})).open(u.Request('http://127.0.0.1:8080/v1/chat/completions',"
              " json.dumps({'messages': [{'role': 'user', 'content': 'x'}]}).encode())).read().decode())\n"
              "try: u.urlopen('https://example.com', timeout=10)\nexcept Exception as e: print(e)")

    async def check(model: FakeModel) -> None:
        started = time.monotonic()
        process = await asyncio.create_subprocess_exec(*area.argv(["python3", "-c", script]), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await process.communicate()
        assert out.decode().startswith("uno due\n") and "403" in out.decode(), err.decode()
        assert time.monotonic() - started < 20

    with_gateway(area.run, check, ("pypi.org",))


# ── configuration ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw", [{"x": 1}, {"memory_mib": 0}, {"max_processes": True}, {"domains": ["*.pypi.org"]}, {"domains": ["https://pypi.org"]},
                                 {"domains": ["localhost"]}, {"domains": ["1.2.3.4"]}, {"domains": "pypi.org"}, {"paths": [""]}, []])
def test_a_wrong_sandbox_table_is_refused(raw: object) -> None:
    with pytest.raises(ValueError):
        parse_sandbox(raw)


@pytest.mark.parametrize("raw", [{}, {"url": "ftp://x/v1", "name": "m", "context": 1}, {"url": "http://u:p@x/v1", "name": "m", "context": 1},
                                 {"url": "http://x/v1", "name": " ", "context": 1}, {"url": "http://x/v1", "name": "m"}])
def test_a_wrong_model_table_is_refused(raw: object) -> None:
    with pytest.raises(ValueError):
        parse_model(raw)


def test_the_tables_as_documented() -> None:
    assert parse_sandbox({}) == SandboxConfig()
    assert parse_model({"url": "http://x:8080/v1/", "name": "m", "context": 131072}) == ModelConfig("http://x:8080/v1", "m", 131072, 32000)


