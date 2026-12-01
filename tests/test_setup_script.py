"""The setup script (tools/glowstage.iss) keeps its promises, read as text: the service, the
autostart value the app writes itself, the taskbar id, the uninstall question. Nothing is compiled
or run here."""

import re
import unittest
from pathlib import Path
from unittest import mock

from glowstage import paths, winutil

ROOT = Path(__file__).resolve().parents[1]
ISS = (ROOT / "tools" / "glowstage.iss").read_text(encoding="utf-8")


class SetupScript(unittest.TestCase):
    def test_service_name_and_command(self):
        self.assertIn(f'#define ServiceName "{paths.SERVICE_NAME}"', ISS)
        self.assertIn("ServiceName = '{#ServiceName}'", ISS)
        self.assertIn("{app}\\{#AppExe}') + '\\\" --service\"'", ISS)
        self.assertIn("start= auto obj= LocalSystem", ISS)
        self.assertIn("actions= restart/60000/restart/60000/restart/60000", ISS)

    def test_app_id_is_the_one_updates_write_their_version_under(self):
        # (updater.note_version_for_windows writes DisplayVersion under "<AppId>_is1"; the .iss doubles the "{")
        self.assertIn("AppId={" + paths.SETUP_APP_ID + "\n", ISS)

    def test_files_updates_add_go_with_an_uninstall(self):
        self.assertIn('Type: filesandordirs; Name: "{app}\\_internal"', ISS)
        self.assertIn('Type: filesandordirs; Name: "{app}\\_old"', ISS)

    def test_autostart_value_is_what_the_app_writes(self):
        with mock.patch.object(paths, "launch_command", lambda *a: [r"C:\Program Files\Glowstage\Glowstage.exe", *a]), \
                mock.patch.object(winutil, "launch_command", lambda *a: [r"C:\Program Files\Glowstage\Glowstage.exe", *a]):
            app_value = winutil.autostart_command()
        self.assertEqual(app_value, '"C:\\Program Files\\Glowstage\\Glowstage.exe" --minimized --autostart')
        self.assertIn(f'#define AppName "{winutil.RUN_NAME}"', ISS)
        self.assertIn('#define AppExe "Glowstage.exe"', ISS)
        entry = next(line for line in ISS.splitlines() if line.startswith("Root: HKCU")).replace("{#AppName}", winutil.RUN_NAME)
        self.assertIn(f'ValueName: "{winutil.RUN_NAME}"', entry)
        self.assertIn(winutil.RUN_KEY, entry)
        data = re.search(r'ValueData: "(.*?)"; Tasks', entry).group(1).replace('""', '"')
        self.assertEqual(data.replace("{app}\\{#AppExe}", r"C:\Program Files\Glowstage\Glowstage.exe"), app_value)

    def test_taskbar_id_is_the_apps(self):
        self.assertIn(f'#define AppUserModelId "{paths.APP_ID}"', ISS)
        self.assertEqual(len(re.findall(r'AppUserModelID: "\{#AppUserModelId\}"', ISS)), 2)

    def test_uninstall_asks_once_and_defaults_to_no(self):
        self.assertIn("Also remove your lights, presets and settings?", ISS)
        self.assertIn("MB_YESNO or MB_DEFBUTTON2, IDNO", ISS)
        self.assertEqual(ISS.count("SuppressibleMsgBox"), 1)

    def test_installs_for_all_users_64_bit(self):
        for line in ("PrivilegesRequired=admin", "DefaultDirName={autopf}\\{#AppName}",
                     "ArchitecturesInstallIn64BitMode=x64compatible", "SolidCompression=yes"):
            self.assertIn(line, ISS)

    def test_old_tasks_and_own_openrgb_only(self):
        self.assertIn("DeleteOldSchedule('Glowstage\\OpenRGB')", ISS)
        self.assertIn("DeleteOldSchedule('RGB Control\\OpenRGB')", ISS)
        self.assertIn("{autopf}\\Glowstage OpenRGB", ISS)


if __name__ == "__main__":
    unittest.main()
