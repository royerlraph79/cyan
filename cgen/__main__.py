#!/usr/bin/env python3
# cyan-cfg — .cyan configuration generator for cyan

import os
import sys
import json
import tempfile
import zipfile
import argparse

from cyan.cli_checks import check_for_repeats
from cyan.colors import WARN, ERR, STEP, PROMPT, val
from cyan.tbhutils import _discard, _output_mode


def main() -> None:
    if sys.platform == "win32":
        sys.exit(f"{ERR} Windows is not supported")

    parser = argparse.ArgumentParser(
        prog="cyan-cfg",
        usage="cyan-cfg -o <output.cyan> [options]",
        description="cyan-cfg — generate .cyan configuration files for cyan",
    )

    # ─── Input / Output ─────────────────────────────────────────────
    io = parser.add_argument_group("Input / Output")

    io.add_argument(
        "-o", "--output",
        dest="output",
        required=True,
        metavar="OUTPUT",
        help="Output .cyan file",
    )

    # ─── Injection & Modification ──────────────────────────────────
    inject = parser.add_argument_group("Injection & Modification")

    inject.add_argument("-f", "--file", nargs="+", metavar="FILE", help="Tweaks or items to inject")
    inject.add_argument("-n", "--name", metavar="NAME", help="Change app name")
    inject.add_argument("-V", "--app-version", dest="version", metavar="VERSION", help="Change app version")
    inject.add_argument("-b", "--bundle-id", dest="bundle_id", metavar="BUNDLE_ID", help="Change bundle identifier")
    inject.add_argument("-m", "--min-os", dest="min_os", metavar="VERSION", help="Change minimum OS version")
    inject.add_argument("-k", "--icon", metavar="ICON", help="Replace app icon")
    inject.add_argument("-l", "--plist", metavar="PLIST", help="Merge Info.plist")
    inject.add_argument("-x", "--entitlements", metavar="FILE", help="Modify main binary entitlements")

    # ─── Feature Toggles ───────────────────────────────────────────
    features = parser.add_argument_group("Feature Toggles")

    features.add_argument("-r", "--enable-promotion", action="store_true", help="Enable ProMotion (120Hz)")
    features.add_argument("-u", "--remove-supported-devices", action="store_true", help="Remove UISupportedDevices")
    features.add_argument("-w", "--no-watch", action="store_true", help="Remove Watch apps")
    features.add_argument("-d", "--enable-documents", action="store_true", help="Enable document support")
    features.add_argument("-s", "--fakesign", action="store_true", help="Fakesign binaries (AppSync/TrollStore)")
    features.add_argument("-q", "--thin", action="store_true", help="Thin binaries to arm64")
    features.add_argument("-e", "--remove-extensions", action="store_true", help="Remove all app extensions")
    features.add_argument("-g", "--remove-encrypted", action="store_true", help="Only remove encrypted extensions")
    features.add_argument("-p", "--inject-to-path", action="store_true", help="Inject into @executable_path instead of Frameworks")
    features.add_argument("-a", "--inject-all", action="store_true", help="Inject into all app extensions")

    check_for_repeats(parser)
    generate_cyan_file(parser)


def generate_cyan_file(parser: argparse.ArgumentParser) -> None:
    args = parser.parse_args()
    output = args.output

    # ─── Validate inputs ──────────────────────────────────────────
    if args.min_os and any(c not in "0123456789." for c in args.min_os):
        parser.error(f"Invalid minimum OS version: {args.min_os}")

    for path, label in (
        (args.icon, "icon"),
        (args.plist, "plist"),
        (args.entitlements, "entitlements"),
    ):
        if path and not os.path.isfile(path):
            parser.error(f"{label} file does not exist: {path}")

    if args.file:
        missing = [f for f in args.file if not os.path.exists(f)]
        if missing:
            parser.error(f"Missing file(s): {', '.join(missing)}")

        seen: dict[str, str] = {}
        for f in args.file:
            name, real = os.path.basename(f.rstrip("/")), os.path.realpath(f)
            if seen.setdefault(name, real) != real:
                parser.error(f'Two items are named "{name}"; only one of them could be injected')

    if not output.endswith(".cyan"):
        print(f"{STEP} Appended {val('.cyan')} extension to output")
        output += ".cyan"

    if os.path.isfile(output):
        try:
            choice = input(f"{PROMPT} {val(output)} already exists. Overwrite? [Y/n] ").strip().lower()
        except KeyboardInterrupt:
            sys.exit(f"\n{WARN} Cancelled")
        except EOFError:
            sys.exit(f"\n{ERR} {val(output)} already exists, and there is no terminal to ask in. Remove it first.")

        if choice not in ("y", "yes", ""):
            sys.exit(f"{WARN} Aborted")

    # ─── Generate config.json ─────────────────────────────────────
    config = {
        k: v for k, v in vars(args).items()
        if v and k not in ("output", "file", "icon", "plist", "entitlements")
    }

    for key in ("file", "icon", "plist", "entitlements"):
        if getattr(args, key):
            config[key] = True

    print(f"{STEP} Generating {val('.cyan')}...")

    # Build beside the destination, then move into place, so a failure can't
    # destroy an existing file. Files dated before 1980 are stored as 1980.
    output = os.path.realpath(output)
    mode = _output_mode(output)
    handle, staging = tempfile.mkstemp(dir=os.path.dirname(output), prefix=".cyan-", suffix=".cyan")
    os.close(handle)

    try:
        with zipfile.ZipFile(
            staging, "w", zipfile.ZIP_DEFLATED, compresslevel=1, strict_timestamps=False
        ) as zf:
            with zf.open("config.json", "w") as f:
                f.write(json.dumps(config).encode())

            if args.file:
                for item in args.file:
                    if os.path.isfile(item):
                        zf.write(item, f"inject/{os.path.basename(item)}")
                    else:
                        root = item.rstrip("/")
                        for dp, _, files in os.walk(root):
                            for name in files:
                                full = os.path.join(dp, name)
                                rel = os.path.relpath(full, os.path.dirname(root))
                                zf.write(full, f"inject/{rel}")

            if args.icon:
                zf.write(args.icon, "icon.idk")
            if args.plist:
                zf.write(args.plist, "merge.plist")
            if args.entitlements:
                zf.write(args.entitlements, "new.entitlements")

        os.chmod(staging, mode)
        os.replace(staging, output)

    except BaseException:
        _discard(staging)
        raise


if __name__ == "__main__":
    main()