"""`make test` is offline (README, "Run it": "no network, no database, no API key"): held for every test in this directory.

A connection from this process to anything but this machine, and a name lookup of anything but ``localhost``, raise
``OfflineViolation`` while the tests run. Loopback stays open (the fake OTLP and Ollama servers of two tests listen on
127.0.0.1) and so do Unix sockets and socket pairs (asyncio, subprocess pipes). ``test_offline.py`` shows the guard
refusing a connection and the database and key halves of the sentence.
"""
from __future__ import annotations

import ipaddress
import socket

import pytest


class OfflineViolation(OSError):
    """A test tried to reach the network; `make test` promises it never does."""


_LOCAL_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost"}


def _host_is_local(host) -> bool:
    if host is None or host == "":
        return True
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    host = str(host).split("%", 1)[0]
    if host.lower() in _LOCAL_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex
_real_getaddrinfo = socket.getaddrinfo


def _check(sock: socket.socket, address) -> None:
    if sock.family in (socket.AF_INET, socket.AF_INET6) and not _host_is_local(address[0]):
        raise OfflineViolation(f"make test is offline: a test tried to connect to {address[0]!r}")


def _connect(self, address):
    _check(self, address)
    return _real_connect(self, address)


def _connect_ex(self, address):
    _check(self, address)
    return _real_connect_ex(self, address)


def _getaddrinfo(host, *args, **kwargs):
    if not _host_is_local(host):
        raise OfflineViolation(f"make test is offline: a test tried to look up {host!r}")
    return _real_getaddrinfo(host, *args, **kwargs)


@pytest.fixture(autouse=True, scope="session")
def _offline():
    socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo = _connect, _connect_ex, _getaddrinfo
    try:
        yield
    finally:
        socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo = _real_connect, _real_connect_ex, _real_getaddrinfo
