"""Answers for the station's own .local name on the home network, and nothing else.

Phones ask for such names with multicast DNS (RFC 6762). Raspberry Pi OS already
answers for its host name, but the name on the printed card belongs to one station
and must work without changing the system. It runs only while the home door is open.

Any device on the network can claim the name too, and a phone may believe it. The
station asks for its own name now and then and remembers another answer for an hour, so it
can warn. It listens for such answers over IPv6 too, though it never answers there.
It cannot see an answer that was sent to one phone only.
"""

import ipaddress
import socket
import struct
import sys
import threading
import time

from .home import NETWORKS, address

GROUP, GROUP6, PORT = "224.0.0.251", "ff02::fb", 5353
A, AAAA, NSEC, ANY, IN = 1, 28, 47, 255, 1
FLUSH = 0x8000  # this station is the only one with the name
LIFE = 120
ASK = 60  # seconds between questions for its own name
KEPT = 3600  # seconds that a warning stays after the last false answer


def _name(name):
    parts = name.split(".")
    return b"".join(bytes([len(p)]) + p.encode() for p in parts) + b"\0"


def _read(packet, at):
    """The name at this place, and where it ends. Compressed names are followed."""
    labels, end, jumps = [], None, 0
    while size := packet[at]:
        if size >= 0xC0:
            end = at + 2 if end is None else end
            at = struct.unpack_from(">H", packet, at)[0] & 0x3FFF
            jumps += 1
        else:
            labels.append(packet[at + 1 : at + 1 + size])
            at += size + 1
        if jumps > 8 or len(labels) > 16:
            raise IndexError("Not a usable name")
    return b".".join(labels).lower(), at + 1 if end is None else end


def _questions(packet):
    """The (name, type) pairs a query asks for."""
    flags, count = struct.unpack_from(">HH", packet, 2)
    if flags & 0x8000 or count > 32:
        return
    at = 12
    for _ in range(count):
        name, at = _read(packet, at)
        kind, _ = struct.unpack_from(">HH", packet, at)
        at += 4
        yield name, kind


def claims(packet, name):
    """The addresses that a reply gives for this name."""
    found = []
    try:
        flags, questions, *records = struct.unpack_from(">5H", packet, 2)
        if not flags & 0x8000 or questions > 32:
            return found
        at = 12
        for _ in range(questions):
            at = _read(packet, at)[1] + 4
        for _ in range(min(sum(records), 64)):
            given, at = _read(packet, at)
            kind, _, _, size = struct.unpack_from(">HHIH", packet, at)
            at += 10
            data = packet[at : at + size]
            at += size
            if given == name.encode() and (kind, len(data)) in ((A, 4), (AAAA, 16)):
                found.append(str(ipaddress.ip_address(data)))
    except (IndexError, struct.error):
        pass  # what was read before the damage still counts
    return found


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
        self._own = set()  # every address this station has had
        self._seen = None  # when another device last answered for the name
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
        self._six, self._links = self._listen_six(), {}
        self._open = True
        self._join()  # first, so that its own address is no surprise
        if self._six:
            threading.Thread(target=self._run_six, daemon=True, name="name6").start()
        self._thread = threading.Thread(target=self._run, daemon=True, name="name")
        self._thread.start()

    @property
    def claimed(self):
        """Whether another device answers for the name, or did in the last hour."""
        return self._seen is not None and time.monotonic() - self._seen < KEPT

    @staticmethod
    def _listen_six():
        """A phone may believe an answer over IPv6, so look there as well."""
        six = None
        try:
            six = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
            six.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            six.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            six.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_RECVPKTINFO, 1)
            six.bind(("::", PORT))
            six.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_HOPS, 255)
            six.settimeout(0.5)
        except OSError:  # a network without IPv6
            if six:
                six.close()
            return None
        return six

    def _join_six(self):
        links = {number for number, name in socket.if_nameindex() if name != "lo"}
        for number in links - {*self._links}:
            group = socket.inet_pton(socket.AF_INET6, GROUP6)
            try:
                self._six.setsockopt(
                    socket.IPPROTO_IPV6,
                    socket.IPV6_JOIN_GROUP,
                    group + struct.pack("@I", number),
                )
            except OSError:
                continue  # not up yet
            self._links[number] = True
        self._links = {number: True for number in self._links if number in links}

    def _run_six(self):
        group = socket.inet_pton(socket.AF_INET6, GROUP6)
        while self._open:
            try:
                packet, about, _, sender = self._six.recvmsg(9000, 64)
                near = ipaddress.ip_address(sender[0].partition("%")[0])
            except TimeoutError:
                continue
            except (OSError, ValueError):
                return
            # No router passes on what is sent to the group, so this came from here,
            # whatever address it was sent from.
            shared = any(data[:16] == group for _, _, data in about)
            if near.is_link_local or shared:
                self._look(packet)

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
        self._own.add(own)

    def _ask(self):
        """Another device that wants the name will probably answer this too."""
        head = struct.pack(">6H", 0, 0, 1, 0, 0, 0)
        question = head + _name(self._name) + struct.pack(">HH", A, IN)
        try:
            self._socket.sendto(question, (GROUP, PORT))
        except OSError:
            pass  # no network yet
        for number in list(self._links):
            try:
                self._six.sendto(question, (GROUP6, PORT, 0, number))
            except OSError:
                pass

    def _look(self, packet):
        """A router may repeat this station's own answers, so compare addresses."""
        found = claims(packet, self._name)
        if any(one not in self._own for one in found):
            if not self.claimed:
                print("Another device answers to this station's name", file=sys.stderr)
            self._seen = time.monotonic()

    def _run(self):
        look = ask = 0
        while self._open:
            if time.monotonic() >= look:
                self._join()
                if self._six:
                    self._join_six()
                look = time.monotonic() + 5
            if time.monotonic() >= ask:
                self._ask()
                ask = time.monotonic() + ASK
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
            if own.startswith("127."):
                continue
            self._own.add(own)
            self._look(packet)
            reply = answer(packet, self._name, own, once)
            if reply is None:
                continue
            try:
                self._socket.sendto(reply, (sender, port) if once else (GROUP, PORT))
            except OSError:
                pass  # the network went away. The next question may work.

    def close(self):
        self._open = False
        self._thread.join(2)
        self._socket.close()
        if self._six:
            self._six.close()


def announce(name):
    """Answer for this name until closed. None if the network does not allow it."""
    try:
        return Name(name)
    except OSError as exc:
        print(f"The name is not available ({type(exc).__name__})", file=sys.stderr)
        return None
