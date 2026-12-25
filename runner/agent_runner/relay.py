"""Runs inside the protected area, with the system python: the only way out of a place without a network.

    relay.py PORT=SOCKET [PORT=SOCKET ...] -- COMMAND [ARG ...]

Listens on 127.0.0.1:PORT and passes the bytes to the Unix SOCKET, where the runner answers. Then it runs COMMAND with
its own stdin, stdout and stderr, and ends with its exit code. Standard library only: the area has nothing of the runner.
"""
import signal
import socket
import subprocess
import sys
import threading

CHUNK = 65536


def pump(source, target):
    try:
        while data := source.recv(CHUNK):
            target.sendall(data)
        target.shutdown(socket.SHUT_WR)
    except OSError:  # one side is gone: close both, the other thread ends too
        for end in (source, target):
            try:
                end.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def serve(listener, path):
    while True:
        client, _ = listener.accept()
        upstream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            upstream.connect(path)
        except OSError:
            client.close()
            upstream.close()
            continue
        threading.Thread(target=join, args=(client, upstream), daemon=True).start()


def join(client, upstream):
    back = threading.Thread(target=pump, args=(upstream, client), daemon=True)
    back.start()
    pump(client, upstream)
    back.join()
    client.close()
    upstream.close()


def main(argv):
    split = argv.index("--")
    for route in argv[:split]:
        port, path = route.split("=", 1)
        listener = socket.create_server(("127.0.0.1", int(port)), backlog=64)
        threading.Thread(target=serve, args=(listener, path), daemon=True).start()
    signal.signal(signal.SIGINT, signal.SIG_DFL)  # it is ignored around the area: here the command receives it, and may save
    command = subprocess.Popen(argv[split + 1:])
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # we report the code of the command, whatever it decides
    code = command.wait()
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
