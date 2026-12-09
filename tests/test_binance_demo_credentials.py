import logging
import os
import runpy
import socket
from pathlib import Path
from types import MappingProxyType

import pytest

from trading_bot import __main__ as cli
from trading_bot.providers import binance_demo_credentials as loader
from trading_bot.providers.binance_auth import (
    DEMO_PRIVATE_ORIGIN,
    AuthenticationMethod,
    DemoCredentials,
    HmacSha256Signer,
)
from trading_bot.providers.binance_demo_credentials import (
    MAX_CREDENTIAL_FILE_BYTES,
    CredentialLoadError,
    CredentialLoadReason as Reason,
    load_demo_credentials,
    load_demo_credentials_from_file,
)
from trading_bot.providers.binance_public import BinancePublicClient, PublicEnvironment

METHOD, KEY, SECRET = (
    "BINANCE_DEMO_AUTH_METHOD", "BINANCE_DEMO_API_KEY", "BINANCE_DEMO_API_SECRET",
)
VALUES = {METHOD: "HMAC_SHA256", KEY: "synthetic-key", SECRET: " synthetic-secret "}


def assignments(values=VALUES):
    return "\r\n".join(f"{name}={value}" for name, value in values.items())


@pytest.fixture(autouse=True)
def forbid_network_and_ambient_credentials(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected network or ambient credential access")

    original_getitem = type(os.environ).__getitem__

    def guarded_getitem(mapping, name):
        if name in VALUES or name == "BINANCE_DEMO_PRIVATE_KEY_PATH":
            forbidden()
        return original_getitem(mapping, name)

    monkeypatch.setattr(type(os.environ), "__getitem__", guarded_getitem)
    for name in ("socket", "getaddrinfo", "create_connection"):
        monkeypatch.setattr(socket, name, forbidden)


def test_explicit_mapping_and_signer():
    result = load_demo_credentials(MappingProxyType(VALUES))
    assert type(result) is DemoCredentials
    assert result.method is AuthenticationMethod.HMAC_SHA256
    assert result.origin == DEMO_PRIVATE_ORIGIN
    assert result.api_key == VALUES[KEY]
    assert result.secret == VALUES[SECRET]
    signed = HmacSha256Signer(result).sign((), timestamp_ms=1499827319559)
    expected = HmacSha256Signer(DemoCredentials(
        method=AuthenticationMethod.HMAC_SHA256, api_key=VALUES[KEY], secret=VALUES[SECRET],
    )).sign((), timestamp_ms=1499827319559)
    assert signed == expected


def test_explicit_file_preserves_literal_values(tmp_path):
    path = tmp_path / "synthetic.env"
    values = VALUES | {SECRET: "  synthetic-é=$(literal) # literal  "}
    path.write_bytes(("  # synthetic\r\n\r\n" + assignments(values)).encode("utf-8"))
    assert load_demo_credentials_from_file(path) == load_demo_credentials(values)


@pytest.mark.parametrize("name", [METHOD, KEY, SECRET])
def test_missing_mapping_field(name):
    values = {field: value for field, value in VALUES.items() if field != name}
    with pytest.raises(CredentialLoadError) as error:
        load_demo_credentials(values)
    assert error.value.reason is Reason.MISSING_FIELD


@pytest.mark.parametrize(("changes", "reason"), [
    ({METHOD: ""}, Reason.INVALID_VALUE),
    ({METHOD: 1}, Reason.INVALID_VALUE),
    ({METHOD: "ED25519"}, Reason.UNSUPPORTED_METHOD),
    ({METHOD: "RSA"}, Reason.UNSUPPORTED_METHOD),
    ({METHOD: "HMAC_SHA256 "}, Reason.UNSUPPORTED_METHOD),
    ({KEY: ""}, Reason.INVALID_VALUE),
    ({KEY: " \t "}, Reason.INVALID_VALUE),
    ({KEY: "synthetic\r\nkey"}, Reason.INVALID_VALUE),
    ({KEY: b"synthetic"}, Reason.INVALID_VALUE),
    ({SECRET: ""}, Reason.INVALID_VALUE),
    ({SECRET: None}, Reason.INVALID_VALUE),
    ({SECRET: "synthetic\x00"}, Reason.INVALID_VALUE),
    ({SECRET: "synthetic\ud800"}, Reason.INVALID_VALUE),
    ({"BINANCE_DEMO_PRIVATE_KEY_PATH": ""}, Reason.UNEXPECTED_FIELD),
    ({"BINANCE_DEMO_ORIGIN": "https://api.binance.com"}, Reason.UNEXPECTED_FIELD),
    ({1: ""}, Reason.UNEXPECTED_FIELD),
])
def test_invalid_mapping_values(changes, reason):
    with pytest.raises(CredentialLoadError) as error:
        load_demo_credentials(VALUES | changes)
    assert error.value.reason is reason


@pytest.mark.parametrize("origin", ["https://api.binance.com", DEMO_PRIVATE_ORIGIN + "/", None])
def test_origin_rejected_before_read(monkeypatch, origin):
    def forbidden(*args, **kwargs):
        pytest.fail("source read with invalid origin")

    monkeypatch.setattr(Path, "stat", forbidden)
    with pytest.raises(CredentialLoadError) as error:
        load_demo_credentials(VALUES, origin=origin)
    assert error.value.reason is Reason.INVALID_ORIGIN
    with pytest.raises(CredentialLoadError) as error:
        load_demo_credentials_from_file(Path.cwd() / "synthetic.env", origin=origin)
    assert error.value.reason is Reason.INVALID_ORIGIN


@pytest.mark.parametrize(("content", "reason"), [
    (b"\xff", Reason.INVALID_ENCODING),
    (b"broken syntax", Reason.INVALID_ASSIGNMENT),
    (b"=value", Reason.INVALID_ASSIGNMENT),
    (b"BINANCE_DEMO_API_KEY=\"example\"", Reason.INVALID_ASSIGNMENT),
    (b"BINANCE_DEMO_API_KEY=value\rvalue", Reason.INVALID_ASSIGNMENT),
    (b"export BINANCE_DEMO_API_KEY=value", Reason.UNEXPECTED_FIELD),
    (b"BINANCE_DEMO_PRIVATE_KEY_PATH=", Reason.UNEXPECTED_FIELD),
    (b"BINANCE_DEMO_API_KEY=a\nBINANCE_DEMO_API_KEY=b", Reason.DUPLICATE_FIELD),
    (b"#" * (MAX_CREDENTIAL_FILE_BYTES + 1), Reason.SOURCE_TOO_LARGE),
])
def test_invalid_file(tmp_path, content, reason):
    path = tmp_path / "synthetic.env"
    path.write_bytes(content)
    with pytest.raises(CredentialLoadError) as error:
        load_demo_credentials_from_file(path)
    assert error.value.reason is reason


def test_no_fallback_or_environment_merge(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text(assignments(), encoding="utf-8")
    child = tmp_path / "child"
    child.mkdir()
    monkeypatch.chdir(child)
    with pytest.raises(CredentialLoadError) as error:
        load_demo_credentials_from_file(child / ".env")
    assert error.value.reason is Reason.SOURCE_NOT_FOUND
    partial = child / "partial.env"
    partial.write_text(f"{METHOD}=HMAC_SHA256", encoding="utf-8")
    with pytest.raises(CredentialLoadError) as error:
        load_demo_credentials_from_file(partial)
    assert error.value.reason is Reason.MISSING_FIELD


def test_reject_invalid_source_types(tmp_path):
    for path in (Path(".env"), tmp_path, str(tmp_path)):
        with pytest.raises(CredentialLoadError) as error:
            load_demo_credentials_from_file(path)
        assert error.value.reason is Reason.INVALID_SOURCE
    with pytest.raises(CredentialLoadError) as error:
        load_demo_credentials(None)
    assert error.value.reason is Reason.INVALID_SOURCE


def test_diagnostics_exclude_values_and_paths(tmp_path, caplog):
    path = tmp_path / "synthetic-sensitive-file.env"
    path.write_bytes(b"\xff" + VALUES[SECRET].encode())
    result = load_demo_credentials(VALUES)
    with pytest.raises(CredentialLoadError) as decode_error:
        load_demo_credentials_from_file(path)
    with pytest.raises(CredentialLoadError) as value_error:
        load_demo_credentials(VALUES | {SECRET: VALUES[SECRET] + "\x00"})
    errors = (decode_error.value, value_error.value)
    for error in errors:
        assert error.__cause__ is None
        assert error.__context__ is None
    assert not caplog.records
    with caplog.at_level(logging.INFO):
        logging.getLogger(__name__).info("%r %s %r %s", result, result, *errors)
    for sensitive in (VALUES[KEY], VALUES[SECRET], path.name):
        assert sensitive not in caplog.text, "sensitive data in diagnostics"


def test_no_implicit_file_access_on_import_public_init_or_check_config(monkeypatch):
    original_open = Path.open

    def config_only(path, *args, **kwargs):
        if path != Path("config/settings.toml"):
            pytest.fail("unexpected file access")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", config_only)
    runpy.run_path(loader.__file__, run_name="trading_bot.providers.loader_probe")
    client = BinancePublicClient(PublicEnvironment.DEMO_PUBLIC)
    assert client.environment is PublicEnvironment.DEMO_PUBLIC
    monkeypatch.setattr("sys.argv", ["trading_bot", "check-config"])
    assert cli.main() == 0
