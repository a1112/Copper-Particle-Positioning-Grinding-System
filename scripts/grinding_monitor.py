"""Consume the local v1 grinding monitor with only the Python standard library."""

from __future__ import annotations

import argparse
import ipaddress
import json
import math
import os
import sys
import time
from contextlib import closing
from http.client import HTTPConnection, HTTPException
from urllib.parse import urlsplit


def _local_instance(value: str) -> tuple[str, int]:
    url = urlsplit(value)
    if (
        url.scheme != "http"
        or not url.hostname
        or url.username is not None
        or url.path not in ("", "/")
        or url.query
        or url.fragment
        or not ipaddress.ip_address(url.hostname).is_loopback
    ):
        raise ValueError("Use a loopback HTTP base URL such as http://127.0.0.1:16310.")
    return url.hostname, url.port if url.port is not None else 80


def _read(connection: HTTPConnection, path: str, token: str) -> dict:
    connection.request(
        "GET",
        "/api/interop/v1/grinding" + path,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    response = connection.getresponse()
    payload = json.loads(response.read())
    if response.status != 200:
        raise RuntimeError(f"HTTP {response.status}: {payload.get('detail', payload)}")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:16310")
    parser.add_argument("--record-id", required=True, type=int, help="Archived result record ID")
    parser.add_argument("--watch", type=float, metavar="SECONDS", help="Poll at this interval")
    args = parser.parse_args()
    if not 1 <= args.record_id <= 2**63 - 1:
        parser.error("--record-id must be a positive 64-bit record ID")
    if args.watch is not None and (not math.isfinite(args.watch) or args.watch <= 0):
        parser.error("--watch must be a finite positive number")
    token = os.getenv("COPPER_MONITOR_READ_TOKEN")
    if not token:
        parser.error("COPPER_MONITOR_READ_TOKEN is required")
    try:
        host, port = _local_instance(args.base_url)
    except ValueError as exc:
        parser.error(str(exc))

    try:
        with closing(HTTPConnection(host, port, timeout=5)) as connection:
            while True:
                status = _read(connection, "/status", token)
                result = _read(connection, f"/results/{args.record_id}", token)
                print(json.dumps({"status": status, "result": result}), flush=True)
                if args.watch is None:
                    return 0
                time.sleep(args.watch)
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, RuntimeError, HTTPException) as exc:
        print(f"Grinding monitor: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
