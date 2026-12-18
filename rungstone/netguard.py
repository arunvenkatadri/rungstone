"""netguard - block every network connection from this Python process while a Rungstone command runs.

Uses Python's audit hooks (PEP 578), which fire inside the socket module's C code for every connect, send-to,
name lookup and bind, whatever library makes the call. While the guard is on, each of those is refused and
recorded:

- socket.connect (any address, loopback included), socket.sendto, socket.sendmsg
- name lookups: socket.getaddrinfo, gethostbyname, gethostbyname_ex, gethostbyaddr, getnameinfo
- socket.bind to anything but 127.0.0.1 or ::1 (the workbench's own listening socket is the only bind)

A refused call raises NetworkBlocked; the command stops and rungstone exits with code 4. Child processes
(git, for diff --git and review --git) are outside the hook, so the guard also sets GIT_ALLOW_PROTOCOL to an
empty list for them (git then refuses every transport, http, https, ssh and git alike) and turns off git's
terminal prompt. Audit hooks cannot be removed, so the hook is added once and switched on and off.
"""

import contextlib
import os
import sys
import threading

LOOPBACK = ("127.0.0.1", "::1")
_EVENTS = ("socket.connect", "socket.sendto", "socket.sendmsg", "socket.getaddrinfo", "socket.gethostbyname",
           "socket.gethostbyaddr", "socket.getnameinfo")
_state = {"on": 0, "attempts": [], "installed": False}
_lock = threading.Lock()


class NetworkBlocked(RuntimeError):
    """A network call was attempted while the guard was on."""


def _describe(event, args):
    try:
        if event in ("socket.connect", "socket.bind", "socket.sendto"):
            return "%s %r" % (event, args[-1])
        return "%s %r" % (event, args[:2] if isinstance(args, tuple) else args)
    except Exception:
        return event


def _hook(event, args):
    if not _state["on"] or not event.startswith("socket."):
        return
    if event == "socket.bind":
        addr = args[1] if len(args) > 1 else None
        if not (isinstance(addr, tuple) and addr and addr[0] in LOOPBACK):
            if isinstance(addr, (str, bytes)):   # AF_UNIX path: not a network socket
                return
            _refuse(event, args)
        return
    if event in _EVENTS:
        _refuse(event, args)


def _refuse(event, args):
    what = _describe(event, args)
    _state["attempts"].append(what)
    raise NetworkBlocked("network call refused: %s (rungstone makes no network connections)" % what)


def install():
    with _lock:
        if not _state["installed"]:
            sys.addaudithook(_hook)
            _state["installed"] = True


def attempts():
    return list(_state["attempts"])


@contextlib.contextmanager
def blocked():
    """Guard on for the duration; yields the list that collects refused attempts."""
    install()
    saved = {k: os.environ.get(k) for k in ("GIT_ALLOW_PROTOCOL", "GIT_TERMINAL_PROMPT")}
    os.environ["GIT_ALLOW_PROTOCOL"] = ""
    os.environ["GIT_TERMINAL_PROMPT"] = "0"
    with _lock:
        _state["on"] += 1
        start = len(_state["attempts"])
    found = []
    try:
        yield found
    finally:
        with _lock:
            _state["on"] -= 1
            found.extend(_state["attempts"][start:])
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
