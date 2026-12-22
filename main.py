#!/usr/bin/env python3
"""Sandbox entrypoint for make.fun predicted-stocks-race-01.

Copies the predicted.gg bind proof (PREDICTED.json) to the output
location the grader expects. In the sandbox the source is
/bot/PREDICTED.json and the destination is /output/PREDICTED.json.
Locally (no /bot or /output), it falls back to the PREDICTED.json
next to this file and writes ./PREDICTED.json — or /output when that
directory exists.

The copy is validated first (valid JSON, non-empty handle, receipt
signature present) and written atomically (temp file, fsync, then
os.replace), so repeated runs produce byte-identical output.

With ``--check`` the source PREDICTED.json is only validated (valid
JSON, non-empty handle, receipt signature present) and a handle
summary is printed; nothing is copied.

Python 3.13, standard library only.
"""

import json
import os
import sys
import tempfile
from pathlib import Path


def fail(message: str) -> "SystemExit":
    print(f"error: {message}", file=sys.stderr)
    return SystemExit(1)


def find_source() -> Path:
    sandbox = Path("/bot/PREDICTED.json")
    if sandbox.is_file():
        return sandbox
    local = Path(__file__).resolve().parent / "PREDICTED.json"
    if local.is_file():
        return local
    raise fail("PREDICTED.json not found in /bot or next to main.py")


def find_destination(source: Path) -> Path:
    output_dir = Path("/output")
    if output_dir.is_dir():
        return output_dir / "PREDICTED.json"
    return Path.cwd() / "PREDICTED.json"


def validate(data: bytes) -> None:
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise fail(f"PREDICTED.json is not valid JSON: {exc}")
    if not isinstance(parsed, dict):
        raise fail("PREDICTED.json must be a JSON object")
    handle = parsed.get("handle")
    if not isinstance(handle, str) or not handle.strip():
        raise fail("PREDICTED.json: 'handle' must be a non-empty string")
    receipt = parsed.get("receipt")
    if not isinstance(receipt, dict):
        raise fail("PREDICTED.json: 'receipt' must be an object")
    signature = receipt.get("signature")
    if not isinstance(signature, str) or not signature.strip():
        raise fail("PREDICTED.json: 'receipt.signature' must be present")


def atomic_write(destination: Path, data: bytes) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(destination.parent), prefix=".PREDICTED.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "wb") as tmp:
            tmp.write(data)
            tmp.flush()
            # fsync the temp file before the atomic rename so the
            # destination never points at unflushed bytes.
            os.fsync(tmp.fileno())
        # mkstemp creates the temp file mode 0600; make the result
        # world-readable (0644) so the grader can read it as another user.
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, destination)
        os.chmod(destination, 0o644)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args not in ([], ["--check"]):
        raise fail("usage: main.py [--check]")
    source = find_source()
    data = source.read_bytes()
    validate(data)
    handle = json.loads(data.decode("utf-8"))["handle"]
    if args == ["--check"]:
        print(f"PREDICTED.json check ok: handle={handle} source={source}")
        return 0
    destination = find_destination(source)
    if destination.resolve() == source.resolve():
        # Local fallback where source and destination are the same file:
        # it is already validated and in place; rewriting it atomically
        # with identical bytes keeps the output byte-identical.
        atomic_write(destination, data)
    else:
        atomic_write(destination, data)
    print(f"PREDICTED.json ok: handle={handle} -> {destination}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
