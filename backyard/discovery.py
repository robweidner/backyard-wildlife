"""Answers for the station's own .local name on the home network, and nothing else.

Phones ask for such names with multicast DNS (RFC 6762). Raspberry Pi OS already
answers for its host name, but the name on the printed card belongs to one station
and must work without changing the system. It runs only while the home door is open.
"""

import ipaddress
import socket
import struct
import sys
import threading
import time

from .home import NETWORKS, address

GROUP, PORT = "224.0.0.251", 5353
A, NSEC, ANY, IN = 1, 47, 255, 1
FLUSH = 0x8000  # this station is the only one with the name
LIFE = 120


def _name(name):
    parts = name.split(".")
    return b"".join(bytes([len(p)]) + p.encode() for p in parts) + b"\0"


def _questions(packet):
    """The (name, type) pairs a query asks for. Compressed names are followed."""
    flags, count = struct.unpack_from(">HH", packet, 2)
    if flags & 0x8000 or count > 32:
        return
    at = 12
    for _ in range(count):
        labels, here, jumps = [], at, 0
        while size := packet[here]:
            if size >= 0xC0:
                at = max(at, here + 2) if not jumps else at
                here = struct.unpack_from(">H", packet, here)[0] & 0x3FFF
                jumps += 1
                if jumps > 8:
                    return
                continue
            labels.append(packet[here + 1 : here + 1 + size])
            here += size + 1
            if len(labels) > 16:
                return
        if not jumps:
            at = here + 1
        kind, _ = struct.unpack_from(">HH", packet, at)
        at += 4
        yield b".".join(labels).lower(), kind


def answer(packet, name, own, once=False):
    """The reply to one query, or None. `own` is this station's IPv4 address.

    `once` is for a simple resolver, such as Android's, that asks from a port of its
    own. It gets its question back and must not keep the answer for long.
    """
    try:
        kinds = [kind for asked, kind in _questions(packet) if asked == name.encode()]
    except (IndexError, struct.error):
        return None
    if not kinds:
        return None
    title, near = _name(name), (IN, 10) if once else (IN | FLUSH, LIFE)
    number = title + struct.pack(">HHIH", A, *near, 4)
    number += ipaddress.IPv4Address(own).packed
    # Says that there is no IPv6 address, so a phone does not wait for one.
    only = title + b"\0\x01\x40"
    only = title + struct.pack(">HHIH", NSEC, *near, len(only)) + only
    records = number + only if {A, ANY} & {*kinds} else only + number
    head, question = b"\0\0", b""
    if once:
        head, question = packet[:2], title + struct.pack(">HH", kinds[0], IN)
    counts = struct.pack(">5H", 0x8400, bool(question), 1, 0, 1)
    return head + counts + question + records


class Name:
    def __init__(self, name):
        self._name, self._joined = name, set()
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            # The system's own service listens on the same port.
            self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self._socket.bind((GROUP, PORT))
            self._socket.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
            self._socket.settimeout(0.5)
        except OSError:
            self._socket.close()
            raise
        self._open = True
        self._thread = threading.Thread(target=self._run, daemon=True, name="name")
        self._thread.start()

    def _join(self):
        """The network may come up, or change, long after the station starts."""
        own = address()
        if own in self._joined or own.startswith("127."):
            return
        group = socket.inet_aton(GROUP) + socket.inet_aton(own)
        try:
            self._socket.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, group)
        except OSError:
            pass  # still joined through an earlier address
        self._joined = {own}

    def _run(self):
        look = 0
        while self._open:
            if time.monotonic() >= look:
                self._join()
                look = time.monotonic() + 5
            try:
                packet, (sender, port) = self._socket.recvfrom(9000)
            except TimeoutError:
                continue
            except OSError:
                return
            near = ipaddress.ip_address(sender)
            if not any(near in network for network in NETWORKS):
                continue
            own, once = address(sender), port != PORT
            reply = answer(packet, self._name, own, once)
            if reply is None or own.startswith("127."):
                continue
            try:
                self._socket.sendto(reply, (sender, port) if once else (GROUP, PORT))
            except OSError:
                pass  # the network went away. The next question may work.

    def close(self):
        self._open = False
        self._thread.join(2)
        self._socket.close()


def announce(name):
    """Answer for this name until closed. None if the network does not allow it."""
    try:
        return Name(name)
    except OSError as exc:
        print(f"The name is not available ({type(exc).__name__})", file=sys.stderr)
        return None
