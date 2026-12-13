"""Run one interpreter probe while a thread keeps stdin open (regression helper).

Started by ``test_python_runtime.test_probe_does_not_inherit_the_protocol_stdin``
with ``stdin=PIPE`` and no data written: this is the same situation as the
sidecar, whose stdin is the long-lived NDJSON pipe. If the probe inherits that
handle, it can wait until its timeout; the test asserts a fast ``ok`` line.
"""

from __future__ import annotations

import sys
import threading
import time


def _reader() -> None:
    while sys.stdin.readline():
        pass


def main() -> int:
    threading.Thread(target=_reader, daemon=True).start()
    time.sleep(0.2)

    from autotest_core.engines.toolchain import probe_python

    started = time.monotonic()
    result = probe_python(sys.executable)
    elapsed = time.monotonic() - started
    print(
        ("ok" if result.get("ok") else "fail"),
        round(elapsed, 2),
        result.get("version"),
        flush=True,
    )
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
