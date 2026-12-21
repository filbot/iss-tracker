"""Minimal systemd notify protocol client."""

from __future__ import annotations

import os
import socket


def sd_notify(message: str) -> None:
    """Send a notification to systemd (if running under systemd).

    Uses raw socket to $NOTIFY_SOCKET, avoiding python-systemd dependency.
    Several assignments can be sent at once, separated by newlines.
    """
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return
    try:
        if addr[0] == "@":
            addr = "\0" + addr[1:]
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            sock.sendto(message.encode(), addr)
        finally:
            sock.close()
    except Exception:
        pass


# systemd-timesyncd creates this once it has set the clock from the network,
# and it stays until the next boot.
_TIMESYNC_MARKER = "/run/systemd/timesync/synchronized"


def clock_synchronized() -> bool:
    """Has the system clock been set from the network since boot?

    Matters on the Pi, which has no battery-backed clock: it boots with
    the time of its last shutdown and is wrong by however long it was off
    until NTP corrects it. Anywhere systemd isn't running there is nothing
    to ask, and the answer is yes: such a machine is a development
    computer with an ordinary clock.
    """
    if not os.path.isdir("/run/systemd/system"):
        return True
    return os.path.exists(_TIMESYNC_MARKER)
