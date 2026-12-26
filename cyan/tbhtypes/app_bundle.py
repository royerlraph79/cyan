import os
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from glob import escape, glob
from uuid import uuid4
from typing import Optional, Literal

from .executable import Executable
from .main_executable import MainExecutable
from .plist import Plist
from cyan.colors import OK, INFO, WARN, ERR, BULLET, val


class AppBundle:
    def __init__(self, path: str):
        """Initialize the AppBundle from the given app path."""
        self.path = path
        self.plist = Plist(os.path.join(path, "Info.plist"), path)

        binary = self.plist["CFBundleExecutable"]
        if not binary:
            raise RuntimeError(f"{ERR} No CFBundleExecutable in {val(os.path.basename(path))}")

        self.executable = MainExecutable(
            os.path.join(path, binary),
            path
        )
        self.cached_executables: list[str] | None = None

    # ─── Internal Helpers ─────────────────────────────────────────

    def _invalidate_cache(self) -> None:
        """Invalidate the executable discovery cache."""
        self.cached_executables = None

    # ─── Removal Operations ──────────────────────────────────────

    def remove(self, *names: str) -> bool:
        """Remove files or directories relative to the app path."""
        existed = False

        for name in names:
            path = name if os.path.isabs(name) else os.path.join(self.path, name)
            if not os.path.exists(path):
                continue

            try:
                shutil.rmtree(path)
            except NotADirectoryError:
                os.remove(path)

            existed = True

        if existed:
            self._invalidate_cache()

        return existed

    def remove_watch_apps(self) -> None:
        """Remove watchOS-related content from the app bundle."""
        candidates = [
            "Watch",
            "WatchKit",
            "com.apple.WatchPlaceholder",
            "Settings-Watch.bundle",
        ]

        present = [name for name in candidates if os.path.exists(os.path.join(self.path, name))]

        if not present:
            print(f"{INFO} No Watch app present")
            return

        self.remove(*present)

        primary = {"Watch", "WatchKit", "com.apple.WatchPlaceholder"}
        removed_primary = [n for n in present if n in primary]

        if removed_primary:
            if len(removed_primary) > 1:
                print(f"{OK} Removed Watch app and related data:")
            else:
                print(f"{OK} Removed Watch app → {val(removed_primary[0])}")
        else:
            print(f"{OK} Removed Watch-related leftovers:")

        for name in present:
            print(f"    {BULLET} {val(name)}")

    # ─── Executable Discovery ─────────────────────────────────────

    def get_executables(self) -> list[str]:
        """Find all embedded dylibs, frameworks, and appex bundles."""
        extensions = ("*.dylib", "*.appex", "*.framework")
        return [
            path
            for ext in extensions
            for path in glob(os.path.join(escape(self.path), f"**/{ext}"), recursive=True)
        ]

    def get_all_appex(self) -> list[str]:
        """Get a list of extension bundles (appex)."""
        return (
            glob(os.path.join(escape(self.path), "Extensions", "*.appex")) +
            glob(os.path.join(escape(self.path), "PlugIns", "*.appex"))
        )

    # ─── Mass Operations ─────────────────────────────────────────

    def _operation_workers(self, count: int) -> int:
        """Keep subprocess fan-out bounded for laptop CPUs."""
        if count < 2:
            return 1

        return min(count, os.cpu_count() or 1, 8)

    def _operate_binary(
        self,
        target: Optional[str],
        method: Literal["fakesign", "thin"],
    ) -> tuple[str, Optional[bool]]:
        """Return (name, changed); changed is None if there is no binary."""
        if target is None:
            exe = self.executable
        elif target.endswith(".dylib"):
            exe = Executable(target)
        else:
            # Without a usable plist, assume the binary is named like the bundle.
            pl = Plist(os.path.join(target, "Info.plist"), throw=False)
            stem = os.path.splitext(os.path.basename(target))[0]
            binary = os.path.join(target, pl["CFBundleExecutable"] or stem)

            if not os.path.isfile(binary):
                return os.path.basename(target), None
            exe = Executable(binary)

        return exe.bn, getattr(exe, method)()

    def _print_thinned_items(self, items: list[str]) -> None:
        noun = "item" if len(items) == 1 else "items"

        if len(items) == 1:
            print(f"{OK} Thinned 1 {noun} → {val(items[0])}")
            return

        print(f"{OK} Thinned {val(len(items))} {noun}:")
        for item in items:
            print(f"    {BULLET} {val(item)}")

    def mass_operate(self, verb: str, method: Literal["fakesign", "thin"]) -> None:
        """Apply a binary operation (fakesign/thin) to all executables."""
        if self.cached_executables is None:
            self.cached_executables = self.get_executables()

        targets: list[Optional[str]] = [None, *self.cached_executables]
        with ThreadPoolExecutor(max_workers=self._operation_workers(len(targets))) as executor:
            results = list(executor.map(lambda target: self._operate_binary(target, method), targets))

        for name, changed in results:
            if changed is None:
                print(f"{WARN} Skipped {val(name)} → no executable inside")

        operated = [name for name, changed in results if changed]
        count = len(operated)
        noun = "item" if count == 1 else "items"

        if method == "thin" and operated:
            self._print_thinned_items(operated)
            return

        print(f"{OK} {verb.capitalize()} {val(count)} {noun}")

    def fakesign_all(self) -> None:
        """Fakesign all binaries in the app."""
        self.mass_operate("fakesigned", "fakesign")

    def thin_all(self) -> None:
        """Thin all binaries in the app to arm64."""
        self.mass_operate("thinned", "thin")

    # ─── Extension Removal ───────────────────────────────────────

    def remove_all_extensions(self) -> None:
        """Remove all app extensions."""
        if self.remove("Extensions", "PlugIns"):
            print(f"{OK} Removed app extensions")
        else:
            print(f"{INFO} No app extensions")

    def remove_encrypted_extensions(self) -> None:
        """Remove only encrypted app extensions."""
        removed: list[str] = []

        for plugin in glob(os.path.join(escape(self.path), "*", "*.appex")):
            try:
                bundle = AppBundle(plugin)
            except Exception:
                continue

            if bundle.executable.is_encrypted():
                self.remove(plugin)
                removed.append(bundle.executable.bn)

                # Drop PlugIns/Extensions once empty, but no other folder: an
                # empty .lproj still declares a supported language.
                folder = os.path.dirname(plugin)
                if not os.listdir(folder):
                    os.rmdir(folder)

        if not removed:
            print(f"{INFO} No encrypted plugins")
        else:
            noun = "plugin" if len(removed) == 1 else "plugins"
            print(f"{OK} Removed encrypted {noun} → {val(', '.join(removed))}")

    # ─── Icon Handling ───────────────────────────────────────────

    def change_icon(self, path: str, tmpdir: str) -> None:
        """Replace the app icon with a new one."""
        try:
            from PIL import Image  # type: ignore
        except Exception:
            print(f"{WARN} Pillow not installed → skipping {val('-k')}")
            return

        tmp_icon = os.path.join(tmpdir, "icon.png")

        if not path.endswith(".png"):
            with Image.open(path) as img:
                img.save(tmp_icon, "PNG")
        else:
            shutil.copyfile(path, tmp_icon)

        uid = f"cyan_{uuid4().hex[:7]}a"
        i60 = f"{uid}60x60"
        i76 = f"{uid}76x76"

        with Image.open(tmp_icon) as img:
            img.resize((120, 120)).save(os.path.join(self.path, f"{i60}@2x.png"), "PNG")
            img.resize((152, 152)).save(os.path.join(self.path, f"{i76}@2x~ipad.png"), "PNG")

        self.plist.setdefault("CFBundleIcons", {})
        self.plist.setdefault("CFBundleIcons~ipad", {})

        self.plist["CFBundleIcons"] |= {
            "CFBundlePrimaryIcon": {
                "CFBundleIconFiles": [i60],
                "CFBundleIconName": uid,
            }
        }

        self.plist["CFBundleIcons~ipad"] |= {
            "CFBundlePrimaryIcon": {
                "CFBundleIconFiles": [i60, i76],
                "CFBundleIconName": uid,
            }
        }

        self.plist.save()
        print(f"{OK} Updated app icon")

    # ─── Injection Logic ─────────────────────────────────────────

    def _deployed_dylib_path(self, dylib_name: str, original_path: str) -> Optional[str]:
        """Return the processed dylib copy placed by main-app injection."""
        for path in (self.executable.placed.get(dylib_name), original_path):
            if path and os.path.isfile(path):
                return path
        return None

    def _extension_load_paths(self) -> dict[str, str]:
        """
        Map injected items to load paths that work from inside an extension.

        There @executable_path is the extension, not the app, and the dylibs
        sit next to each other in the extension's own Frameworks folder.
        """
        paths: dict[str, str] = {}
        for name, path in self.executable.load_paths.items():
            if name.endswith(".dylib"):
                paths[name] = f"@loader_path/{name}"
            elif not path.startswith("@rpath/"):
                paths[name] = f"@executable_path/../../{path.split('/', 1)[1]}"
        return paths

    def _copy_dylib_into_extension(
        self,
        appex_path: str,
        dylib_name: str,
        dylib_path: str,
    ) -> bool:
        source = self._deployed_dylib_path(dylib_name, dylib_path)
        if source is None:
            print(f"{WARN} Skipping {val(dylib_name)} for {val(os.path.basename(appex_path))} → missing dylib")
            return False

        frameworks_dir = os.path.join(appex_path, "Frameworks")
        os.makedirs(frameworks_dir, exist_ok=True)

        dest = os.path.join(frameworks_dir, dylib_name)
        if os.path.exists(dest):
            try:
                os.remove(dest)
            except IsADirectoryError:
                shutil.rmtree(dest)

        shutil.copy2(source, dest)
        Executable(dest).rewrite_dependencies(self._extension_load_paths(), quiet=True)
        return True

    def _inject_into_extension(
        self,
        appex_path: str,
        tweaks: dict[str, str],
    ) -> None:
        """Inject dylibs into a single extension, if not encrypted."""
        appex_name = os.path.basename(appex_path)

        try:
            ext_bundle = AppBundle(appex_path)
        except Exception:
            print(f"{WARN} Skipping {val(appex_name)} → couldn't read Info.plist")
            return

        if ext_bundle.executable.is_encrypted():
            print(f"{WARN} Skipping {val(appex_name)} → encrypted")
            return

        dylibs = {k: v for k, v in tweaks.items() if k.endswith(".dylib")}
        if not dylibs:
            print(f"{WARN} No dylibs to inject into → {val(appex_name)}")
            return

        # Stash the extension's entitlements before its signature is
        # stripped, so they can be restored once the dylibs are linked. An
        # appex that loses its app group stops talking to its host app.
        handle, ent_path = tempfile.mkstemp(prefix="cyan-ent-", suffix=".plist")
        os.close(handle)

        try:
            has_entitlements = ext_bundle.executable.write_entitlements(ent_path)
            ext_bundle.executable.remove_signature()

            injected = 0
            for dylib_name in dylibs:
                if not self._copy_dylib_into_extension(
                    appex_path,
                    dylib_name,
                    dylibs[dylib_name],
                ):
                    continue

                ext_bundle.executable.inject_once(f"@executable_path/Frameworks/{dylib_name}")
                injected += 1

            if not injected:
                print(f"{WARN} No dylibs injected into → {val(appex_name)}")
                return

            if ext_bundle.executable.inj is not None:
                ext_bundle.executable.inj.write(ext_bundle.executable.path)

            if has_entitlements and not ext_bundle.executable.sign_with_entitlements(ent_path):
                print(f"{WARN} Couldn't restore entitlements for → {val(appex_name)}")

        finally:
            os.remove(ent_path)

        print(f"{OK} Injected into extension → {val(appex_name)}")

    def inject_all_extensions(
        self,
        tweaks: dict[str, str],
        tmpdir: str,
        inject_to_path: bool,
        inject_all: bool,
    ) -> None:
        """Inject dylibs into the main binary and optionally into all extensions."""
        self.executable.inject(tweaks, tmpdir, inject_to_path)

        if not inject_all:
            return

        appex_list = self.get_all_appex()
        if not appex_list:
            print(f"{WARN} No app extensions found for {val('-a')}")
            return

        for appex_path in appex_list:
            self._inject_into_extension(appex_path, tweaks)
