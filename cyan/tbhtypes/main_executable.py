import os
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from typing import Iterator, Optional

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
        self.inj: Optional[object] = None
        self._linked_ids: Optional[set[str]] = None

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
        return os.path.basename(path.rstrip("/"))

    def inject_once(self, cmd: str) -> bool:
        """
        Add a load command for `cmd`, but only if the binary doesn't already
        link that library.

        dyld hard-aborts the process at launch with
            duplicate linked dylib '<path>'
        when the same library is linked twice, so re-running cyan over an
        already-patched IPA must not append a second LC_LOAD_WEAK_DYLIB.
        Replacing the dylib *file* on disk (tbhutils.delete_if_exists) does
        not remove the load command that is already in the Mach-O header.
        """
        if self._linked_ids is None:
            self._linked_ids = {
                self._lc_identity(lib) for lib in self.linked_libraries()
            }

        ident = self._lc_identity(cmd)
        if ident in self._linked_ids:
            print(f"{WARN} {val(ident)} is already linked → reusing existing load command")
            return False

        self.inj_func(cmd)
        self._linked_ids.add(ident)
        return True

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
                subprocess.run(
                    [self.nt, "-add_rpath", "@executable_path/Frameworks", self.path],
                    stderr=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    check=False,
                )

            # Extract .deb files (mutates tweaks)
            cwd = os.getcwd()
            try:
                for name, path in list(tweaks.items()):
                    if name.endswith(".deb"):
                        tbhutils.extract_deb(path, tweaks, tmpdir)
            finally:
                os.chdir(cwd)

            needed: set[str] = set()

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
                    local = shutil.copy2(path, tmpdir)
                    exe = Executable(local)

                    exe.fix_common_dependencies(needed)
                    exe.fix_dependencies(tweaks, inject_to_path)

                    if inject_to_path:
                        dest = os.path.join(self.bundle_path, name)
                        self.inject_once(f"@executable_path/{name}")
                        location = "@executable_path"
                    else:
                        dest = os.path.join(frameworks_dir, name)
                        self.inject_once(f"@rpath/{name}")
                        location = "@executable_path/Frameworks"

                    existed = tbhutils.delete_if_exists(dest, name)
                    shutil.move(local, dest)

                # ── Frameworks (.framework)
                elif name.endswith(".framework"):
                    binary = name.removesuffix(".framework")

                    if inject_to_path:
                        dest = os.path.join(self.bundle_path, name)
                        self.inject_once(f"@executable_path/{name}/{binary}")
                        location = "@executable_path"
                    else:
                        dest = os.path.join(frameworks_dir, name)
                        self.inject_once(f"@rpath/{name}/{binary}")
                        location = "@executable_path/Frameworks"

                    existed = tbhutils.delete_if_exists(dest, name)
                    shutil.copytree(path, dest)

                # ── Other files
                else:
                    dest = os.path.join(self.bundle_path, name)
                    existed = tbhutils.delete_if_exists(dest, name)
                    try:
                        shutil.copytree(path, dest)
                    except NotADirectoryError:
                        shutil.copy2(path, self.bundle_path)
                    location = "@executable_path"

                if not existed:
                    print(f"{OK} Injected {val(name)} → {val(location)}")

            # Orion requires Substrate
            if "orion." in needed:
                needed.add("substrate.")

            # ─── Auto-inject required common frameworks ──────────────

            for key in needed:
                framework = self.common[key]["name"]
                dest = os.path.join(frameworks_dir, framework)
                existed = tbhutils.delete_if_exists(dest, framework)
                shutil.copytree(
                    os.path.join(self.install_dir, "extras", framework),
                    dest,
                )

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
            print(f"{ERR} Failed to replace entitlements")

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