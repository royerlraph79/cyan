import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from typing import Any, Iterator, Optional

try:
    import lief  # type: ignore
except Exception:
    lief = None  # type: ignore

from cyan import tbhutils
from .executable import Executable
from cyan.colors import OK, WARN, ERR, val


@contextmanager
def _stashed_entitlements(exe: "MainExecutable") -> Iterator[None]:
    """
    Strip `exe`'s code signature for the duration of the block, then put its
    original entitlements back.

    Injection has to remove the signature, and the entitlements go with it, so
    without this an injected app comes out unsigned and stripped of its app
    groups, keychain access and push capability.

    The stash is a scratch file in the system temp directory, deliberately not
    in the work tree that gets zipped into the IPA, so it can never ship
    inside the app. It is deleted on the way out either way.
    """
    handle, path = tempfile.mkstemp(prefix="cyan-ent-", suffix=".plist")
    os.close(handle)

    try:
        had_entitlements = exe.write_entitlements(path)
        exe.remove_signature()

        yield

        if not had_entitlements:
            return

        if exe.sign_with_entitlements(path):
            print(f"{OK} Entitlements restored")
        else:
            print(f"{WARN} Couldn't restore the original entitlements")
    finally:
        os.remove(path)


class MainExecutable(Executable):
    def __init__(self, path: str, bundle_path: str):
        super().__init__(path)
        self.bundle_path = bundle_path
        self.inj: Any = None
        self._linked: Optional[list[str]] = None

        # Where inject() put each dylib/framework, by file name.
        self.load_paths: dict[str, str] = {}
        self.placed: dict[str, str] = {}

        # Prefer insert_dylib if available, otherwise fall back to lief
        self.inj_func = (
            self.idyl_inject
            if os.path.isfile(self.idylib)
            else self.lief_inject
        )

    # ─── Injection ───────────────────────────────────────────────

    @staticmethod
    def _lc_identity(path: str) -> str:
        """
        Reduce a load-command path to the library it actually resolves to.

        cyan keys `tweaks` by basename, so @rpath/YTLite.dylib and
        @executable_path/Frameworks/YTLite.dylib are the same library, and
        @rpath/Orion.framework/Orion and @executable_path/Orion.framework/Orion
        are the same framework binary.
        """
        parts = path.rstrip("/").split("/")
        if len(parts) > 1 and parts[-2].endswith(".framework"):
            return "/".join(parts[-2:])
        return parts[-1]

    def _links_to(self, path: str) -> list[str]:
        """
        Return the load commands that already point at the same library.

        System libraries never count, even when a tweak shares their name.
        """
        if self._linked is None:
            self._linked = self.linked_libraries()

        ident = self._lc_identity(path)
        return [
            lib for lib in self._linked
            if self._lc_identity(lib) == ident
            and not lib.startswith(("/usr/lib/", "/System/"))
        ]

    def _relink(self, old: str, new: str) -> bool:
        """Point an existing load command somewhere else."""
        if self.inj is not None:
            for lib in self.inj.libraries:
                if lib.name == old:
                    lib.name = new
        else:
            with self.editable():
                if not self.change_dependency(old, new):
                    return False

        self._linked = [new if lib == old else lib for lib in self._linked or []]
        return True

    def inject_once(self, cmd: str) -> bool:
        """
        Add a load command for `cmd`, but only if the binary doesn't already
        link that library. If it links it from another path, that load command
        is changed to `cmd`.

        dyld hard-aborts the process at launch with
            duplicate linked dylib '<path>'
        when the same library is linked twice, so re-running cyan over an
        already-patched IPA must not append a second LC_LOAD_WEAK_DYLIB.
        Replacing the dylib *file* on disk (tbhutils.delete_if_exists) does
        not remove the load command that is already in the Mach-O header.
        """
        linked = self._links_to(cmd)
        ident = val(self._lc_identity(cmd))

        if cmd in linked:
            print(f"{WARN} {ident} is already linked → reusing existing load command")
            return False

        if linked:
            if self._relink(linked[0], cmd):
                print(f"{OK} {ident} was linked from {linked[0]} → now {val(cmd)}")
            return False

        self.inj_func(cmd)
        if self._linked is not None:
            self._linked.append(cmd)
        return True

    def _placement(self, name: str, inject_to_path: bool) -> tuple[str, str]:
        """
        Return (load path, destination) for a dylib or framework.

        If the app already loads it from one of the two places cyan uses, it
        stays there. Moving it would leave the old copy loading, or break other
        tweaks that link it at that path.
        """
        rel = name
        if name.endswith(".framework"):
            rel = f"{name}/{name.removesuffix('.framework')}"

        root = os.path.join(self.bundle_path, name)
        frameworks = os.path.join(self.bundle_path, "Frameworks", name)

        # Only these exact paths: a load command is untrusted input, and what
        # it names gets deleted and replaced.
        spots = {
            f"@rpath/{rel}": frameworks,
            f"@executable_path/Frameworks/{rel}": frameworks,
            f"@loader_path/Frameworks/{rel}": frameworks,
            f"@executable_path/{rel}": root,
            f"@loader_path/{rel}": root,
        }

        default = f"@executable_path/{rel}" if inject_to_path else f"@rpath/{rel}"
        linked = self._links_to(default)
        if default not in linked:
            for lib in linked:
                if lib in spots:
                    return lib, spots[lib]

        return default, spots[default]

    def _location(self, dest: str) -> str:
        """Describe the folder `dest` is in, for messages."""
        in_root = os.path.dirname(dest) == self.bundle_path
        return "@executable_path" if in_root else "@executable_path/Frameworks"

    def _refresh_other_copy(self, name: str, dest: str) -> None:
        """Replace a second, older copy of an item cyan has just updated."""
        for folder in (self.bundle_path, os.path.join(self.bundle_path, "Frameworks")):
            other = os.path.join(folder, name)
            if other == dest or not os.path.exists(other):
                continue

            tbhutils.delete_if_exists(other, os.path.relpath(other, self.bundle_path))
            if os.path.isdir(dest):
                shutil.copytree(dest, other)
            else:
                shutil.copy2(dest, other)

    def inject(
        self,
        tweaks: dict[str, str],
        tmpdir: str,
        inject_to_path: bool = False,
    ) -> None:
        plugins_dir = os.path.join(self.bundle_path, "PlugIns")
        frameworks_dir = os.path.join(self.bundle_path, "Frameworks")

        with _stashed_entitlements(self):
            # Prepare directories
            if any(name.endswith(".appex") for name in tweaks):
                os.makedirs(plugins_dir, exist_ok=True)

            if any(
                name.endswith(ext)
                for name in tweaks
                for ext in (".deb", ".dylib", ".framework")
            ):
                os.makedirs(frameworks_dir, exist_ok=True)
                with self.editable():
                    self.add_rpath("@executable_path/Frameworks")

            # Extract .deb files (mutates tweaks)
            cwd = os.getcwd()
            try:
                for name, path in list(tweaks.items()):
                    if name.endswith(".deb"):
                        tbhutils.extract_deb(name, path, tweaks, tmpdir)
            finally:
                os.chdir(cwd)

            needed: set[str] = set()

            for name, path in tweaks.items():
                if name.endswith((".dylib", ".framework")) and not os.path.islink(path):
                    self.load_paths[name], self.placed[name] = self._placement(name, inject_to_path)

            # ─── Inject tweaks ───────────────────────────────────────

            for name, path in tweaks.items():
                if os.path.islink(path):
                    continue

                # ── App extensions (.appex)
                if name.endswith(".appex"):
                    dest = os.path.join(plugins_dir, name)
                    existed = tbhutils.delete_if_exists(dest, name)
                    shutil.copytree(path, dest)
                    location = "@executable_path/PlugIns"

                # ── Dynamic libraries (.dylib)
                elif name.endswith(".dylib"):
                    local = shutil.copy2(path, os.path.join(tmpdir, name))
                    exe = Executable(local)

                    if not exe.rewrite_dependencies(self.load_paths, needed):
                        exe.remove_signature()

                    dest = self.placed[name]
                    location = self._location(dest)
                    was_linked = bool(self._links_to(self.load_paths[name]))
                    self.inject_once(self.load_paths[name])

                    existed = tbhutils.delete_if_exists(dest, name)
                    shutil.move(local, dest)
                    if was_linked:
                        self._refresh_other_copy(name, dest)

                # ── Frameworks (.framework)
                elif name.endswith(".framework"):
                    binary = name.removesuffix(".framework")

                    dest = self.placed[name]
                    location = self._location(dest)
                    was_linked = bool(self._links_to(self.load_paths[name]))
                    self.inject_once(self.load_paths[name])

                    existed = tbhutils.delete_if_exists(dest, name)
                    shutil.copytree(path, dest)

                    if os.path.isfile(os.path.join(dest, binary)):
                        exe = Executable(os.path.join(dest, binary))
                        exe.rewrite_dependencies(self.load_paths, needed)
                    if was_linked:
                        self._refresh_other_copy(name, dest)

                # ── Other files
                else:
                    dest = os.path.join(self.bundle_path, name)
                    existed = tbhutils.delete_if_exists(dest, name)
                    try:
                        shutil.copytree(path, dest)
                    except NotADirectoryError:
                        shutil.copy2(path, dest)
                    location = "@executable_path"

                if not existed:
                    print(f"{OK} Injected {val(name)} → {val(location)}")

            # Orion requires Substrate; CepheiUI and CepheiPrefs require Cephei
            if "orion." in needed:
                needed.add("substrate.")
            if needed & {"cepheiui.", "cepheiprefs."}:
                needed.add("cephei.")

            # ─── Auto-inject required common frameworks ──────────────

            for key in needed:
                framework = self.common[key]["name"]
                if framework in self.placed:
                    continue  # the user supplied their own

                dest = os.path.join(frameworks_dir, framework)
                existed = tbhutils.delete_if_exists(dest, framework)
                shutil.copytree(
                    os.path.join(self.install_dir, "extras", framework),
                    dest,
                )

                binary = framework.removesuffix(".framework")
                Executable(os.path.join(dest, binary)).rewrite_dependencies(self.load_paths, quiet=True)

                if not existed:
                    print(f"{OK} Auto-injected {val(framework)}")

            # Write LC commands
            if self.inj is not None:
                self.inj.write(self.path)

    # ─── Entitlements ────────────────────────────────────────────

    def write_entitlements(self, output: str) -> bool:
        with open(output, "wb") as f:
            proc = subprocess.run(
                [self.ldid, "-e", self.path],
                capture_output=True,
                check=False,
            )
            f.write(proc.stdout)

        return os.path.getsize(output) > 0

    def replace_entitlements(self, entitlements: str) -> None:
        """
        Make `entitlements` the binary's complete entitlement set.

        Whatever the app carried before is dropped, not merged into — see
        sign_with_entitlements for why that took a flag change rather than
        extra work here.
        """
        if self.sign_with_entitlements(entitlements):
            print(f"{OK} Entitlements replaced")
        else:
            sys.exit(f"{ERR} Failed to replace entitlements")

    def sign_with_entitlements(self, entitlements: str) -> bool:
        """
        Sign the binary so that `entitlements` is exactly what it carries.

        No -M here: that flag is ldid's "merge entitlements with any existing",
        and it is what silently turned -x into a merge — every key the app
        already had survived alongside the supplied ones.
        """
        return subprocess.run(
            [
                self.ldid,
                f"-S{entitlements}",
                "-Cadhoc",
                f"-Q{self.install_dir}/extras/zero.requirements",
                self.path,
            ],
            check=False,
        ).returncode == 0

    # ─── Injection Backends ──────────────────────────────────────

    def lief_inject(self, cmd: str) -> None:
        if lief is None:
            raise RuntimeError("lief is not installed")

        if self.inj is None:
            lief.logging.disable()
            self.inj = lief.parse(self.path)

        try:
            self.inj.add(lief.MachO.DylibCommand.weak_lib(cmd))
        except AttributeError as exc:
            raise RuntimeError("Failed to add LC command via lief") from exc

    def idyl_inject(self, cmd: str) -> None:
        proc = subprocess.run(
            [
                self.idylib,
                "--weak",
                "--inplace",
                "--all-yes",
                cmd,
                self.path,
            ],
            capture_output=True,
            text=True,
            check=False,
        )

        if proc.returncode != 0:
            raise RuntimeError(
                f"insert_dylib failed:\n{proc.stderr.strip()}"
            )