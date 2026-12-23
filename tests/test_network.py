from __future__ import annotations

import socket
import time
import unittest
from dataclasses import dataclass, replace
from unittest import mock

from youtube_downloader.core import network


def record(address: str, port: int) -> tuple:
    return (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))


class AddressTests(unittest.TestCase):
    def setUp(self) -> None:
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)
        self.port = listener.getsockname()[1]
        network._answering.clear()
        # Nothing answers at this address, which is reserved for documentation.
        self.dead = record("192.0.2.1", self.port)
        self.alive = record("127.0.0.1", self.port)

    def test_a_dead_address_costs_a_moment_and_not_a_timeout(self) -> None:
        started = time.monotonic()
        self.assertEqual(network.fastest([self.dead, self.alive]), self.alive)
        self.assertLess(time.monotonic() - started, 2.0)

    def test_the_address_that_answers_comes_first_from_then_on(self) -> None:
        records = [self.dead, self.alive]
        with mock.patch.object(network, "_resolve", return_value=records), mock.patch.object(network, "fastest", wraps=network.fastest) as race:
            for _ in range(2):
                self.assertEqual(network._addresses("big.test", 443, type=socket.SOCK_STREAM)[0], self.alive)
        self.assertEqual(race.call_count, 1)

    def test_single_addresses_and_other_ports_are_left_alone(self) -> None:
        for records, port in (([self.alive], 443), ([self.dead, self.alive], 25)):
            with mock.patch.object(network, "_resolve", return_value=records), mock.patch.object(network, "fastest") as race:
                self.assertEqual(network._addresses("small.test", port), records)
            race.assert_not_called()

    def test_nothing_changes_when_no_address_answers(self) -> None:
        records = [self.dead, record("192.0.2.2", self.port)]
        with mock.patch.object(network, "_resolve", return_value=records), mock.patch.object(network, "GIVE_UP_AFTER", 0.5):
            self.assertEqual(network._addresses("gone.test", 443), records)


@dataclass
class Request:
    url: str

    def copy(self) -> "Request":
        return replace(self)


class Refused(Exception):
    def __init__(self, status: int) -> None:
        self.status = status


class SecureTests(unittest.TestCase):
    def setUp(self) -> None:
        network._secure.clear()
        self.addCleanup(network._secure.clear)
        self.sent: list[str] = []

    def open(self, url: str, **failures: Exception) -> str:
        def send(request: Request) -> str:
            self.sent.append(request.url)
            failure = failures.get(request.url.split(":", 1)[0])
            if failure:
                raise failure
            return request.url

        return network.open_securely(Request(url), send)

    def test_plain_addresses_are_asked_for_securely(self) -> None:
        self.assertEqual(self.open("http://a.test/v?x=1"), "https://a.test/v?x=1")
        self.assertEqual(network.secured("http://a.test/other"), "https://a.test/other")
        self.assertEqual(network.secured("http://unknown.test/"), "http://unknown.test/")

    def test_a_site_without_https_still_works_and_is_remembered(self) -> None:
        for _ in range(2):
            self.assertEqual(self.open("http://old.test/v", https=ConnectionError()), "http://old.test/v")
        self.assertEqual(self.sent, ["https://old.test/v", "http://old.test/v", "http://old.test/v"])

    def test_not_found_is_taken_as_the_answer(self) -> None:
        with self.assertRaises(Refused):
            self.open("http://a.test/gone", https=Refused(404))
        self.assertEqual(self.sent, ["https://a.test/gone"])

    def test_local_servers_and_secure_addresses_are_left_alone(self) -> None:
        for url in ("http://127.0.0.1:8080/v", "https://a.test/v"):
            self.assertEqual(self.open(url), url)
        self.assertEqual(len(self.sent), 2)


if __name__ == "__main__":
    unittest.main()
