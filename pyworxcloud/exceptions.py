"""Landroid Cloud exception definitions."""

from __future__ import annotations

import warnings


class InvalidDataDecodeException(Exception):
    """Raised when there was an error decoding data."""


class NoPartymodeError(Exception):
    """Define an error when party mode is not supported."""

    def __init__(self, *args, **kwargs) -> None:
        Exception.__init__(self, *args, **kwargs)


class NoPauseModeError(NoPartymodeError):
    """Deprecated compatibility alias for NoPartymodeError."""

    def __init__(self, *args, **kwargs) -> None:
        warnings.warn(
            "NoPauseModeError is deprecated; use NoPartymodeError instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        Exception.__init__(self, *args, **kwargs)


class NoOfflimitsError(Exception):
    """Define an error when Off Limits module isn't present or supported."""


class NoOneTimeScheduleError(Exception):
    """Define an error when OTS is not supported."""


class OfflineError(Exception):
    """Define an offline error."""


class TokenError(Exception):
    """Define an token error."""


class APIException(Exception):
    """Define an error when communicating with the API."""


class TimeoutException(Exception):
    """Define a timeout error."""


class RequestException(Exception):
    """Define a request exception."""


class RateLimit(Exception):
    """Defines a ratelimit exception."""

    def __init__(self, message):
        """Custom ratelimit exception class"""
        super(RateLimit, self).__init__(message)
        self.message = message


class MQTTException(Exception):
    """Defines a MQTT exception."""


# Exception classes for URL requests
class RequestError(Exception):
    """Define a bad request error (400)."""


class AuthorizationError(Exception):
    """Represents an authorization error (401)."""


class ForbiddenError(Exception):
    """Represents an access forbidden error (403)."""


class MowerListForbiddenError(ForbiddenError):
    """The account was denied access to the Kress consumer mower list."""


class NotFoundError(Exception):
    """Represents a not found error (404)."""


class TooManyRequestsError(Exception):
    """Represents a error when request quota have been exceeded (429)."""


class InternalServerError(Exception):
    """Represents an internal server error (500)."""


class ServiceUnavailableError(Exception):
    """Represents a service unavailable error (503)."""


class APIError(Exception):
    """Error representing a generic API error."""


class MowerNotFoundError(Exception):
    """Error raised when a specific requested mower was not found in the result."""


class NoConnectionError(Exception):
    """Raised when the endpoint cannot be reached."""


class ZoneNotDefined(Exception):
    """Raised when the requested zone is not defined."""


class ZoneNoProbability(Exception):
    """Raised when the requested zone is has no probability set."""


class NoCuttingHeightError(Exception):
    """Raised when the mower doesn't support setting or retrieving cutting height."""


class NoACSModuleError(Exception):
    """Raised when the mower doesn't have ACS module."""


class NoPositionLightError(Exception):
    """Raised when the mower doesn't have a position light module."""


class NoFirmwareOtaError(Exception):
    """Raised when the mower does not support OTA firmware upgrades."""


class NoFirmwareAvailableError(Exception):
    """Raised when no OTA firmware upgrade is currently available."""
