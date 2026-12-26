#!/usr/bin/env python3
# cyan — azule-inspired iOS app modification tool

import argparse
import sys
from . import cli_checks, logic  # assumes logic.py is in cyan/


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="cyan",
        usage="cyan -i <input.app|ipa> [options]",
        description="cyan — an azule-inspired tool for modifying iOS apps",
        formatter_class=argparse.RawTextHelpFormatter,
    )

    # ─── Input / Output ───────────────────────────────────────────
    io = parser.add_argument_group("Input / Output")
    io.add_argument("-i", "--input", required=True, metavar="INPUT", help="App to modify (.app or .ipa)")
    io.add_argument("-o", "--output", metavar="OUTPUT", help="Output IPA (defaults to overwriting input)")
    io.add_argument("-z", "--cyan", nargs="+", metavar="FILE", help=".cyan configuration file(s)")

    # ─── Injection & Modification ────────────────────────────────
    inject = parser.add_argument_group("Injection & Modification")
    inject.add_argument("-f", "--file", nargs="+", metavar="FILE", help="Tweaks or items to inject")
    inject.add_argument("-n", "--name", metavar="NAME", help="Change app name")
    inject.add_argument("-V", "--app-version", dest="version", metavar="VERSION", help="Change app version")
    inject.add_argument("-b", "--bundle-id", metavar="BUNDLE_ID", help="Change bundle identifier")
    inject.add_argument("-m", "--min-os", metavar="VERSION", help="Change minimum OS version")
    inject.add_argument("-k", "--icon", metavar="ICON", help="Replace app icon")
    inject.add_argument("-l", "--plist", metavar="PLIST", help="Merge Info.plist")
    inject.add_argument("-x", "--entitlements", metavar="FILE", help="Replace main binary entitlements")

    # ─── Feature Toggles ─────────────────────────────────────────
    features = parser.add_argument_group("Feature Toggles")
    features.add_argument("-r", "--enable-promotion", action="store_true", help="Enable ProMotion (120Hz)")
    features.add_argument("-u", "--remove-supported-devices", action="store_true", help="Remove UISupportedDevices")
    features.add_argument("-w", "--no-watch", action="store_true", help="Remove Watch apps")
    features.add_argument("-d", "--enable-documents", action="store_true", help="Enable document support")
    features.add_argument("-s", "--fakesign", action="store_true", help="Fakesign binaries (AppSync/TrollStore)")
    features.add_argument("-q", "--thin", action="store_true", help="Thin binaries to arm64")
    features.add_argument("-e", "--remove-extensions", action="store_true", help="Remove all app extensions")
    features.add_argument("-g", "--remove-encrypted", action="store_true", help="Only remove encrypted extensions")
    features.add_argument("-a", "--inject-all", action="store_true", help="Inject into all app extensions")

    # ─── Behavior ────────────────────────────────────────────────
    behavior = parser.add_argument_group("Behavior")
    behavior.add_argument("-p", "--inject-to-path", action="store_true", help="Inject into @executable_path instead of Frameworks")
    behavior.add_argument("-c", "--compress", type=int, choices=range(10), default=6, metavar="LEVEL", help="IPA compression level (0–9, default: 6)")
    behavior.add_argument("--ignore-encrypted", action="store_true", help="Skip main binary encryption check")
    behavior.add_argument("--overwrite", action="store_true", help="Overwrite output without confirmation")

    # ─── Metadata ────────────────────────────────────────────────
    parser.add_argument("--version", action="version", version="cyan v1.4.6")

    # ─── Dispatch ────────────────────────────────────────────────
    cli_checks.check_for_repeats(parser)
    logic.main(parser)
    return 0


# Required by pipx/entry_points
if __name__ == "__main__":
    sys.exit(main())