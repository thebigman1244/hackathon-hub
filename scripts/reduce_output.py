"""Opt in to RTK for a successful, human-readable stdout preview. Stderr passes through."""

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile


def preview(raw):
    if not (4096 <= len(raw) <= 4_000_000) or not sys.stdout.isatty():
        return raw
    try:
        text = raw.decode()
        if (
            "\0" in text
            or text.lstrip().startswith(("{", "[", "<"))
            or re.search(
                r"error|warn|failure|failed|traceback|exception|:\d+|^\s*[\[{]", text, re.M | re.I
            )
        ):
            return raw
        with tempfile.TemporaryDirectory() as home:
            env = dict(HOME=home, PATH=os.defpath, RTK_NO_TELEMETRY="1")
            binary = shutil.which("rtk")
            if not binary:
                return raw
            output = subprocess.run(
                [os.path.abspath(binary), "read", "-", "--level", "minimal"],
                input=raw,
                capture_output=True,
                timeout=10,
                env=env,
                cwd=home,
                check=True,
            )
            if output.stdout and len(output.stdout) < len(raw) and not output.stderr:
                return output.stdout
    except (UnicodeError, OSError, subprocess.SubprocessError):
        pass
    return raw


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", nargs=argparse.REMAINDER)
    args = cli.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        cli.error("Supply -- followed by a trusted command")
    with tempfile.NamedTemporaryFile(prefix="hub-stdout-", delete=False) as original:
        print(f"Original stdout saved privately in {original.name}", file=sys.stderr)
        try:
            result = subprocess.run(command, stdout=original)
        except FileNotFoundError:
            print("Command unavailable", file=sys.stderr)
            return 127
        except PermissionError:
            print("Command cannot be executed", file=sys.stderr)
            return 126
        original.seek(0)
        if result.returncode or os.fstat(original.fileno()).st_size > 4_000_000:
            shutil.copyfileobj(original, sys.stdout.buffer)
        else:
            sys.stdout.buffer.write(preview(original.read()))
    return result.returncode if result.returncode >= 0 else 128 - result.returncode


if __name__ == "__main__":
    sys.exit(main())
