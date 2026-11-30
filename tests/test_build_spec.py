"""The release build (glowstage.spec) carries every file the app opens when it runs frozen: the
ui folder, the genre model, the Start menu script, the licence, and every glowstage module."""

import ast
import re
import unittest
from pathlib import Path

from glowstage import genre, paths

ROOT = Path(__file__).resolve().parents[1]
SPEC = (ROOT / "glowstage.spec").read_text(encoding="utf-8")


def spec_datas() -> list[tuple[str, str]]:
    block = re.search(r"datas=\[(.*?)\n    \]", SPEC, re.S).group(1)
    return [ast.literal_eval(m) for m in re.findall(r"^\s*(\(.*?\)),", block, re.M)]


def bundled(relative: Path) -> bool:
    """Would this repo file end up at the same place under the bundle root (RES_DIR / PKG_DIR)?"""
    rel = relative.as_posix()
    for src, dest in spec_datas():
        src_path = ROOT / src
        if src_path.is_dir() and rel.startswith(Path(src).as_posix() + "/") and dest == src:
            return True
        if src_path.is_file() and rel == Path(src).as_posix() and (Path(dest) / src_path.name).as_posix() == rel:
            return True
    return False


class SpecCarriesRuntimeFiles(unittest.TestCase):
    def test_datas_exist_in_the_repo(self):
        self.assertTrue(spec_datas())
        for src, _dest in spec_datas():
            self.assertTrue((ROOT / src).exists(), src)

    def test_ui_folder_is_bundled_where_the_app_looks(self):
        # paths.UI_DIR is PKG_DIR / "ui" (the frozen __file__ sits in <bundle>/glowstage)
        self.assertEqual(paths.UI_DIR, paths.PKG_DIR / "ui")
        self.assertEqual(paths.PKG_DIR.name, "glowstage")
        for f in paths.UI_DIR.iterdir():
            self.assertTrue(bundled(Path("glowstage/ui") / f.name), f.name)
        self.assertTrue(bundled(Path("glowstage/ui/phone.html")))
        self.assertTrue(bundled(Path("glowstage/ui/stage.js")))

    def test_ui_pages_load_only_files_that_exist(self):
        for page in ("index.html", "phone.html"):
            text = (paths.UI_DIR / page).read_text(encoding="utf-8")
            for ref in re.findall(r'(?:src|href)="([^"#?:]+)"', text):
                if ref.startswith(("/", "data")):
                    continue
                self.assertTrue((paths.UI_DIR / ref).is_file(), f"{page}: {ref}")

    def test_genre_model_is_bundled(self):
        for f in (genre.MODEL, genre.CLASS_MAP):
            rel = f.relative_to(paths.RES_DIR)          # (not frozen here: RES_DIR is the checkout)
            self.assertTrue(f.is_file(), rel)
            self.assertTrue(bundled(rel), rel)

    def test_start_menu_script_is_bundled_where_winutil_looks(self):
        self.assertTrue(bundled(Path("tools/install-shortcut.ps1")))

    def test_licence_is_bundled(self):
        self.assertTrue(bundled(Path("LICENSE")))

    def test_every_module_is_collected(self):
        self.assertIn('collect_submodules("glowstage")', SPEC)
        # drivers are loaded by name (devices/registry.py): each must be a real module of the package
        from glowstage.devices import registry
        for name in registry.MODULES:
            self.assertTrue((ROOT / "glowstage" / "devices" / f"{name}.py").is_file(), name)
        self.assertTrue((ROOT / "glowstage" / "devices" / "__init__.py").is_file())

    def test_nothing_big_by_mistake(self):
        for src, _dest in spec_datas():
            self.assertFalse(src.startswith((".", "tests", "build", "dist", "tools/OpenRGB", "testdata")), src)   # (no hidden folder either)


if __name__ == "__main__":
    unittest.main()
