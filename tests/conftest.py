"""Headless tests may only resolve and connect to numeric loopback addresses."""
import os
import sys
from ipaddress import ip_address

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _local_only(event, args):
    if event in {"socket.connect", "socket.sendto", "socket.sendmsg"}:
        address = args[1]
        if not isinstance(address, tuple):  # Local pipes and Unix domain sockets.
            return
        host = address[0]
    elif event == "socket.getaddrinfo":
        host = args[0]
    else:
        return
    if isinstance(host, bytes):
        host = host.decode("ascii")
    try:
        if ip_address(host).is_loopback:
            return
    except ValueError:
        pass
    raise AssertionError(f"Offline test attempted {event} for {host!r}")


sys.addaudithook(_local_only)
