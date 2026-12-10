"""What every test of the module is given."""

import ipaddress
import socket

import pytest
from project_generator_lab.core import usage


@pytest.fixture(autouse=True)
def usage_kept_apart(tmp_path, monkeypatch):
    """The account of the calls is a folder of the working module (data/usage): a test that goes through a route
    with a project's id in the address would write into it. Each test has its own."""
    monkeypatch.setattr(usage, "USAGE_DIR", tmp_path / "usage")


@pytest.fixture(autouse=True)
def no_external_network(monkeypatch):
    """A missing fake must never send learning materials or spend provider credit during this suite."""
    original = socket.socket.connect
    attempts = []

    def connect(sock, address):
        if isinstance(address, tuple):
            host = str(address[0])
            try:
                local = ipaddress.ip_address(host).is_loopback
            except ValueError:
                local = host.lower() == "localhost"
            if not local:
                attempts.append(host)
                raise OSError("External network is disabled in project lab tests; inject a fake adapter.")
        return original(sock, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    yield
    assert not attempts, "A test attempted external network access; inject a fake: " + ", ".join(attempts)
