import os
import re
import plistlib
from glob import glob
from typing import Optional, Any
from cyan.colors import OK, INFO, WARN, ERR, val

# Some third-party framework plists ship a malformed DOCTYPE (e.g. `\>` instead
# of `>`) that expat rejects under UTF-8 locales but silently accepts under
# POSIX. plistlib never uses the DOCTYPE, so strip it and retry on parse failure.
_DOCTYPE = re.compile(rb"<!DOCTYPE[^>]*>")


class Plist:
    def __init__(self, path: str, app_path: Optional[str] = None, throw: bool = True):
        self.path = path
        self.app_path = app_path
        self.data: dict[str, Any] = {}
        self.success = False

        try:
            with open(path, "rb") as f:
                raw = f.read()

            try:
                self.data = plistlib.loads(raw)
            except Exception:
                self.data = plistlib.loads(_DOCTYPE.sub(b"", raw))
                print(f"{WARN} Malformed DOCTYPE in {val(os.path.basename(path))} → stripped and retried")

            self.success = True
        except Exception as e:
            if throw:
                raise RuntimeError(f"{ERR} Couldn't read plist: {val(path)} → {e}")

    # ─── Mapping Protocol ─────────────────────────────────────────

    def __getitem__(self, key: str) -> Any:
        return self.data.get(key)

    def __setitem__(self, key: str, value: Any) -> None:
        self.data[key] = value

    def __contains__(self, key: str) -> bool:
        return key in self.data

    def setdefault(self, key: str, default: Any) -> Any:
        if key not in self.data:
            self.data[key] = default
        return self.data[key]

    # ─── Persistence ──────────────────────────────────────────────

    def save(self) -> None:
        with open(self.path, "wb") as f:
            plistlib.dump(self.data, f)

    # ─── Mutations ────────────────────────────────────────────────

    def remove(self, key: str) -> bool:
        if key in self.data:
            del self.data[key]
            self.save()
            return True
        return False

    def set_if_changed(self, value: Any, *keys: str) -> bool:
        """
        Sets the given value for any key where the current value differs.
        Returns True if any change was made.
        """
        if all(self.data.get(k) == value for k in keys):
            return False

        for k in keys:
            self.data[k] = value
        self.save()
        return True

    # ─── Feature Toggles ──────────────────────────────────────────

    def remove_uisd(self) -> None:
        if self.remove("UISupportedDevices"):
            print(f"{OK} Removed UISupportedDevices")
        else:
            print(f"{INFO} No UISupportedDevices to remove")

    def enable_documents(self) -> None:
        changed = (
            self.set_if_changed(True, "UISupportsDocumentBrowser") |
            self.set_if_changed(
                True,
                "UIFileSharingEnabled",
                "LSSupportsOpeningDocumentsInPlace",
            )
        )
        if changed:
            print(f"{OK} Enabled document support")
        else:
            print(f"{INFO} Document support already enabled")

    def enable_promotion(self) -> None:
        if self.set_if_changed(True, "CADisableMinimumFrameDurationOnPhone"):
            print(f"{OK} Enabled ProMotion (120Hz)")
        else:
            print(f"{INFO} ProMotion already enabled")

    # ─── App Identity ─────────────────────────────────────────────

    def change_name(self, name: str) -> None:
        if not self.set_if_changed(name, "CFBundleName", "CFBundleDisplayName"):
            print(f"{INFO} Name already set to {val(name)}")
            return

        print(f"{OK} Changed app name → {val(name)}")

        if not self.app_path:
            return

        changed = 0
        for lproj_dir in glob(f"{self.app_path}/*.lproj"):
            try:
                localized_plist = Plist(f"{lproj_dir}/InfoPlist.strings", throw=False)
                if localized_plist.set_if_changed(name, "CFBundleName", "CFBundleDisplayName"):
                    changed += 1
            except Exception:
                continue

        if changed:
            noun = "entry" if changed == 1 else "entries"
            print(f"{OK} Changed {val(changed)} localized name {noun}")

    def change_version(self, version: str) -> None:
        if self.set_if_changed(version, "CFBundleVersion", "CFBundleShortVersionString"):
            print(f"{OK} Changed version → {val(version)}")
        else:
            print(f"{INFO} Version already set to {val(version)}")

    def change_bundle_id(self, bundle_id: str) -> None:
        original = self["CFBundleIdentifier"]

        if not self.set_if_changed(bundle_id, "CFBundleIdentifier"):
            print(f"{INFO} Bundle ID already set to {val(bundle_id)}")
            return

        print(f"{OK} Changed bundle ID → {val(bundle_id)}")

        if not self.app_path or not original:
            return

        changed = 0
        for appex in glob(f"{self.app_path}/*/*.appex"):
            try:
                ext_plist = Plist(f"{appex}/Info.plist", throw=False)
                current = ext_plist["CFBundleIdentifier"]
                if current and original in current:
                    ext_plist["CFBundleIdentifier"] = current.replace(original, bundle_id)
                    ext_plist.save()
                    changed += 1
            except Exception:
                continue

        if changed:
            noun = "extension" if changed == 1 else "extensions"
            print(f"{OK} Changed bundle ID in {val(changed)} {noun}")

    def change_minimum_version(self, minimum: str) -> None:
        if self.set_if_changed(minimum, "MinimumOSVersion"):
            print(f"{OK} Changed minimum OS version → {val(minimum)}")
        else:
            print(f"{INFO} Minimum OS version already set to {val(minimum)}")

    # ─── Merge ────────────────────────────────────────────────────

    def merge_plist(self, path: str) -> None:
        other = Plist(path, throw=False)
        if not other.success:
            print(f"{ERR} Couldn't parse plist at {val(path)}")
            return

        changed: list[str] = []

        for k, v in other.data.items():
            if self.set_if_changed(v, k):
                changed.append(k)

        if changed:
            print(f"{OK} Set plist keys → {val(', '.join(changed))}")
        else:
            print(f"{INFO} No modified plist entries")
