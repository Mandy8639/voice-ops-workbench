"""Offline harness for the E1 proof: runs the reliability eval
runner with all network access blocked at the socket layer.

Every blocked connection/DNS attempt is appended to the file named
by RELIABILITY_NET_LOG (if set), so the caller can count attempted
external calls — the E1 pass criterion is zero attempts AND
byte-identical results. Used by eval/run_reliability_eval.py (E1)
and by scripts/run_offline_eval.sh.

Usage: python scripts/offline_harness.py --out <results-path>
"""

from __future__ import annotations

import os
import pathlib
import runpy
import socket
import sys

ROOT = pathlib.Path(__file__).parent.parent
LOG = os.environ.get("RELIABILITY_NET_LOG")


def _record(what: str) -> None:
    if LOG:
        with open(LOG, "a") as fh:
            fh.write(what + "\n")


class BlockedSocket(socket.socket):
    def connect(self, *a, **k):
        _record("connect")
        raise OSError("network disabled by offline harness")

    def connect_ex(self, *a, **k):
        _record("connect_ex")
        raise OSError("network disabled by offline harness")


def main() -> int:
    out = sys.argv[sys.argv.index("--out") + 1]
    socket.socket = BlockedSocket  # type: ignore[misc]

    def blocked_create_connection(*a, **k):
        _record("create_connection")
        raise OSError("network disabled by offline harness")

    def blocked_getaddrinfo(*a, **k):
        _record("getaddrinfo")
        raise OSError("network disabled by offline harness")

    socket.create_connection = blocked_create_connection
    socket.getaddrinfo = blocked_getaddrinfo
    os.environ["RELIABILITY_OFFLINE"] = "1"
    sys.argv = [str(ROOT / "eval" / "run_reliability_eval.py"),
                "--out", out]
    try:
        runpy.run_path(sys.argv[0], run_name="__main__")
    except SystemExit as exc:
        return int(exc.code or 0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
