"""The two ways out of the protected area (docs/tasks/T7_4_CONTRACT.md, 3), served by the runner on Unix sockets.

`model.sock` speaks HTTP and accepts two requests: the list of models (one name, answered here) and a chat completion,
whose `model` is written by the runner. `packages.sock` is a CONNECT proxy towards the configured hosts only.
What comes in was written by a program nobody trusts: sizes are bounded, everything else is refused.
"""
from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import logging
import os
import socket
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from .sandbox_config import ModelConfig

log = logging.getLogger("agent_runner")

HEAD_CAP = 64 * 1024
BODY_CAP = 8 * 1024 * 1024
MESSAGES_CAP = 5000
HEAD_TIMEOUT = 30.0
BODY_TIMEOUT = 60.0
CONNECTIONS = 16  # at once, on each socket: more would take the file descriptors of the runner
CONNECT_TIMEOUT = 15.0
# A program keeps its connections to a registry open for later. When the places are over, those silent for so long give theirs
TUNNEL_IDLE = 2.0
# The first answer waits for the model to load; between two pieces of an answer the model may think for a while
MODEL_TIMEOUT = httpx.Timeout(900.0, connect=10.0)
TLS_CAP = 16 * 1024 + 5

# What passes of a chat request. The rest could reach settings of the server that belong to everybody (slots, adapters)
CHAT_FIELDS = frozenset((
    "messages", "tools", "tool_choice", "parallel_tool_calls", "stream", "stream_options", "temperature", "top_p", "top_k",
    "min_p", "max_tokens", "max_completion_tokens", "stop", "seed", "presence_penalty", "frequency_penalty",
    "response_format", "reasoning_effort", "chat_template_kwargs",
))

# The IPv6 addresses given out so far, without those that carry an IPv4 one inside (6to4, Teredo): it could be of the home
ROUTED = ipaddress.ip_network("2000::/3")
CARRY_IPV4 = (ipaddress.ip_network("2002::/16"), ipaddress.ip_network("2001::/32"))

MODEL_SOCKET, PACKAGES_SOCKET = "model.sock", "packages.sock"


class Refused(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def _listener(folder: Path, name: str) -> socket.socket:
    """A Unix socket bound through its folder's descriptor: a path has about 100 characters at most, a data_dir may not."""
    fd = os.open(folder, os.O_PATH | os.O_DIRECTORY)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.bind(f"/proc/self/fd/{fd}/{name}")
    except OSError:
        sock.close()
        raise
    finally:
        os.close(fd)
    sock.setblocking(False)
    return sock


async def _head(reader: asyncio.StreamReader) -> tuple[str, str, dict[str, str]]:
    """Method, target and headers (lower case) of a request."""
    try:
        raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), HEAD_TIMEOUT)
    except asyncio.LimitOverrunError:
        raise Refused(431, "intestazioni troppo lunghe") from None
    lines = raw.decode("latin-1").split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) != 3:
        raise Refused(400, "richiesta non valida")
    headers: dict[str, str] = {}
    for line in filter(None, lines[1:]):
        name, sep, value = line.partition(":")
        if not sep or name.lower() in headers:  # a repeated header is how two readers end up disagreeing
            raise Refused(400, "intestazioni non valide")
        headers[name.lower()] = value.strip()
    return parts[0], parts[1], headers


async def _body(reader: asyncio.StreamReader, headers: dict[str, str]) -> bytes:
    if "transfer-encoding" in headers:
        if headers["transfer-encoding"].lower() != "chunked" or "content-length" in headers:
            raise Refused(400, "corpo non valido")
        body = bytearray()
        while size := int((await reader.readuntil(b"\r\n")).split(b";")[0], 16):
            if size < 0 or len(body) + size > BODY_CAP:
                raise Refused(413, "richiesta troppo grande")
            body += await reader.readexactly(size)
            await reader.readexactly(2)
        return bytes(body)
    length = headers.get("content-length", "")
    if not length.isdigit():
        raise Refused(411, "manca la lunghezza del corpo")
    if int(length) > BODY_CAP:
        raise Refused(413, "richiesta troppo grande")
    return await reader.readexactly(int(length))


def _respond(writer: asyncio.StreamWriter, status: int, payload: dict) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode()
    writer.write(f"HTTP/1.1 {status} {'OK' if status == 200 else 'Refused'}\r\nContent-Type: application/json\r\n"
                 f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)


def chat_request(raw: bytes, model: str) -> dict:
    """The request that goes to the model: known fields only, our `model`, images only inside the request itself. With an
    address the server would fetch it from the home network, and the answer would tell what is there."""
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):
        raise Refused(400, "il corpo non è JSON") from None
    if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
        raise Refused(400, "il corpo non è una richiesta di chat")
    if len(body["messages"]) > MESSAGES_CAP:
        raise Refused(413, "troppi messaggi")
    for message in body["messages"]:
        content = message.get("content") if isinstance(message, dict) else 0
        if content is None or isinstance(content, str):
            continue
        for part in content if isinstance(content, list) else [None]:
            kind = part.get("type") if isinstance(part, dict) else None
            image = part.get("image_url") if kind == "image_url" else None
            url = image.get("url") if isinstance(image, dict) else image
            if kind != "text" and not (isinstance(url, str) and url.startswith("data:image/")):
                raise Refused(403, "in una richiesta passano solo testo e immagini incluse")
    return {**{key: value for key, value in body.items() if key in CHAT_FIELDS}, "model": model}


def server_name(hello: bytes) -> str | None:
    """The SNI of a TLS ClientHello that fits in one record; None if it is not one, or has no name."""
    try:
        if hello[0] != 22 or hello[5] != 1:
            return None
        at = 5 + 4 + 2 + 32
        at += 1 + hello[at]
        at += 2 + int.from_bytes(hello[at:at + 2])
        at += 1 + hello[at]
        end = at + 2 + int.from_bytes(hello[at:at + 2])
        at += 2
        while at + 4 <= end:
            kind, size = int.from_bytes(hello[at:at + 2]), int.from_bytes(hello[at + 2:at + 4])
            if kind == 0:  # list length (2), type (1, zero is a host name), name length (2), name
                length = int.from_bytes(hello[at + 7:at + 9])
                name = hello[at + 9:at + 9 + length]
                return name.decode("ascii").lower() if hello[at + 6] == 0 and len(name) == length else None
            at += 4 + size
    except (IndexError, UnicodeDecodeError):
        return None
    return None


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif ip not in ROUTED or any(ip in network for network in CARRY_IPV4):
            return False
    return ip.is_global and not ip.is_multicast


async def _pump(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, beat: Callable[[], None]) -> None:
    with contextlib.suppress(OSError):
        while data := await reader.read(65536):
            beat()
            writer.write(data)
            await writer.drain()
        if writer.can_write_eof():
            writer.write_eof()


class Gateway:
    """The sockets of one job. `model` or `domains` empty: that way out does not exist."""

    def __init__(self, folder: Path, model: ModelConfig | None, domains: tuple[str, ...],
                 tell: Callable[[str], None] = lambda line: None) -> None:
        self.folder = folder
        self.model = model
        self.domains = frozenset(domains)
        self.tell = tell  # a refused request, for the events of the job
        self.one_at_a_time = asyncio.Semaphore(1)  # the model has few places: a job takes one, the rest is for the user
        self.servers: list[asyncio.Server] = []
        self.connections: set[asyncio.Task] = set()
        self.tunnels: dict[asyncio.Task, float] = {}  # to a registry -> when it last carried something
        self.told_full = False
        self.http: httpx.AsyncClient | None = None

    async def open(self) -> None:
        if self.model:
            self.http = httpx.AsyncClient(timeout=MODEL_TIMEOUT, follow_redirects=False, trust_env=False)
            await self._serve(MODEL_SOCKET, self._model)
        if self.domains:
            await self._serve(PACKAGES_SOCKET, self._packages)

    async def close(self) -> None:
        for server in self.servers:
            server.close()
        for task in list(self.connections):
            task.cancel()
        await asyncio.gather(*self.connections, return_exceptions=True)
        if self.http:
            await self.http.aclose()

    async def _serve(self, name: str, answer: Callable) -> None:
        places = 0

        async def connection(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            nonlocal places
            if places >= CONNECTIONS and not (name == PACKAGES_SOCKET and self._drop_idle()):
                if not self.told_full:
                    self.told_full = True
                    self.tell("[area protetta] troppe connessioni insieme: qualcuna è stata chiusa")
                writer.close()
                return
            task = asyncio.current_task()
            assert task
            places += 1
            self.connections.add(task)
            try:
                await answer(reader, writer)
            except Refused as err:
                self.tell(f"[area protetta] rifiutato: {err}")
                _respond(writer, err.status, {"error": {"message": str(err)}})
            except (OSError, EOFError, ValueError, asyncio.LimitOverrunError, httpx.HTTPError) as err:
                log.info("%s: %s", name, type(err).__name__)
            finally:
                places -= 1
                self.connections.discard(task)
                with contextlib.suppress(OSError):
                    writer.close()

        self.servers.append(await asyncio.start_unix_server(connection, sock=_listener(self.folder, name), limit=HEAD_CAP))

    # ── the model ─────────────────────────────────────────────────────────────

    async def _model(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        assert self.model and self.http
        method, target, headers = await _head(reader)
        if (method, target) == ("GET", "/v1/models"):
            _respond(writer, 200, {"object": "list", "data": [{"id": self.model.name, "object": "model"}]})
            return
        if (method, target) != ("POST", "/v1/chat/completions"):
            raise Refused(403, f"il modello accetta solo le richieste di chat, non {method[:10]} {target[:100]}")
        async with self.one_at_a_time:  # the body too: only one is in memory
            raw = await asyncio.wait_for(_body(reader, headers), BODY_TIMEOUT)
            await self._forward(await asyncio.to_thread(chat_request, raw, self.model.name), writer)

    async def _forward(self, body: dict, writer: asyncio.StreamWriter) -> None:
        assert self.model and self.http
        started = False
        try:
            async with self.http.stream("POST", self.model.url + "/chat/completions", json=body) as answer:
                kind = answer.headers.get("content-type", "application/json")
                writer.write(f"HTTP/1.1 {answer.status_code} {answer.reason_phrase}\r\nContent-Type: {kind}\r\n"
                             "Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n".encode("latin-1", "replace"))
                started = True
                async for chunk in answer.aiter_bytes():  # a client that is gone makes drain fail, and the model stops
                    writer.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                    await writer.drain()
                writer.write(b"0\r\n\r\n")
                await writer.drain()
        except httpx.HTTPError as err:
            self.tell(f"[area protetta] il modello non risponde ({type(err).__name__})")
            if not started:
                _respond(writer, 502, {"error": {"message": "il modello non risponde"}})

    async def warm(self) -> None:
        """Have the model loaded before a CLI needs it: that takes a minute, and a CLI may spend it badly."""
        if self.model and self.http:
            body = {"model": self.model.name, "messages": [{"role": "user", "content": "ok"}], "max_tokens": 1}
            try:
                await self.http.post(self.model.url + "/chat/completions", json=body)
            except httpx.HTTPError as err:
                self.tell(f"[area protetta] il modello non risponde ({type(err).__name__})")

    # ── the packages ──────────────────────────────────────────────────────────

    def _drop_idle(self) -> bool:
        """Close the tunnel that has been silent the longest, if one has been for `TUNNEL_IDLE`: is there a place now?"""
        task = min(self.tunnels, key=self.tunnels.__getitem__, default=None)
        if task is None or time.monotonic() - self.tunnels[task] < TUNNEL_IDLE:
            return False
        del self.tunnels[task]
        task.cancel()
        return True

    async def _packages(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        method, target, _ = await _head(reader)
        host, _, port = target.rpartition(":")
        host = host.lower().rstrip(".")
        if method != "CONNECT" or port != "443" or host not in self.domains:
            raise Refused(403, f"indirizzo non ammesso: {method[:10]} {target[:200]}")
        loop = asyncio.get_running_loop()
        found = await asyncio.wait_for(loop.getaddrinfo(host, 443, type=socket.SOCK_STREAM), CONNECT_TIMEOUT)
        address = next((entry[4][0] for entry in found if is_public(entry[4][0])), None)
        if address is None:
            raise Refused(403, f"{host} non porta a un indirizzo pubblico")
        far_reader, far_writer = await asyncio.wait_for(asyncio.open_connection(address, 443), CONNECT_TIMEOUT)
        try:
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            await writer.drain()
            # Many sites share the addresses of a large network: the name asked inside TLS must be the allowed one too
            head = await asyncio.wait_for(reader.readexactly(5), HEAD_TIMEOUT)
            size = int.from_bytes(head[3:5])
            if size + 5 > TLS_CAP:
                raise ConnectionError
            hello = head + await asyncio.wait_for(reader.readexactly(size), HEAD_TIMEOUT)
            if server_name(hello) != host:
                self.tell(f"[area protetta] rifiutato: un altro nome dentro la connessione a {host}")
                return
            far_writer.write(hello)
            await far_writer.drain()
            task = asyncio.current_task()
            assert task

            def beat() -> None:
                if task in self.tunnels:  # not one that is being closed
                    self.tunnels[task] = time.monotonic()

            self.tunnels[task] = time.monotonic()
            try:
                await asyncio.gather(_pump(reader, far_writer, beat), _pump(far_reader, writer, beat))
            finally:
                self.tunnels.pop(task, None)
        finally:
            far_writer.close()
