import os
import sys
import json
import stat
import shutil
import zipfile
import platform
import subprocess
import tempfile
from uuid import uuid4
from glob import glob, iglob
from argparse import Namespace
from typing import Optional, Any
from plistlib import load as pload
from cyan.colors import OK, WARN, ERR, STEP, PROMPT, val

HAS_ZIP = shutil.which("zip") is not None
HAS_UNZIP = shutil.which("unzip") is not None


def _validate_output(output: str) -> Optional[str]:
    """
    Check that the output path is somewhere cyan can actually write.

    A missing output file is normal and not an error — it is created at the
    end of the run. What has to hold is that its parent directory is a
    writable directory (or absent, in which case it gets created).
    """
    parent = os.path.dirname(os.path.abspath(output))

    if not os.path.exists(parent):
        return None

    if not os.path.isdir(parent):
        return f"output directory {parent} is not a directory"

    if not os.access(parent, os.W_OK):
        return f"output directory {parent} is not writable"

    return None


def validate_inputs(args: Namespace) -> Optional[str]:
    args.file = getattr(args, "file", None)
    args.input = getattr(args, "input", None)
    args.output = getattr(args, "output", None)
    args.overwrite = getattr(args, "overwrite", False)
    args.min_os = getattr(args, "min_os", None)
    args.icon = getattr(args, "icon", None)
    args.plist = getattr(args, "plist", None)
    args.cyan = getattr(args, "cyan", None)
    args.entitlements = getattr(args, "entitlements", None)

    if not args.input:
        return "no input specified"

    if not args.input.endswith((".app", ".ipa", ".tipa")):
        return "the input file must be an ipa/tipa/app"

    if not os.path.exists(args.input):
        return f"input {args.input} does not exist"

    if args.output:
        err = _validate_output(args.output)
        if err is not None:
            return err

    if args.output and os.path.exists(args.output):
        if args.overwrite:
            print(f"{WARN} {val(args.output)} already exists — overwriting")
        else:
            try:
                choice = input(f"{PROMPT} {val(args.output)} already exists. Overwrite? [Y/n] ").strip().lower()
            except KeyboardInterrupt:
                return "operation cancelled"

            if choice not in ("y", "yes", ""):
                return "user aborted overwrite"

    if args.file:
        normalized: dict[str, str] = {}
        for f in list(args.file):
            f = f[:-1] if f.endswith("/") else f
            if not os.path.exists(f):
                return f'injection item "{f}" does not exist'
            normalized[os.path.basename(f)] = os.path.realpath(f)
        args.file = normalized

    if args.min_os and any(c not in "0123456789." for c in args.min_os):
        return f"invalid OS version: {args.min_os}"

    if args.icon and not os.path.isfile(args.icon):
        return f"icon {args.icon} does not exist"
    if args.plist and not os.path.isfile(args.plist):
        return f"plist {args.plist} does not exist"

    if args.cyan:
        for c in args.cyan:
            if not os.path.isfile(c):
                return f"cyan file {c} does not exist"

    if args.entitlements:
        if not os.path.isfile(args.entitlements):
            return f"entitlements file {args.entitlements} does not exist"
        try:
            with open(args.entitlements, "rb") as f:
                pload(f)
        except Exception:
            return "couldn't parse given entitlements file"

    return None


def get_app(path: str, tmpdir: str, is_ipa: bool) -> str:
    payload = os.path.join(tmpdir, "Payload")

    if is_ipa:
        print(f"{STEP} Extracting IPA...")

        try:
            with zipfile.ZipFile(path) as ipa:
                names = ipa.namelist()

                if not any(n.startswith("Payload/") for n in names):
                    raise KeyError
                if not any(n.endswith(".app/Info.plist") for n in names):
                    sys.exit(f"{ERR} No Info.plist — invalid IPA")

                if HAS_UNZIP:
                    subprocess.run(["unzip", path, "-d", tmpdir], stdout=subprocess.DEVNULL, check=True)
                else:
                    ipa.extractall(tmpdir)

            apps = glob(os.path.join(payload, "*.app"))
            if not apps:
                sys.exit(f"{ERR} Couldn't locate app bundle in Payload")

            app = apps[0]

        except zipfile.BadZipFile:
            sys.exit(f"{ERR} {val(path)} is not a valid zipfile (IPA)")
        except Exception:
            sys.exit(f"{ERR} Failed to extract IPA")

        print(f"{OK} Extracted IPA")

    else:
        if not os.path.isfile(os.path.join(path, "Info.plist")):
            sys.exit(f"{ERR} No Info.plist — invalid .app")

        print(f"{STEP} Copying app...")
        app = os.path.join(payload, os.path.basename(path))
        shutil.copytree(path, app)
        print(f"{OK} Copied app")

    return app


def get_tools_dir() -> tuple[str, str]:
    mach = platform.machine()
    system = platform.system()

    if "iPhone" in mach or "iPad" in mach:
        mach = "iOS"

    install_dir = os.path.dirname(__file__)
    specific_dir = os.path.join(install_dir, "tools", system, mach)

    if not os.path.isdir(specific_dir):
        sys.exit(f"{ERR} cyan is not supported on: {val(system)} {val(mach)}")

    return install_dir, specific_dir


def delete_if_exists(path: str, bn: str) -> bool:
    if not os.path.exists(path):
        return False

    if os.path.isfile(path):
        os.remove(path)
    else:
        shutil.rmtree(path)

    print(f"{WARN} Replacing existing {val(bn)}")
    return True


def extract_deb(deb: str, tweaks: dict[str, str], tmpdir: str) -> None:
    workdir = os.path.join(tmpdir, str(uuid4()))
    os.mkdir(workdir)

    cwd = os.getcwd()
    try:
        if platform.system() == "Linux":
            tool = ["ar", "-x", deb, f"--output={workdir}"]
        elif "iPhone" in platform.machine() or "iPad" in platform.machine():
            os.chdir(workdir)
            tool = ["ar", "-x", deb]
        else:
            tool = ["tar", "-xf", deb, f"--directory={workdir}"]

        subprocess.run(tool, check=True)

        data_archives = glob(os.path.join(workdir, "data.*"))
        if not data_archives:
            sys.exit(f"{ERR} No data archive found in .deb")

        subprocess.run(["tar", "-xf", data_archives[0], f"--directory={workdir}"], check=True)

        for hi in sum((
            glob(f"{workdir}/**/*.dylib", recursive=True),
            glob(f"{workdir}/**/*.appex", recursive=True),
            glob(f"{workdir}/**/*.bundle", recursive=True),
            glob(f"{workdir}/**/*.framework", recursive=True),
        ), []):
            if (
                os.path.islink(hi)
                or hi.count(".bundle") > 1
                or hi.count(".framework") > 1
            ):
                continue

            tweaks[os.path.basename(hi)] = hi

        print(f"{OK} Extracted {val(os.path.basename(deb))}")
        tweaks.pop(os.path.basename(deb), None)

    finally:
        os.chdir(cwd)


def _output_mode(output: str) -> int:
    """Reuse the permissions of the file being replaced, else a sane default."""
    try:
        return stat.S_IMODE(os.stat(output).st_mode)
    except OSError:
        return 0o644


def _discard(path: str) -> None:
    """Drop a staging file, ignoring the case where it is already gone."""
    try:
        os.remove(path)
    except OSError:
        pass


def make_ipa(tmpdir: str, output: str, level: int) -> None:
    """
    Zip the staged Payload into `output`, replacing it completely.

    The archive is built as a sibling of its destination and then moved into
    place with os.replace(), which matters three ways:

      * `zip` *adds to* an archive that already exists rather than starting a
        new one, so building straight onto an existing IPA would carry stale
        entries from the previous run into the new one.
      * The move is atomic, so no reader — Finder, iCloud, a sideloader
        watching the folder — ever sees a half-written IPA at that path.
      * The previous IPA survives untouched if zipping fails or is
        interrupted, instead of being deleted up front and then not replaced.
    """
    output = os.path.abspath(output)
    dest_dir = os.path.dirname(output)
    os.makedirs(dest_dir, exist_ok=True)

    mode = _output_mode(output)
    handle, staging = tempfile.mkstemp(dir=dest_dir, prefix=".cyan-", suffix=".ipa")
    os.close(handle)

    os.chdir(tmpdir)
    skipped = 0

    try:
        if HAS_ZIP:
            # `zip` would append to the staging file, so it must not find one.
            os.remove(staging)
            subprocess.run(
                ["zip", f"-{level}", "-r", staging, "Payload", "-x", "*/.*"],
                stdout=subprocess.DEVNULL,
                check=True,
            )
        else:
            written = 0
            with zipfile.ZipFile(staging, "w", zipfile.ZIP_DEFLATED, compresslevel=level) as zf:
                for f in iglob("Payload/**", recursive=True):
                    try:
                        zf.write(f)
                        written += 1
                    except ValueError:
                        skipped += 1

            # `zip` refuses an empty archive on its own; this backend would
            # happily write one and replace a good IPA with 22 bytes.
            if not written:
                raise RuntimeError("nothing was archived — Payload is empty or missing")

        os.chmod(staging, mode)

        # os.replace() overwrites a file atomically but refuses a directory.
        if os.path.isdir(output) and not os.path.islink(output):
            shutil.rmtree(output)

        os.replace(staging, output)

    except BaseException:
        _discard(staging)
        raise

    if skipped:
        noun = "file" if skipped == 1 else "files"
        print(f"{WARN} Skipped {val(skipped)} {noun} during zipping (invalid timestamps)")


def parse_cyans(args: dict[str, Any], tmpdir: str) -> None:
    for ind, cyan in enumerate(args["cyan"]):
        print(f"{STEP} Parsing {val(os.path.basename(cyan))}...")

        with zipfile.ZipFile(cyan) as zf:
            dot_path = os.path.join(tmpdir, f"cyan-{ind}")
            os.mkdir(dot_path)

            with zf.open("config.json") as f:
                config = json.load(f)

            if "file" in config:
                inject_files = [n for n in zf.namelist() if n.startswith("inject/")]
                zf.extractall(dot_path, inject_files)

                args["file"] = args.get("file") or {}
                for e in os.scandir(os.path.join(dot_path, "inject")):
                    args["file"][e.name] = e.path
                del config["file"]

            if "icon" in config:
                args["icon"] = zf.extract("icon.idk", dot_path)
                del config["icon"]

            if "plist" in config:
                args["plist"] = zf.extract("merge.plist", dot_path)
                del config["plist"]

            if "entitlements" in config:
                args["entitlements"] = zf.extract("new.entitlements", dot_path)
                del config["entitlements"]

            for k, v in config.items():
                args[k] = v