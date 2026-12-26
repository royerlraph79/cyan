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

# .cyan files may set these options and nothing else. In particular they can't
# choose the output path: a .cyan often comes from someone else.
CYAN_TEXT = {"name", "version", "bundle_id", "min_os"}
CYAN_FLAGS = {
    "enable_promotion", "remove_supported_devices", "no_watch",
    "enable_documents", "fakesign", "thin", "remove_extensions",
    "remove_encrypted", "inject_to_path", "inject_all",
}
CYAN_FILES = {
    "icon": "icon.idk",
    "plist": "merge.plist",
    "entitlements": "new.entitlements",
}

# Key names written by the original cgen.
CYAN_OLD_KEYS = {
    "f": "file", "n": "name", "v": "version", "b": "bundle_id",
    "m": "min_os", "k": "icon", "l": "plist", "x": "entitlements",
}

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


def _bad_min_os(version: str) -> bool:
    return any(c not in "0123456789." for c in version)


def _entitlements_parse(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            pload(f)
        return True
    except Exception:
        return False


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

    if not args.i.endswith((".app", ".ipa", ".tipa")):
        return "the input file must be an ipa/tipa/app"

    if not os.path.exists(args.i):
        return f"input {args.i} does not exist"

    # Check args.o, the final path, not args.output as typed: it also covers a
    # missing -o (which overwrites the input) and an added .ipa extension.
    err = _validate_output(args.o)
    if err is not None:
        return err

    if args.o.endswith((".ipa", ".tipa")) and os.path.isdir(args.o):
        return f"output {args.o} is a folder"

    if os.path.exists(args.o):
        if args.overwrite:
            print(f"{WARN} {val(args.o)} already exists — overwriting")
        else:
            question = (
                f"{val(args.o)} already exists. Overwrite?"
                if args.output else
                f"No output given. Overwrite the input {val(args.o)}?"
            )
            try:
                choice = input(f"{PROMPT} {question} [Y/n] ").strip().lower()
            except KeyboardInterrupt:
                return "operation cancelled"
            except EOFError:
                return f"{args.o} already exists; pass --overwrite to replace it without being asked"

            if choice not in ("y", "yes", ""):
                return "user aborted overwrite"

    if args.file:
        normalized: dict[str, str] = {}
        for f in list(args.file):
            f = f[:-1] if f.endswith("/") else f
            if not os.path.exists(f):
                return f'injection item "{f}" does not exist'

            name, real = os.path.basename(f), os.path.realpath(f)
            if normalized.get(name, real) != real:
                return f'two injection items are named "{name}"; only one of them could be injected'
            normalized[name] = real
        args.file = normalized

    if args.min_os and _bad_min_os(args.min_os):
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
        if not _entitlements_parse(args.entitlements):
            return "couldn't parse given entitlements file"

    return None


def _unzip(path: str, dest: str) -> None:
    """
    Extract `path` with unzip.

    unzip treats [ ] * ? in the archive's name as wildcards and can open a
    different file, so it gets a plainly named link instead. Exit code 1 means
    it finished with warnings, which is still a usable extraction.
    """
    with tempfile.TemporaryDirectory(prefix="cyan-in-") as linkdir:
        link = os.path.join(linkdir, "input.zip")
        os.symlink(os.path.abspath(path), link)
        proc = subprocess.run(
            ["unzip", "-o", link, "-d", dest],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            check=False,
        )

    if proc.returncode not in (0, 1):
        detail = proc.stderr.decode(errors="replace").strip()
        raise RuntimeError(detail or f"unzip exited with code {proc.returncode}")


def get_app(path: str, tmpdir: str, is_ipa: bool) -> str:
    payload = os.path.join(tmpdir, "Payload")

    if is_ipa:
        print(f"{STEP} Extracting IPA...")

        try:
            with zipfile.ZipFile(path) as ipa:
                names = ipa.namelist()

                if not any(n.startswith("Payload/") for n in names):
                    sys.exit(f"{ERR} No Payload folder — invalid IPA")
                if not any(n.endswith(".app/Info.plist") for n in names):
                    sys.exit(f"{ERR} No Info.plist — invalid IPA")

                if HAS_UNZIP:
                    _unzip(path, tmpdir)
                else:
                    ipa.extractall(tmpdir)

            apps = glob(os.path.join(payload, "*.app"))
            if not apps:
                sys.exit(f"{ERR} Couldn't locate app bundle in Payload")

            app = apps[0]

        except zipfile.BadZipFile:
            sys.exit(f"{ERR} {val(path)} is not a valid zipfile (IPA)")
        except Exception as e:
            sys.exit(f"{ERR} Failed to extract IPA → {e}")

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


def extract_deb(name: str, deb: str, tweaks: dict[str, str], tmpdir: str) -> None:
    """
    Replace the .deb listed as `name` in `tweaks` with what it contains.

    `name` can differ from the file name of `deb`, which has its links resolved.
    """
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

        print(f"{OK} Extracted {val(name)}")
        tweaks.pop(name, None)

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
    if os.path.isdir(output):
        raise IsADirectoryError(f"output {output} is a folder")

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
        os.replace(staging, output)

    except BaseException:
        _discard(staging)
        raise

    if skipped:
        noun = "file" if skipped == 1 else "files"
        print(f"{WARN} Skipped {val(skipped)} {noun} during zipping (invalid timestamps)")


def _read_cyan_config(zf: zipfile.ZipFile) -> dict[str, Any]:
    """Return a .cyan's config with current key names, or raise ValueError."""
    raw = json.loads(zf.read("config.json"))
    if not isinstance(raw, dict):
        raise ValueError("config.json is not a dictionary")

    config: dict[str, Any] = {}
    for key, value in raw.items():
        key = CYAN_OLD_KEYS.get(key, key)

        if key in CYAN_TEXT:
            if not isinstance(value, str):
                raise ValueError(f"{key} must be text")
        elif key in CYAN_FLAGS or key in CYAN_FILES or key == "file":
            if not isinstance(value, bool):
                raise ValueError(f"{key} must be true or false")
        else:
            raise ValueError(f"option {key!r} is not allowed in a .cyan file")

        if value:
            config[key] = value

    if _bad_min_os(config.get("min_os", "")):
        raise ValueError(f"invalid OS version: {config['min_os']}")

    return config


def parse_cyans(args: dict[str, Any], tmpdir: str) -> None:
    for ind, cyan in enumerate(args["cyan"]):
        bn = os.path.basename(cyan)
        print(f"{STEP} Parsing {val(bn)}...")

        dot_path = os.path.join(tmpdir, f"cyan-{ind}")
        os.mkdir(dot_path)

        try:
            with zipfile.ZipFile(cyan) as zf:
                config = _read_cyan_config(zf)

                if config.pop("file", False):
                    inject_dir = os.path.join(dot_path, "inject")
                    os.mkdir(inject_dir)
                    zf.extractall(dot_path, [n for n in zf.namelist() if n.startswith("inject/")])

                    args["file"] = args.get("file") or {}
                    for e in os.scandir(inject_dir):
                        if e.name in args["file"]:
                            print(f"{WARN} {val(e.name)} was already given → using the one from {val(bn)}")
                        args["file"][e.name] = e.path

                for key, member in CYAN_FILES.items():
                    if key in config:
                        config[key] = zf.extract(member, dot_path)

            if "entitlements" in config and not _entitlements_parse(config["entitlements"]):
                raise ValueError("couldn't parse its entitlements file")

        except (zipfile.BadZipFile, KeyError, ValueError) as e:
            sys.exit(f"{ERR} Invalid .cyan file {val(bn)} → {e}")

        args.update(config)
