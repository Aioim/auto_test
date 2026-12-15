"""Host-owned process supervisor for V5 adapter execution.

The supervisor is intentionally tiny: it never imports project code, conftest
or pytest. Its only jobs are to own a process group, start the real child only
after the host grants ``GO``, kill that group when the host disappears, and
record the real child's exit status for crash recovery.

Control protocol:

* The host starts this script with a piped stdin and keeps the write end open
  for the child's entire lifetime.
* A run may provide ``--lease`` and ``--ready``. The supervisor acquires the
  lease first and writes the ready marker before waiting for ``GO``.
* ``GO\\n`` arrives after the host has installed the Job/process group and, for
  runs, after the run record exists.
* EOF on stdin or an existing ``--cancel`` marker terminates the whole group.
"""

import json
import os
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone


def _parse_args(argv):
    options = {
        "lease": None,
        "ready": None,
        "cancel": None,
        "exit_file": None,
    }
    index = 0
    while index < len(argv):
        value = argv[index]
        if value == "--":
            index += 1
            break
        names = {
            "--lease": "lease",
            "--ready": "ready",
            "--cancel": "cancel",
            "--exit-file": "exit_file",
        }
        key = names.get(value)
        if key is None or index + 1 >= len(argv):
            raise SystemExit("invalid supervisor arguments")
        options[key] = argv[index + 1]
        index += 2
    command = argv[index:]
    if not command:
        raise SystemExit("supervisor requires a command after --")
    if options["ready"] and not options["lease"]:
        raise SystemExit("--ready requires --lease")
    return options, command


def _acquire_lease(path):
    handle = open(path, "a+b")
    handle.seek(0, os.SEEK_END)
    if handle.tell() == 0:
        handle.write(b"\0")
        handle.flush()
    handle.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    return handle


def _write_json(path, payload):
    temporary = "%s.%s.tmp" % (path, os.getpid())
    try:
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
        os.replace(temporary, path)
    except OSError:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _terminate_tree(holder):
    if os.name == "nt":
        process = holder.get("process")
        if process is None:
            os._exit(2)
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        os._exit(1)
    try:
        os.killpg(os.getpgrp(), signal.SIGKILL)
    except OSError:
        os._exit(1)


def _watch_control(holder):
    try:
        while True:
            data = os.read(sys.stdin.fileno(), 1)
            if not data:
                _terminate_tree(holder)
                return
    except OSError:
        _terminate_tree(holder)


def _watch_cancel(path, holder):
    while True:
        if os.path.exists(path):
            _terminate_tree(holder)
            return
        time.sleep(0.1)


def main():
    options, command = _parse_args(sys.argv[1:])
    lease_handle = None
    if options["lease"]:
        try:
            lease_handle = _acquire_lease(options["lease"])
        except (OSError, ValueError) as error:
            print("pytest supervisor: unable to acquire lease: %s" % error, file=sys.stderr)
            return 3
    if options["ready"]:
        try:
            _write_json(
                options["ready"],
                {
                    "schemaVersion": 1,
                    "pid": os.getpid(),
                    "readyAt": datetime.now(timezone.utc).isoformat(),
                },
            )
        except OSError as error:
            print("pytest supervisor: unable to write ready marker: %s" % error, file=sys.stderr)
            return 4

    try:
        line = sys.stdin.buffer.readline()
    except OSError:
        line = b""
    if line.strip() != b"GO":
        return 5

    holder = {}
    threading.Thread(target=_watch_control, args=(holder,), daemon=True).start()
    if options["cancel"]:
        threading.Thread(
            target=_watch_cancel,
            args=(options["cancel"], holder),
            daemon=True,
        ).start()

    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            close_fds=True,
        )
    except OSError as error:
        print("pytest supervisor: unable to start child: %s" % error, file=sys.stderr)
        if options["exit_file"]:
            try:
                _write_json(
                    options["exit_file"],
                    {
                        "schemaVersion": 1,
                        "exitCode": 127,
                        "finishedAt": datetime.now(timezone.utc).isoformat(),
                        "finishedAtUnixMs": int(time.time() * 1000),
                        "error": str(error),
                    },
                )
            except OSError:
                pass
        return 127

    holder["process"] = process
    code = process.wait()
    if options["exit_file"]:
        try:
            _write_json(
                options["exit_file"],
                {
                    "schemaVersion": 1,
                    "exitCode": code,
                    "finishedAt": datetime.now(timezone.utc).isoformat(),
                    "finishedAtUnixMs": int(time.time() * 1000),
                },
            )
        except OSError as error:
            print(
                "pytest supervisor: unable to write exit marker: %s" % error,
                file=sys.stderr,
            )
    # Keep the lease handle alive until after the exit marker is durable.
    if lease_handle is not None:
        lease_handle.flush()
    return code if code >= 0 else 128 + (-code)


if __name__ == "__main__":
    raise SystemExit(main())
