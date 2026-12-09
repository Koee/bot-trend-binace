"""Offline signing primitives for future Binance Spot Demo integration."""

import hashlib
import hmac
import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol
from unicodedata import category
from urllib.parse import quote, urlencode


DEMO_PRIVATE_ORIGIN = "https://demo-api.binance.com"
MAX_RECV_WINDOW_MS = 5000
_PARAMETER_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
_RESERVED_NAMES = {"signature", "timestamp", "recvwindow", "apikey", "secretkey"}
type SigningParameters = list[tuple[str, str | int]] | tuple[tuple[str, str | int], ...]


class AuthenticationMethod(StrEnum):
    HMAC_SHA256 = "HMAC_SHA256"
    ED25519 = "ED25519"
    RSA = "RSA"


class AuthenticationReason(StrEnum):
    INVALID_ENVIRONMENT = "INVALID_ENVIRONMENT"
    INVALID_CREDENTIALS = "INVALID_CREDENTIALS"
    UNSUPPORTED_METHOD = "UNSUPPORTED_METHOD"
    INVALID_PARAMETERS = "INVALID_PARAMETERS"
    INVALID_TIMESTAMP = "INVALID_TIMESTAMP"
    INVALID_RECV_WINDOW = "INVALID_RECV_WINDOW"


class AuthenticationError(ValueError):
    def __init__(self, reason: AuthenticationReason) -> None:
        self.reason = reason
        super().__init__(reason.value)


def _valid_text(value: object) -> bool:
    return (
        type(value) is str
        and bool(value.strip())
        and all(category(character) not in {"Cc", "Cs"} for character in value)
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class DemoCredentials:
    """Local HMAC credential container. The origin label does not establish issuer."""

    method: AuthenticationMethod
    api_key: str = field(default="", repr=False)
    secret: str = field(default="", repr=False)
    origin: str = DEMO_PRIVATE_ORIGIN

    def __post_init__(self) -> None:
        if type(self.origin) is not str or self.origin != DEMO_PRIVATE_ORIGIN:
            raise AuthenticationError(AuthenticationReason.INVALID_ENVIRONMENT)
        if self.method is not AuthenticationMethod.HMAC_SHA256:
            raise AuthenticationError(AuthenticationReason.UNSUPPORTED_METHOD)
        if not _valid_text(self.api_key) or not _valid_text(self.secret):
            raise AuthenticationError(AuthenticationReason.INVALID_CREDENTIALS)


@dataclass(frozen=True, slots=True)
class SignedRequestParameters:
    payload: str = field(repr=False)
    signature: str = field(repr=False)
    query_string: str = field(repr=False)


class RequestSigner(Protocol):
    def sign(
        self,
        parameters: SigningParameters,
        *,
        timestamp_ms: int,
        recv_window_ms: int = MAX_RECV_WINDOW_MS,
    ) -> SignedRequestParameters: ...


def _encode_payload(
    parameters: SigningParameters, timestamp_ms: int, recv_window_ms: int
) -> str:
    if type(parameters) not in (list, tuple):
        raise AuthenticationError(AuthenticationReason.INVALID_PARAMETERS)
    names = set(_RESERVED_NAMES)
    pairs: list[tuple[str, str | int]] = []
    for pair in parameters:
        if type(pair) is not tuple or len(pair) != 2:
            raise AuthenticationError(AuthenticationReason.INVALID_PARAMETERS)
        name, value = pair
        if type(name) is not str or not _PARAMETER_NAME.fullmatch(name):
            raise AuthenticationError(AuthenticationReason.INVALID_PARAMETERS)
        if name.lower() in names or not (type(value) is int or _valid_text(value)):
            raise AuthenticationError(AuthenticationReason.INVALID_PARAMETERS)
        names.add(name.lower())
        pairs.append((name, value))
    pairs.extend((("recvWindow", recv_window_ms), ("timestamp", timestamp_ms)))
    try:
        return urlencode(pairs, quote_via=quote, encoding="utf-8", errors="strict")
    except ValueError:
        pass
    raise AuthenticationError(AuthenticationReason.INVALID_PARAMETERS)


@dataclass(frozen=True, slots=True)
class HmacSha256Signer:
    """Compatibility signer. The caller provides the timestamp and owns the wire data."""

    credentials: DemoCredentials = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.credentials) is not DemoCredentials:
            raise AuthenticationError(AuthenticationReason.INVALID_CREDENTIALS)

    def sign(
        self,
        parameters: SigningParameters,
        *,
        timestamp_ms: int,
        recv_window_ms: int = MAX_RECV_WINDOW_MS,
    ) -> SignedRequestParameters:
        if type(timestamp_ms) is not int or not 0 < timestamp_ms <= 2**63 - 1:
            raise AuthenticationError(AuthenticationReason.INVALID_TIMESTAMP)
        if type(recv_window_ms) is not int or not 1 <= recv_window_ms <= MAX_RECV_WINDOW_MS:
            raise AuthenticationError(AuthenticationReason.INVALID_RECV_WINDOW)
        payload = _encode_payload(parameters, timestamp_ms, recv_window_ms)
        signature = hmac.new(
            self.credentials.secret.encode("utf-8"), payload.encode("ascii"), hashlib.sha256
        ).hexdigest()
        return SignedRequestParameters(payload, signature, f"{payload}&signature={signature}")
