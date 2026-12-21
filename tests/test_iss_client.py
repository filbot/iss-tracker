"""Tests for downloading orbital elements: formats, fallback, error reporting."""

import dataclasses

import pytest

from iss_display.config import Settings
from iss_display.data.iss_client import ISSClient, ISSFetchError

from iss_fixtures import LINE1, LINE2

TLE_TEXT = f"ISS (ZARYA)             \r\n{LINE1}\r\n{LINE2}\r\n"
TLE_JSON = ('{"id":"25544","name":"iss","header":"ISS (ZARYA)",'
            f'"line1":"{LINE1}","line2":"{LINE2}"}}')


class FakeResponse:
    def __init__(self, text, status=200, date="Mon, 21 Dec 2026 17:28:41 GMT"):
        self.text = text
        self.status = status
        self.headers = {"Date": date} if date else {}

    def raise_for_status(self):
        if self.status >= 400:
            raise RuntimeError(f"HTTP {self.status}")


def client_serving(responses):
    """A client whose session answers each request with the next item:
    a FakeResponse, or an exception to raise."""
    settings = dataclasses.replace(Settings.load(), iss_tle_url="https://primary.example/tle")
    client = ISSClient(settings)
    queue = list(responses)
    asked = []

    def get(url, timeout):
        asked.append(url)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    client._session.get = get
    return client, asked


@pytest.mark.parametrize("body", [TLE_TEXT, f"{LINE1}\n{LINE2}", TLE_JSON],
                         ids=["three-line", "two-line", "json"])
def test_reads_each_format(body):
    client, _ = client_serving([FakeResponse(body)])
    fetched = client.get_elements()
    assert fetched.orbit.line1 == LINE1
    assert fetched.orbit.line2 == LINE2
    assert fetched.source == "primary.example"


def test_reports_the_server_clock():
    client, _ = client_serving([FakeResponse(TLE_TEXT)])
    assert client.get_elements().server_time == 1797874121.0

    client, _ = client_serving([FakeResponse(TLE_TEXT, date=None)])
    assert client.get_elements().server_time is None


@pytest.mark.parametrize("first", [
    ConnectionError("network down"),
    FakeResponse("", status=503),
    FakeResponse("No GP data found"),
    FakeResponse('{"error":"rate limited"}'),
    FakeResponse(TLE_TEXT.replace("51.6320", "51.6330")),  # corrupted in transit
], ids=["unreachable", "http-error", "empty-result", "json-error", "bad-checksum"])
def test_falls_back_to_the_second_source(first):
    client, asked = client_serving([first, FakeResponse(TLE_JSON)])
    fetched = client.get_elements()
    assert fetched.orbit.line1 == LINE1
    assert fetched.source == "api.wheretheiss.at"
    assert len(asked) == 2


def test_error_names_every_source_that_failed():
    client, _ = client_serving([ConnectionError("network down"), FakeResponse("", status=500)])
    with pytest.raises(ISSFetchError) as exc:
        client.get_elements()
    assert "primary.example: network down" in str(exc.value)
    assert "api.wheretheiss.at: HTTP 500" in str(exc.value)
