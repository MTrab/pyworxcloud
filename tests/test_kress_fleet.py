"""Tests for the documented Kress Connect request and response shapes."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from pyworxcloud import kress_fleet
from pyworxcloud.exceptions import (
    APIException,
    AuthorizationError,
    ForbiddenError,
    TooManyRequestsError,
)
from pyworxcloud.kress_fleet import KressFleetAPI

UUID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
SERIAL = "01234567890123456789"


class Response:
    """Minimal aiohttp response for request tests."""

    def __init__(self, data=None, *, status=200, page=None):
        self.data = data
        self.status = status
        self.headers = {"Pagination-Next-Token": page}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    async def json(self):
        return self.data


def test_discovery_uses_the_official_paths_and_deduplicates_mowers(monkeypatch):
    """Follow pagination, ignore inactive items, and use the physical serial."""
    monkeypatch.setattr(kress_fleet, "REQUEST_INTERVAL", 0)
    detail = {"product_item": {"serial_number": SERIAL}, "status": {"state": "home"}}
    product = {"uuid": UUID, "activated": True}
    request = AsyncMock(
        side_effect=[
            Response([{"location": {"id": 456}, "permission": "owner"}]),
            Response([{"activated": False}, product], page="next"),
            Response([product]),
            Response(detail),
        ]
    )
    client = KressFleetAPI(request)

    assert asyncio.run(client.get_mowers(123)) == {SERIAL: detail}
    calls = request.await_args_list
    assert [call.args for call in calls] == [
        ("GET", "https://api.connect.kress-robotik.com/users/123/locations"),
        (
            "GET",
            "https://api.connect.kress-robotik.com/users/123/locations/456/product-items",
        ),
        (
            "GET",
            "https://api.connect.kress-robotik.com/users/123/locations/456/product-items",
        ),
        ("GET", f"https://api.connect.kress-robotik.com/product-items/{UUID}"),
    ]
    assert calls[2].kwargs["headers"]["Pagination-Starting-Token"] == "next"
    for call in calls:
        assert call.kwargs["headers"]["Accept-Version"] == "2026-09-01"
        assert not call.kwargs["allow_redirects"]


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (Response(status=401), AuthorizationError),
        (Response(status=403), ForbiddenError),
        (Response(status=429), TooManyRequestsError),
        (Response([{"location": {"id": 456}, "permission": "read"}]), ForbiddenError),
    ],
)
def test_discovery_reports_auth_and_rate_limit_errors(response, error):
    """Do not retry throttling or link a different user's locations."""
    request = AsyncMock(return_value=response)
    with pytest.raises(error):
        asyncio.run(KressFleetAPI(request).get_mowers(123))
    request.assert_awaited_once()


def test_discovery_aborts_repeating_pagination(monkeypatch):
    """A defective continuation token cannot keep the client polling."""
    monkeypatch.setattr(kress_fleet, "REQUEST_INTERVAL", 0)
    request = AsyncMock(return_value=Response([], page="same"))
    with pytest.raises(APIException, match="Repeated"):
        asyncio.run(KressFleetAPI(request).get_mowers(123))
    assert request.await_count == 2


def test_one_client_serializes_overlapping_requests(monkeypatch):
    """Concurrent discovery jobs respect the same request interval."""
    monkeypatch.setattr(kress_fleet, "REQUEST_INTERVAL", 0.02)

    async def check():
        starts = []

        async def request(*_args, **_kwargs):
            starts.append(asyncio.get_running_loop().time())
            return Response(status=429)

        client = KressFleetAPI(request)
        results = await asyncio.gather(
            client.get_mowers(123), client.get_mowers(123), return_exceptions=True
        )
        assert all(isinstance(exc, TooManyRequestsError) for exc in results)
        assert starts[1] - starts[0] >= 0.02

    asyncio.run(check())
