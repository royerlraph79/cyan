import os
import subprocess
from contextlib import contextmanager
from typing import Iterator

from cyan import tbhutils
from cyan.colors import OK, ERR, val


class Executable:
    """Represents a binary executable, with dependency and signature manipulation."""

    install_dir, specific = tbhutils.get_tools_dir()

    # Tools
    nt = os.path.join(specific, "install_name_tool")
    ldid = os.path.join(specific, "ldid")
    lipo = os.path.join(specific, "lipo")
    otool = os.path.join(specific, "otool")
    idylib = os.path.join(specific, "insert_dylib")

    # Filter otool output by these line starters
    starters = ("\t/Library/", "\t/usr/lib/", "\t@")

    # Known commonly used frameworks
    common = {
        "substrate.": {
            "name": "CydiaSubstrate.framework",
            "path": "@rpath/CydiaSubstrate.framework/CydiaSubstrate",
        },
        "orion.": {
            "name": "Orion.framework",
            "path": "@rpath/Orion.framework/Orion",
        },
        "cephei.": {
            "name": "Cephei.framework",
            "path": "@rpath/Cephei.framework/Cephei",
        },
        "cepheiui.": {
            "name": "CepheiUI.framework",
            "path": "@rpath/CepheiUI.framework/CepheiUI",
        },
        "cepheiprefs.": {
            "name": "CepheiPrefs.framework",
            "path": "@rpath/CepheiPrefs.framework/CepheiPrefs",
        },
    }

    def __init__(self, path: str):
        """Initialize the executable at the given path."""
        if not os.path.isfile(path):
            raise FileNotFoundError(
                f"Executable does not exist: {path}\n"
                "See: https://github.com/b1atant/blunt-rw/wiki/file-does-not-exist-(executable)-%3F"
            )

        self.path = path
        self.bn = os.path.basename(path)

    # ─── Basic Operations ─────────────────────────────────────────

    def is_encrypted(self) -> bool:
        """Return True if the binary is encrypted (cryptid = 1)."""
        result = subprocess.run(
            [self.otool, "-l", self.path],
            capture_output=True,
            check=False,
        )
        return b"cryptid 1" in result.stdout

    def remove_signature(self) -> None:
        """
        Remove the existing code signature using ldid.

        The flag is a lowercase -r. ldid has no -R, so it answered the old
        spelling with its usage text and exit code 1 — swallowed here by
        check=False and the devnull redirects — and left every signature in
        place.
        """
        subprocess.run(
            [self.ldid, "-r", self.path],
            stderr=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            check=False,
        )

    @contextmanager
    def editable(self) -> Iterator[None]:
        """
        Make the binary safe for install_name_tool during the block, then
        leave it unsigned.

        install_name_tool refuses a file whose link-edit data doesn't exactly
        fill __LINKEDIT, or whose signature is out of place. `ldid -r` can
        cause the first by leaving alignment padding behind, and some IPAs
        arrive with the second. Signing with `ldid -S` first gives a layout it
        accepts, so the signature may only be stripped after the edits.

        This drops entitlements; stash them first if they matter.
        """
        subprocess.run(
            [self.ldid, "-S", self.path],
            stderr=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            check=False,
        )
        yield
        self.remove_signature()

    def fakesign(self) -> bool:
        """Apply fake signature using ldid; returns success status."""
        return subprocess.run(
            [self.ldid, "-S", "-M", self.path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        ).returncode == 0

    def thin(self) -> bool:
        """Thin binary to arm64 using lipo; returns success status."""
        return subprocess.run(
            [self.lipo, "-thin", "arm64", self.path, "-output", self.path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        ).returncode == 0

    # ─── Dependency Manipulation ─────────────────────────────────

    def change_dependency(self, old: str, new: str) -> bool:
        """
        Update a single dependency reference using install_name_tool.

        Call inside `editable()`. Prints the reason and returns False if the
        tool refuses the edit.
        """
        proc = subprocess.run(
            [self.nt, "-change", old, new, self.path],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            print(f"{ERR} Couldn't change dependency in {val(self.bn)} → {old}\n{proc.stderr.strip()}")
            return False

        return True

    def add_rpath(self, rpath: str) -> bool:
        """Add an LC_RPATH; one that is already present counts as success."""
        proc = subprocess.run(
            [self.nt, "-add_rpath", rpath, self.path],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0 and "would duplicate path" not in proc.stderr:
            print(f"{ERR} Couldn't add rpath to {val(self.bn)} → {rpath}\n{proc.stderr.strip()}")
            return False

        return True

    def fix_common_dependencies(self, needed: set[str]) -> None:
        """
        Replace known common framework paths with cleaner @rpath versions.
        Tracks which ones were used in `needed`. Call inside `editable()`.
        """
        for dep in self.get_dependencies():
            for key, info in self.common.items():
                if key in dep.lower():
                    needed.add(key)
                    if dep != info["path"] and self.change_dependency(dep, info["path"]):
                        print(f"{OK} Fixed common dependency in {val(self.bn)} → {dep} → {val(info['path'])}")

    def fix_dependencies(
        self,
        tweaks: dict[str, str],
        inject_to_path: bool = False,
    ) -> None:
        """
        Rewrites dependency paths for injected tweaks/dylibs to either:
        - @rpath/
        - @executable_path/

        Call inside `editable()`.
        """
        for dep in self.get_dependencies():
            for cname in tweaks:
                if cname not in dep:
                    continue

                if cname.endswith(".framework"):
                    base = cname.removesuffix(".framework")
                    new = (
                        f"@executable_path/{cname}/{base}"
                        if inject_to_path else
                        f"@rpath/{cname}/{base}"
                    )
                else:
                    new = (
                        f"@executable_path/{cname}"
                        if inject_to_path else
                        f"@rpath/{cname}"
                    )

                if dep != new and self.change_dependency(dep, new):
                    print(f"{OK} Fixed dependency in {val(self.bn)} → {dep} → {val(new)}")

    # ─── Dependency Discovery ────────────────────────────────────

    def get_dependencies(self) -> list[str]:
        """
        Use otool to return a list of library/framework dependencies.
        Skips duplicate archs and unrelated entries.
        """
        result = subprocess.run(
            [self.otool, "-L", self.path],
            capture_output=True,
            text=True,
            check=False,
        )

        lines = result.stdout.splitlines()
        deps_raw = lines[2:]  # Skip the binary name and ID line

        deps: list[str] = []
        for line in deps_raw:
            if "(architecture " in line:
                break
            if any(line.startswith(prefix) for prefix in self.starters):
                deps.append(line.split()[0])

        return deps

    def linked_libraries(self) -> list[str]:
        """
        Return every library this binary *links* (LC_LOAD_DYLIB,
        LC_LOAD_WEAK_DYLIB, LC_REEXPORT_DYLIB).

        Unlike get_dependencies(), this reads the load commands directly:
        it is correct for main executables (which have no LC_ID_DYLIB line,
        so get_dependencies()'s `lines[2:]` silently drops their first
        dependency) and it is not filtered down to `starters`.
        """
        result = subprocess.run(
            [self.otool, "-l", self.path],
            capture_output=True,
            text=True,
            check=False,
        )

        wanted = ("LC_LOAD_DYLIB", "LC_LOAD_WEAK_DYLIB", "LC_REEXPORT_DYLIB")
        libs: list[str] = []
        in_load_cmd = False

        for line in result.stdout.splitlines():
            line = line.strip()
            if line.startswith("cmd "):
                in_load_cmd = line.split(None, 1)[1] in wanted
            elif in_load_cmd and line.startswith("name "):
                libs.append(line.split(None, 1)[1].rsplit(" (offset", 1)[0])
                in_load_cmd = False

        return libs