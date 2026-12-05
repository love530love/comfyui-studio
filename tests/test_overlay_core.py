import importlib.util
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "comfyui-upgrade" / "scripts" / "overlay_core.py"

spec = importlib.util.spec_from_file_location("overlay_core_mod", SCRIPT)
overlay_core = importlib.util.module_from_spec(spec)
spec.loader.exec_module(overlay_core)


def build_zip(path: Path) -> None:
    entries = {
        "ComfyUI-0.48.0/comfy/sampler.py": "print('new core')\n",
        "ComfyUI-0.48.0/comfy_extras/nodes_model.py": "x = 1\n",
        "ComfyUI-0.48.0/nodes.py": "NODE_CLASS_MAPPINGS = {}\n",
        "ComfyUI-0.48.0/main.py": "def main():\n    pass\n",
        "ComfyUI-0.48.0/comfyui_version.py": '__version__ = "0.48.0"\n',
        "ComfyUI-0.48.0/requirements.txt": "torch\n",
        "ComfyUI-0.48.0/AGENTS.md": "# upstream agents file\n",
        "ComfyUI-0.48.0/custom_nodes/websocket_image_save.py": "raise RuntimeError('must not land')\n",
        "ComfyUI-0.48.0/input/example.png": "png",
        "ComfyUI-0.48.0/models/checkpoints/put_here": "",
        "ComfyUI-0.48.0/user/default/workflows.json": "{}",
    }
    with zipfile.ZipFile(path, "w") as z:
        for name, body in entries.items():
            z.writestr(name, body)


class OverlayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / "deploy"
        (self.root / "custom_nodes" / "SomePlugin").mkdir(parents=True)
        (self.root / "custom_nodes" / "SomePlugin" / "__init__.py").write_text("", encoding="utf-8")
        (self.root / ".venv").mkdir()
        (self.root / "requirements20261127.txt").write_text("a==1\n", encoding="utf-8")
        (self.root / "main.py.comfy_kitchen_backup").write_text("old\n", encoding="utf-8")
        self.zip = self.tmp / "ComfyUI-0.48.0.zip"
        build_zip(self.zip)

    def test_protected_names(self):
        self.assertTrue(overlay_core.protected("custom_nodes"))
        self.assertTrue(overlay_core.protected("models"))
        self.assertTrue(overlay_core.protected("main.py.comfy_kitchen_backup"))
        self.assertTrue(overlay_core.protected("requirements20261127.txt"))
        self.assertFalse(overlay_core.protected("requirements.txt"))
        self.assertFalse(overlay_core.protected("nodes.py"))
        self.assertTrue(overlay_core.protected("secrets", frozenset({"secrets"})))

    def test_dry_run_writes_nothing(self):
        copied, skipped = overlay_core.overlay(self.zip, self.root, True)
        self.assertEqual(copied, 7)
        self.assertEqual(skipped, {"custom_nodes", "input", "models", "user"})
        self.assertFalse((self.root / "nodes.py").exists())

    def test_real_overlay_skips_local_paths(self):
        rc = subprocess.run([sys.executable, str(SCRIPT), "--zip", str(self.zip),
                             "--root", str(self.root)], capture_output=True, text=True)
        self.assertEqual(rc.returncode, 0, rc.stderr)
        self.assertTrue((self.root / "comfy" / "sampler.py").is_file())
        self.assertTrue((self.root / "comfyui_version.py").is_file())
        self.assertIn("[VERSION] __version__ = \"0.48.0\"", rc.stdout)
        self.assertIn("[CHECK] custom_nodes entries before=1 after=1", rc.stdout)
        self.assertFalse((self.root / "custom_nodes" / "websocket_image_save.py").exists())
        self.assertFalse((self.root / "input").exists())
        self.assertFalse((self.root / "models").exists())
        self.assertTrue((self.root / "requirements20261127.txt").is_file())
        self.assertTrue((self.root / "main.py.comfy_kitchen_backup").is_file())
        self.assertFalse((self.root / "user").exists())

    def test_missing_zip_fails(self):
        rc = subprocess.run([sys.executable, str(SCRIPT), "--zip", str(self.tmp / "nope.zip"),
                             "--root", str(self.root)], capture_output=True, text=True)
        self.assertEqual(rc.returncode, 1)
        self.assertIn("zip not found", rc.stderr)

    def test_extra_protect(self):
        rc = subprocess.run([sys.executable, str(SCRIPT), "--zip", str(self.zip),
                             "--root", str(self.root), "--protect", "comfy_extras"],
                            capture_output=True, text=True)
        self.assertEqual(rc.returncode, 0, rc.stderr)
        self.assertIn("comfy_extras", rc.stdout)
        self.assertFalse((self.root / "comfy_extras").exists())


if __name__ == "__main__":
    unittest.main()
