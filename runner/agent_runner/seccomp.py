"""The system call filter of the protected area: a classic BPF program, as bubblewrap wants it (`--seccomp`).

It takes away what a program in the area has no use for and an attack does: new user namespaces (with one, a process is
root of a copy of the system, and reaches most of the kernel's bugs), mounts, the keyring of the session, and a few
interfaces with a long history of holes. Everything else passes.
"""
from __future__ import annotations

import errno
import platform
import struct

# name: (x86_64, aarch64)
DENIED = {
    "mount": (165, 40), "umount2": (166, 39), "pivot_root": (155, 41), "setns": (308, 268), "keyctl": (250, 219),
    "add_key": (248, 217), "request_key": (249, 218), "bpf": (321, 280), "perf_event_open": (298, 241),
    "userfaultfd": (323, 282), "io_uring_setup": (425, 425), "io_uring_enter": (426, 426), "io_uring_register": (427, 427),
    "open_tree": (428, 428), "move_mount": (429, 429), "fsopen": (430, 430), "fsconfig": (431, 431), "fsmount": (432, 432),
    "fspick": (433, 433), "mount_setattr": (442, 442),
}
CLONE, UNSHARE, CLONE3 = (56, 220), (272, 97), 435
MACHINES = {"x86_64": (0, 0xC000003E), "aarch64": (1, 0xC00000B7)}
NEWUSER = 0x10000000

LOAD, EQUAL, AT_LEAST, SET, RETURN = 0x20, 0x15, 0x35, 0x45, 0x06  # BPF: ld word abs, jeq, jge, jset, ret
ALLOW, ERROR = 0x7FFF0000, 0x00050000


def program() -> bytes | None:
    """The filter for this machine; None if its architecture is not one of the two known."""
    if platform.machine() not in MACHINES:
        return None
    index, arch = MACHINES[platform.machine()]
    refuse, missing = ERROR | errno.EPERM, ERROR | errno.ENOSYS

    def when(test: int, value: int, answer: int) -> list[tuple[int, int, int, int]]:
        return [(test, 0, 1, value), (RETURN, 0, 0, answer)]

    code = [(LOAD, 0, 0, 4), (EQUAL, 1, 0, arch), (RETURN, 0, 0, missing), (LOAD, 0, 0, 0)]
    if index == 0:
        code += when(AT_LEAST, 0x40000000, missing)  # the x32 calls: the same functions under other numbers
    for numbers in DENIED.values():
        code += when(EQUAL, numbers[index], refuse)
    code += when(EQUAL, CLONE3, missing)  # its flags are in memory, where a filter cannot look: libc then uses clone
    for numbers in (CLONE, UNSHARE):
        code += [(EQUAL, 0, 4, numbers[index]), (LOAD, 0, 0, 16), (SET, 0, 1, NEWUSER), (RETURN, 0, 0, refuse), (RETURN, 0, 0, ALLOW)]
    code.append((RETURN, 0, 0, ALLOW))
    return b"".join(struct.pack("<HBBI", *step) for step in code)
