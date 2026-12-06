"""Client for the Kress Connect API used by Kress Fleet."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from enum import Enum
from typing import Any
from uuid import UUID

from aiohttp import ClientError, ClientTimeout

from .exceptions import (
    APIException,
    AuthorizationError,
    ForbiddenError,
    NoConnectionError,
    NotFoundError,
    OfflineError,
)
from .utils.requests import _raise_http_status

API_URL = "https://api.connect.kress-robotik.com"
API_VERSION = "2026-09-01"
READ_SCOPES = (
    "api:locations:list",
    "api:product_items:list",
    "api:product_items:view",
)
CONTROL_SCOPES = ("api:product_items:control", "api:product_items:ping")
REQUEST_INTERVAL = 0.21  # Kress allows five requests per second.
REQUEST_TIMEOUT = ClientTimeout(total=10)
TASK_POLL_INTERVAL = 1.0


class FleetCommand(str, Enum):
    """Commands supported by Kress Connect tasks."""

    START = "start"
    STOP = "stop"
    HOME = "home"
    PING = "ping"


class FleetTaskBusy(APIException):
    """Kress already has a task running for this mower."""


class FleetTaskFailed(APIException):
    """Kress reported that the task failed."""


class KressFleetAPI:
    """Discover, monitor and control mowers through Kress Connect."""

    def __init__(self, request: Callable[..., Awaitable[Any]]) -> None:
        """Use a caller-supplied request function that provides OAuth authorization."""
        self._request = request
        self._request_lock = asyncio.Lock()
        self._next_request = 0.0

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        status: int = 200,
        page_token: str | None = None,
        body: dict[str, Any] | None = None,
    ) -> tuple[Any, str | None]:
        headers = {"Accept": "application/json", "Accept-Version": API_VERSION}
        if page_token:
            headers["Pagination-Starting-Token"] = page_token

        async with self._request_lock:
            loop = asyncio.get_running_loop()
            if (delay := self._next_request - loop.time()) > 0:
                await asyncio.sleep(delay)
            self._next_request = loop.time() + REQUEST_INTERVAL

            try:
                options = {"json": body} if body is not None else {}
                response = await self._request(
                    method,
                    f"{API_URL}{path}",
                    headers=headers,
                    timeout=REQUEST_TIMEOUT,
                    allow_redirects=False,
                    **options,
                )
                async with response:
                    if response.status == 401:
                        raise AuthorizationError("Kress rejected the access token")
                    if response.status == 409 and method == "POST":
                        raise FleetTaskBusy("Another Kress Fleet task is in progress")
                    if response.status != status:
                        _raise_http_status(
                            response.status,
                            APIException(f"Kress HTTP {response.status}"),
                        )
                    try:
                        data = await response.json()
                    except (ClientError, ValueError) as err:
                        raise APIException("Invalid Kress JSON response") from err
                    return data, response.headers.get("Pagination-Next-Token")
            except (ClientError, TimeoutError) as err:
                raise NoConnectionError("Could not reach Kress Connect") from err

    async def _list(self, path: str) -> list[dict[str, Any]]:
        items = []
        seen_tokens = set()
        page_token = None
        while True:
            page, page_token = await self._request_json(
                "GET", path, page_token=page_token
            )
            if not isinstance(page, list) or not all(
                isinstance(item, dict) for item in page
            ):
                raise APIException("Expected a Kress Connect list response")
            items.extend(page)
            if not page_token:
                return items
            if page_token in seen_tokens:
                raise APIException("Repeated Kress Connect pagination token")
            seen_tokens.add(page_token)

    async def get_mowers(self, user_id: int) -> dict[str, dict[str, Any]]:
        """Return mower details indexed by serial number for the given user."""
        if type(user_id) is not int or user_id < 1:
            raise ValueError("A positive Kress user ID is required")

        locations = await self._list(f"/users/{user_id}/locations")
        if not any(record.get("permission") == "owner" for record in locations):
            raise ForbiddenError("The OAuth account does not own this Kress user ID")
        mowers = {}
        seen = set()
        for record in locations:
            try:
                location_id = record["location"]["id"]
            except (KeyError, TypeError) as err:
                raise APIException("Invalid Kress location") from err
            if type(location_id) is not int:
                raise APIException("Invalid Kress location ID")

            products = await self._list(
                f"/users/{user_id}/locations/{location_id}/product-items"
            )
            for product in products:
                if not product.get("activated"):
                    continue
                try:
                    product_id = UUID(product["uuid"])
                except (KeyError, ValueError, TypeError, AttributeError) as err:
                    raise APIException("Invalid Kress product item ID") from err
                if product_id in seen:
                    continue
                seen.add(product_id)
                try:
                    detail, _ = await self._request_json(
                        "GET", f"/product-items/{product_id}"
                    )
                except NotFoundError:
                    # The device may have moved since its location was listed.
                    continue
                try:
                    serial = detail["product_item"]["serial_number"]
                except (KeyError, TypeError) as err:
                    raise APIException("Missing Kress mower serial number") from err
                if not isinstance(serial, str) or not serial:
                    raise APIException("Invalid Kress mower serial number")
                mowers[serial] = detail
        return mowers

    async def execute_command(
        self,
        product_id: str,
        command: FleetCommand,
        *,
        border: bool | None = None,
        zones: list[int] | None = None,
        timeout: float = 30.0,
    ) -> None:
        """Create a task once and wait for Kress to confirm its outcome."""
        command = FleetCommand(command)
        path = f"/product-items/{UUID(product_id)}/tasks"
        cut = {}
        if border is not None:
            cut["border"] = border
        if zones is not None:
            cut["zones"] = zones
        if cut and command != FleetCommand.START:
            raise ValueError("Cut options are only available for the start command")
        body = {
            "command": command.value,
            f"command_options_{command.value}": {"cut": cut} if cut else {},
        }
        await asyncio.wait_for(self._execute_task(path, command, body), timeout=timeout)

    async def _execute_task(
        self, path: str, command: FleetCommand, body: dict[str, Any]
    ) -> None:
        """Poll only the task returned by the command submission."""
        created, _ = await self._request_json("POST", path, status=201, body=body)
        try:
            task_id = UUID(created["task"])
        except (KeyError, TypeError, ValueError, AttributeError) as err:
            raise APIException("Invalid Kress task ID") from err
        task_path = f"{path}/{task_id}"
        while True:
            task, _ = await self._request_json("GET", task_path)
            if not isinstance(task, dict):
                raise APIException("Invalid Kress task response")
            state = task.get("state")
            if state == "completed":
                result = task.get(f"command_result_{command.value}")
                if isinstance(result, dict):
                    if result.get("status") == "success":
                        return
                    if result.get("status") == "offline":
                        raise OfflineError("The Kress Fleet mower is offline")
                raise APIException("Invalid Kress task result")
            if state == "failed":
                raise FleetTaskFailed("Kress Fleet could not execute the command")
            if state not in ("queued", "processing"):
                raise APIException("Unknown Kress task state")
            await asyncio.sleep(TASK_POLL_INTERVAL)
