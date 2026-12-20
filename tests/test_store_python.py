"""Microsoft Store Python redirection (owner's PC, 2026-12-20: session.json "written to"
AppData\\Roaming\\Vaani did not exist in Explorer)."""
from __future__ import annotations

import unittest
from pathlib import PureWindowsPath

from vaani.store_python import redirected_location, store_python_family

STORE_PREFIX = r"C:\Program Files\WindowsApps\PythonSoftwareFoundation.Python.3.12_3.12.2800.0_x64__qbz5n2kfra8p0"
FAMILY = "PythonSoftwareFoundation.Python.3.12_qbz5n2kfra8p0"
APPDATA = r"C:\Users\DELL\AppData\Roaming"
LOCAL = r"C:\Users\DELL\AppData\Local"


class FamilyTests(unittest.TestCase):
    def test_store_prefix_gives_family_name(self) -> None:
        self.assertEqual(store_python_family(STORE_PREFIX), FAMILY)

    def test_store_executable_path(self) -> None:
        exe = STORE_PREFIX + r"\python3.12.exe"
        self.assertEqual(store_python_family(exe), FAMILY)

    def test_python_org_and_other_installs_are_not_store(self) -> None:
        for prefix in (
            r"C:\Users\DELL\AppData\Local\Programs\Python\Python312",
            r"C:\Python312",
            "/usr",
            r"C:\Users\DELL\AppData\Local\Microsoft\WindowsApps",  # the app-execution-alias folder
            "",
        ):
            with self.subTest(prefix=prefix):
                self.assertIsNone(store_python_family(prefix))


class RedirectTests(unittest.TestCase):
    def _r(self, path: str, family: str | None = FAMILY):
        result = redirected_location(path, family=family, appdata=APPDATA, localappdata=LOCAL)
        return None if result is None else str(PureWindowsPath(result))

    def test_roaming_file_goes_to_localcache_roaming(self) -> None:
        self.assertEqual(
            self._r(APPDATA + r"\Vaani\session.json"),
            LOCAL + "\\Packages\\" + FAMILY + r"\LocalCache\Roaming\Vaani\session.json",
        )

    def test_local_file_goes_to_localcache_local(self) -> None:
        self.assertEqual(
            self._r(LOCAL + r"\Vaani\logs\vaani.log"),
            LOCAL + "\\Packages\\" + FAMILY + r"\LocalCache\Local\Vaani\logs\vaani.log",
        )

    def test_no_redirect_outside_appdata_or_when_not_store(self) -> None:
        self.assertIsNone(self._r(r"C:\Users\DELL\Desktop\file.txt"))
        self.assertIsNone(self._r(APPDATA + r"\Vaani\session.json", family=None))
        self.assertIsNone(self._r(LOCAL + r"\Packages\Something\x.txt"))


if __name__ == "__main__":
    unittest.main()
