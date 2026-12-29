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


TASK = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"


@pytest.mark.parametrize(
    ("command", "options", "expected"),
    [
        (kress_fleet.FleetCommand.START, {}, {}),
        (
            kress_fleet.FleetCommand.START,
            {"border": True, "zones": [1, 8]},
            {"cut": {"border": True, "zones": [1, 8]}},
        ),
        (kress_fleet.FleetCommand.HOME, {}, {}),
        (kress_fleet.FleetCommand.STOP, {}, {}),
    ],
)
def test_fleet_command_waits_for_confirmed_success(
    monkeypatch, command, options, expected
):
    """Submit once and poll the returned task until Kress confirms the command."""
    monkeypatch.setattr(kress_fleet, "REQUEST_INTERVAL", 0)
    monkeypatch.setattr(kress_fleet, "TASK_POLL_INTERVAL", 0)
    request = AsyncMock(
        side_effect=[
            Response({"task": TASK}, status=201),
            Response({"state": "queued"}),
            Response({"state": "processing"}),
            Response(
                {
                    "state": "completed",
                    f"command_result_{command.value}": {"status": "success"},
                }
            ),
        ]
    )
    asyncio.run(KressFleetAPI(request).execute_command(UUID, command, **options))

    endpoint = f"https://api.connect.kress-robotik.com/product-items/{UUID}/tasks"
    assert [call.args for call in request.await_args_list] == [
        ("POST", endpoint),
        *[("GET", f"{endpoint}/{TASK}")] * 3,
    ]
    assert request.await_args_list[0].kwargs["json"] == {
        "command": command.value,
        f"command_options_{command.value}": expected,
    }
    assert all(
        call.kwargs["headers"]["Accept-Version"] == "2026-09-01"
        for call in request.await_args_list
    )


@pytest.mark.parametrize(
    ("responses", "error"),
    [
        ([Response(status=409)], kress_fleet.FleetTaskBusy),
        ([Response({"task": "invalid"}, status=201)], APIException),
        (
            [Response({"task": TASK}, status=201), Response({"state": "failed"})],
            kress_fleet.FleetTaskFailed,
        ),
        (
            [
                Response({"task": TASK}, status=201),
                Response(
                    {"state": "completed", "command_result_stop": {"status": "offline"}}
                ),
            ],
            kress_fleet.OfflineError,
        ),
        (
            [Response({"task": TASK}, status=201), Response({"state": "completed"})],
            APIException,
        ),
    ],
)
def test_fleet_command_reports_failures_without_resubmitting(
    monkeypatch, responses, error
):
    """Do not treat an accepted, unfinished, or rejected task as success."""
    monkeypatch.setattr(kress_fleet, "REQUEST_INTERVAL", 0)
    request = AsyncMock(side_effect=responses)
    with pytest.raises(error):
        asyncio.run(
            KressFleetAPI(request).execute_command(UUID, kress_fleet.FleetCommand.STOP)
        )
    assert sum(call.args[0] == "POST" for call in request.await_args_list) == 1


def test_fleet_command_times_out_without_resubmitting(monkeypatch):
    """A pending task expires locally and never causes another POST."""
    monkeypatch.setattr(kress_fleet, "REQUEST_INTERVAL", 0)
    request = AsyncMock(
        side_effect=[
            Response({"task": TASK}, status=201),
            Response({"state": "queued"}),
        ]
    )
    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(
            KressFleetAPI(request).execute_command(
                UUID, kress_fleet.FleetCommand.START, timeout=0.1
            )
        )
    assert [call.args[0] for call in request.await_args_list] == ["POST", "GET"]


def test_conflicting_commands_are_not_retried(monkeypatch):
    """A second command can report a conflict while the first is still queued."""
    monkeypatch.setattr(kress_fleet, "REQUEST_INTERVAL", 0)
    monkeypatch.setattr(kress_fleet, "TASK_POLL_INTERVAL", 0.02)

    async def check():
        pending = asyncio.Event()
        request = AsyncMock()

        async def respond(method, _path, **kwargs):
            if method == "POST" and kwargs["json"]["command"] == "start":
                return Response({"task": TASK}, status=201)
            if method == "POST":
                return Response(status=409)
            if not pending.is_set():
                pending.set()
                return Response({"state": "queued"})
            return Response(
                {"state": "completed", "command_result_start": {"status": "success"}}
            )

        request.side_effect = respond
        client = KressFleetAPI(request)
        first = asyncio.create_task(
            client.execute_command(UUID, kress_fleet.FleetCommand.START)
        )
        try:
            await asyncio.wait_for(pending.wait(), timeout=1)
            with pytest.raises(kress_fleet.FleetTaskBusy):
                await client.execute_command(UUID, kress_fleet.FleetCommand.STOP)
        finally:
            await first
        assert sum(call.args[0] == "POST" for call in request.await_args_list) == 2

    asyncio.run(check())
