"""Run one explicit, read-only Binance public smoke and emit JSON evidence."""

import argparse
import json
import ssl
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from . import binance_public as api

_ENVIRONMENTS = {
    "production-public": "PRODUCTION_PUBLIC",
    "demo-public": "DEMO_PUBLIC",
}
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_EARLIEST_MS = 1_577_836_800_000  # 2020-01-01 UTC
_LATEST_MS = 4_102_444_800_000  # 2100-01-01 UTC, exclusive
_STOP_ALL = 3


class _TLSError(Exception):
    """Carry a safe TLS failure signal past the client's OSError mapping."""


def _transport(**request):
    try:
        return api._https_transport(**request)
    except ssl.SSLError:
        raise _TLSError from None


def _utc(milliseconds):
    return (_EPOCH + timedelta(milliseconds=milliseconds)).isoformat()


def _wall_clock_evidence(before_ms, after_ms, rtt_ms):
    wall_elapsed = after_ms - before_ms
    return {
        "local_before_ms": before_ms,
        "local_after_ms": after_ms,
        "midpoint_ms": (before_ms + after_ms) / 2,
        "wall_clock_discontinuity": wall_elapsed < 0 or abs(wall_elapsed - rtt_ms) > 100,
    }


def _timestamp_evidence(server_time, before_ms, after_ms, rtt_ms):
    evidence = _wall_clock_evidence(before_ms, after_ms, rtt_ms)
    if type(server_time) is not int or server_time <= 0:
        return evidence | {"timestamp_plausible": False, "reason": "invalid_schema"}
    evidence["server_time_ms_raw"] = server_time
    if not _EARLIEST_MS <= server_time < _LATEST_MS:
        return evidence | {"timestamp_plausible": False, "reason": "timestamp_unit_mismatch"}
    offset = server_time - evidence["midpoint_ms"]
    diagnostic = "normal"
    if abs(offset) > 5000:
        diagnostic = "clock_verification_required"
    elif abs(offset) > 1000:
        diagnostic = "warning"
    return evidence | {
        "timestamp_plausible": True,
        "server_utc": _utc(server_time),
        "estimated_offset_ms": offset,
        "offset_diagnostic": diagnostic,
    }


def _error_evidence(error):
    status = error.status
    reason = error.reason.value
    if status == 403:
        reason = "http_403"
    elif status == 451:
        reason = "http_451"
    elif status is not None and 300 <= status < 400:
        reason = "unexpected_destination"
    stop_all = status in (418, 429) or reason in {
        "ip_ban", "rate_limit", "unexpected_destination", "invalid_endpoint",
        "invalid_environment",
    }
    if reason == "invalid_http_response" and status is None:
        # The client cannot expose a status when HTTP framing fails.
        stop_all = True
    return {
        "http_status": status,
        "http_status_source": "observed" if status is not None else None,
        "reason": reason,
        "binance_code": error.binance_code,
        "retry_after": error.retry_after,
        "weight_headers": error.weight_headers,
        "schema": "fail" if reason in {"invalid_schema", "invalid_json"} else "unverified",
    }, stop_all


def _check(endpoint, operation, live, *, wall_ns, monotonic_ns):
    evidence = {"endpoint": endpoint, "method": "GET", "attempt_count": 0}
    if not live:
        return evidence | {"result": "skipped", "reason": "live_flag_required"}, 0

    before = wall_ns() / 1_000_000
    start = monotonic_ns()
    error_details = None
    stop_all = False
    try:
        value = operation()
    except api.PublicAPIError as error:
        error_details, stop_all = _error_evidence(error)
    except _TLSError:
        error_details = {"reason": "tls_failure", "schema": "unverified"}
        stop_all = True
    end = monotonic_ns()
    after = wall_ns() / 1_000_000
    rtt = (end - start) / 1_000_000
    evidence.update(
        attempt_count=1, start_utc=_utc(before), end_utc=_utc(after), rtt_ms=rtt
    )
    if error_details is not None:
        if endpoint == api._TIME:
            evidence.update(_wall_clock_evidence(before, after, rtt))
        return evidence | error_details | {"result": "fail"}, _STOP_ALL if stop_all else 1

    evidence.update(http_status=200, http_status_source="inferred_client_contract", schema="pass")
    if endpoint == api._TIME:
        evidence.update(_timestamp_evidence(value, before, after, rtt))
        if not evidence["timestamp_plausible"]:
            if evidence["reason"] == "invalid_schema":
                evidence["schema"] = "fail"
            return evidence | {"result": "fail"}, 1
    return evidence | {"result": "pass"}, 0


def main(argv=None, *, wall_ns=time.time_ns, monotonic_ns=time.monotonic_ns):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--environment", choices=_ENVIRONMENTS, required=True)
    parser.add_argument("--live", action="store_true", help="Enable outbound HTTPS requests")
    parser.add_argument("--timeout", type=float, default=5.0, help="Socket timeout in (0, 30] s")
    args = parser.parse_args(argv)
    if not 0 < args.timeout <= 30:
        parser.error("--timeout must be in (0, 30] seconds")

    environment = api.PublicEnvironment(_ENVIRONMENTS[args.environment])
    hostname = urlsplit(api._ORIGINS[environment]).hostname
    summary = {"environment": environment, "hostname": hostname, "live": args.live}
    client = api.BinancePublicClient(environment, timeout=args.timeout, transport=_transport)
    checks = []
    exit_code = 0
    for endpoint, operation in ((api._PING, client.ping), (api._TIME, client.get_server_time)):
        if exit_code:
            evidence = {
                "endpoint": endpoint, "method": "GET", "attempt_count": 0,
                "result": "skipped", "reason": "previous_check_failed",
            }
        else:
            evidence, exit_code = _check(
                endpoint, operation, args.live, wall_ns=wall_ns, monotonic_ns=monotonic_ns
            )
        checks.append(summary | evidence)

    print(json.dumps(summary | {"checks": checks, "stop_all": exit_code == _STOP_ALL}))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
