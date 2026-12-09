"""Explicit, offline loading of local Binance Spot Demo HMAC credentials."""

from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path
from stat import S_ISREG

from .binance_auth import (
    DEMO_PRIVATE_ORIGIN,
    AuthenticationError,
    AuthenticationMethod,
    DemoCredentials,
)

_METHOD = "BINANCE_DEMO_AUTH_METHOD"
_KEY = "BINANCE_DEMO_API_KEY"
_SECRET = "BINANCE_DEMO_API_SECRET"
_FIELDS = frozenset({_METHOD, _KEY, _SECRET})
MAX_CREDENTIAL_FILE_BYTES = 16 * 1024


class CredentialLoadReason(StrEnum):
    INVALID_ORIGIN = "INVALID_ORIGIN"
    INVALID_SOURCE = "INVALID_SOURCE"
    SOURCE_NOT_FOUND = "SOURCE_NOT_FOUND"
    SOURCE_UNREADABLE = "SOURCE_UNREADABLE"
    SOURCE_TOO_LARGE = "SOURCE_TOO_LARGE"
    INVALID_ENCODING = "INVALID_ENCODING"
    INVALID_ASSIGNMENT = "INVALID_ASSIGNMENT"
    DUPLICATE_FIELD = "DUPLICATE_FIELD"
    UNEXPECTED_FIELD = "UNEXPECTED_FIELD"
    MISSING_FIELD = "MISSING_FIELD"
    INVALID_VALUE = "INVALID_VALUE"
    UNSUPPORTED_METHOD = "UNSUPPORTED_METHOD"


class CredentialLoadError(ValueError):
    def __init__(self, reason: CredentialLoadReason) -> None:
        self.reason = reason
        super().__init__(reason.value)


def _validate_origin(origin: str) -> None:
    if type(origin) is not str or origin != DEMO_PRIVATE_ORIGIN:
        raise CredentialLoadError(CredentialLoadReason.INVALID_ORIGIN)


def load_demo_credentials(
    source: Mapping[str, object], *, origin: str = DEMO_PRIVATE_ORIGIN,
) -> DemoCredentials:
    """Read only the caller-supplied mapping."""
    _validate_origin(origin)
    if not isinstance(source, Mapping):
        raise CredentialLoadError(CredentialLoadReason.INVALID_SOURCE)
    if any(type(name) is not str or name not in _FIELDS for name in source):
        raise CredentialLoadError(CredentialLoadReason.UNEXPECTED_FIELD)
    if not _FIELDS.issubset(source):
        raise CredentialLoadError(CredentialLoadReason.MISSING_FIELD)
    method = source[_METHOD]
    if type(method) is not str or not method.strip():
        raise CredentialLoadError(CredentialLoadReason.INVALID_VALUE)
    if method != AuthenticationMethod.HMAC_SHA256.value:
        raise CredentialLoadError(CredentialLoadReason.UNSUPPORTED_METHOD)
    api_key, secret = source[_KEY], source[_SECRET]
    if type(api_key) is not str or type(secret) is not str:
        raise CredentialLoadError(CredentialLoadReason.INVALID_VALUE)
    try:
        return DemoCredentials(
            method=AuthenticationMethod.HMAC_SHA256,
            api_key=api_key,
            secret=secret,
            origin=origin,
        )
    except AuthenticationError:
        pass
    raise CredentialLoadError(CredentialLoadReason.INVALID_VALUE)


def _read_source(path: Path) -> str:
    try:
        if not S_ISREG(path.stat().st_mode):
            raise CredentialLoadError(CredentialLoadReason.INVALID_SOURCE)
        with path.open("rb") as stream:
            data = stream.read(MAX_CREDENTIAL_FILE_BYTES + 1)
    except CredentialLoadError:
        raise
    except FileNotFoundError:
        reason = CredentialLoadReason.SOURCE_NOT_FOUND
    except (OSError, ValueError):
        reason = CredentialLoadReason.SOURCE_UNREADABLE
    else:
        if len(data) > MAX_CREDENTIAL_FILE_BYTES:
            raise CredentialLoadError(CredentialLoadReason.SOURCE_TOO_LARGE)
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            reason = CredentialLoadReason.INVALID_ENCODING
    raise CredentialLoadError(reason)


def load_demo_credentials_from_file(
    path: Path, *, origin: str = DEMO_PRIVATE_ORIGIN,
) -> DemoCredentials:
    """Read one explicitly selected regular local file with literal assignments."""
    _validate_origin(origin)
    if not isinstance(path, Path) or not path.is_absolute() or path.drive.startswith("\\\\"):
        raise CredentialLoadError(CredentialLoadReason.INVALID_SOURCE)

    fields: dict[str, str] = {}
    for line in _read_source(path).replace("\r\n", "\n").split("\n"):
        if "\r" in line:
            raise CredentialLoadError(CredentialLoadReason.INVALID_ASSIGNMENT)
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name, separator, value = line.partition("=")
        if not separator or not name or value.lstrip().startswith(("'", '"')):
            raise CredentialLoadError(CredentialLoadReason.INVALID_ASSIGNMENT)
        if name not in _FIELDS:
            raise CredentialLoadError(CredentialLoadReason.UNEXPECTED_FIELD)
        if name in fields:
            raise CredentialLoadError(CredentialLoadReason.DUPLICATE_FIELD)
        fields[name] = value
    return load_demo_credentials(fields, origin=origin)
