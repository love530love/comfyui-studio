import json
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "skills" / "short-drama-pipeline" / "scripts"
sys.path.insert(0, str(SCRIPTS))

try:
    import cv2
    import numpy as np
except ImportError:
    cv2 = None
    np = None

import short_shot_kit as kit


CONTRACTS = {
    "characters": {
        "hero": {
            "anchor": "hero anchor",
            "negative_required": ["changed outfit"],
            "forbidden_positive": ["visor"],
            "states": {"helmet": ["worn", "off"], "held_right": ["none", "cup"]},
        }
    },
    "props": {"cup": {"anchor": "clear cup", "forbidden": ["soda can"]}},
    "asset_locks": {
        "helmet": {"path": "01_series/continuity/assets/helmet.png"},
    },
}


def shot(shot_id, duration, **overrides):
    data = {
        "id": shot_id,
        "duration": duration,
        "shot_type": "CU",
        "camera": "固定",
        "beat": "beat",
        "characters": ["hero"],
        "prompt": "hero anchor, clear cup",
        "negative": "changed outfit",
        "seed": 1,
        "keyframe": f"03_keyframes/ep01/{shot_id}.png",
        "video": False,
        "status": "todo",
        "transition": {"type": "cut"},
        "state": {"hero": {"helmet": "off", "held_right": "none"}},
    }
    data.update(overrides)
    return data


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = Path(self.tmp.name)
        (self.project / "shotlist").mkdir()
        (self.project / "01_series" / "continuity" / "assets").mkdir(parents=True)
        (self.project / "03_keyframes" / "ep01").mkdir(parents=True)
        self.contracts = self.project / "01_series" / "continuity" / "contracts.yaml"
        self.contracts.write_text(yaml.safe_dump(CONTRACTS, allow_unicode=True), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def write_shotlist(self, shots, **overrides):
        data = {
            "episode": 1,
            "duration_target": sum(float(s["duration"]) for s in shots),
            "video_target": {"min": 0, "max": 99},
            "scenes": [{"scene": 1, "axis": "A", "state_defaults": {}, "shots": shots}],
        }
        data.update(overrides)
        path = self.project / "shotlist" / "ep01.yaml"
        path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
        return path

    def test_manifest_state_delta_and_chain(self):
        shots = [
            shot("ep01_s001", 3.0, transition={"type": "open"}),
            shot("ep01_s002", 2.0, state={"hero": {"helmet": "worn", "held_right": "cup"}},
                 transition={"type": "state_change", "motivated_by": "puts helmet on"}),
            shot("ep01_s003", 2.0, state={"hero": {"helmet": "worn", "held_right": "cup"}},
                 transition={"type": "chain", "chain_from": "ep01_s002"}),
        ]
        path = self.write_shotlist(shots)
        manifest = kit.compile_manifest(self.project, 1, path, self.contracts, True)
        self.assertEqual(manifest["shot_count"], 3)
        self.assertEqual(manifest["total_duration"], 7.0)
        self.assertEqual(manifest["shots"][1]["state_delta"],
                         {"hero": {"helmet": ["off", "worn"], "held_right": ["none", "cup"]}})
        self.assertEqual(manifest["shots"][2]["state_delta"], {})
        self.assertEqual(manifest["shots"][2]["chain_from"], "ep01_s002")
        self.assertEqual(manifest["end_state"], {"hero": {"helmet": "worn", "held_right": "cup"}})

    def test_manifest_reports_asset_drift(self):
        asset = self.project / "01_series" / "continuity" / "assets" / "helmet.png"
        asset.write_bytes(b"one")
        contracts = dict(CONTRACTS)
        contracts["asset_locks"] = {"helmet": {
            "path": "01_series/continuity/assets/helmet.png",
            "sha256": kit.sha256_file(asset),
        }}
        self.contracts.write_text(yaml.safe_dump(contracts, allow_unicode=True), encoding="utf-8")
        path = self.write_shotlist([shot("ep01_s001", 3.0)])
        manifest = kit.compile_manifest(self.project, 1, path, self.contracts, True)
        self.assertTrue(manifest["asset_locks"]["helmet"]["exists"])
        asset.write_bytes(b"two")
        manifest = kit.compile_manifest(self.project, 1, path, self.contracts, True)
        self.assertTrue(any("哈希与契约不符" in line for line in manifest["errors"]))

    def test_compare_previous_flags_missing_state(self):
        current = {"episode": 2, "shots": [{"id": "ep02_s001", "state_out": CONTRACTS_STATE, "transition": "open"}],
                   "asset_locks": {}}

        class Report:
            errors, warnings = [], []

            def error(self, where, message):
                self.errors.append(message)

            def warn(self, where, message):
                self.warnings.append(message)

        report = Report()
        kit.compare_previous({"episode": 1, "end_state": {}, "asset_locks": {}}, current, report)
        self.assertTrue(any("没有显式 state" in line for line in report.warnings))


CONTRACTS_STATE = {"hero": {"helmet": "off", "held_right": "none"}}


class HandoffTests(unittest.TestCase):
    def test_state_diff(self):
        before = {"hero": {"helmet": "off", "held_right": "cup"}}
        after = {"hero": {"helmet": "worn", "held_right": "cup"}, "other": {"x": 1}}
        diff = kit.state_diff(before, after)
        self.assertEqual(diff["hero"], {"helmet": ["off", "worn"]})
        self.assertEqual(diff["other"], {"x": [None, 1]})


class PaceTests(unittest.TestCase):
    def timeline(self, shots):
        return {"total": sum(s["duration"] for s in shots), "shots": shots}

    def test_flags_long_static_and_trims(self):
        data = self.timeline([
            {"id": "s1", "duration": 4.0, "video": False, "camera": "固定", "beat": "b", "start": 0, "end": 4},
            {"id": "s2", "duration": 2.0, "video": True, "camera": "手持跟拍", "beat": "b", "start": 4, "end": 6},
        ])
        report = kit.pace_report(data, 3.0, 4.5, 6.0, 3.0)
        self.assertEqual([f["type"] for f in report["findings"]], ["long_static", "hook_gap"])
        self.assertEqual(report["trims"], [{"shot": "s1", "old": 4.0, "new": 3.0, "saved": 1.0}])
        self.assertEqual(report["trimmed_total"], 5.0)

    def test_moving_camera_is_not_static(self):
        data = self.timeline([
            {"id": "s1", "duration": 4.0, "video": False, "camera": "缓慢推近", "beat": "b", "start": 0, "end": 4},
        ])
        report = kit.pace_report(data, 3.0, 5.0, 6.0, 3.0)
        self.assertEqual(report["findings"], [])


@unittest.skipIf(cv2 is None, "cv2 不可用")
class VisualTests(unittest.TestCase):
    def test_warp_layer_places_alpha_inside_quad(self):
        with tempfile.TemporaryDirectory() as tmp:
            patch_path = Path(tmp) / "patch.png"
            patch = np.zeros((20, 20, 4), dtype=np.uint8)
            patch[:, :, :3] = 255
            patch[:, :, 3] = 255
            cv2.imwrite(str(patch_path), patch)
            quad = [[100, 100], [200, 100], [200, 200], [100, 200]]
            warped = kit.warp_layer(patch_path, quad, (768, 1344), 1.0)
            self.assertEqual(warped.shape, (1344, 768, 4))
            self.assertEqual(int(warped[150, 150, 3]), 255)
            self.assertEqual(int(warped[10, 10, 3]), 0)

    def test_edge_density_separates_flat_and_busy(self):
        flat = np.full((300, 300, 3), 200, dtype=np.uint8)
        busy = np.zeros((300, 300, 3), dtype=np.uint8)
        for x in range(0, 300, 10):
            busy[:, x:x + 5] = 255
        self.assertLess(kit.edge_density(flat, [0, 0, 300, 300]), 0.01)
        self.assertGreater(kit.edge_density(busy, [0, 0, 300, 300]), 0.05)

    def test_match_template_finds_scaled_instance(self):
        template = np.zeros((40, 40, 3), dtype=np.uint8)
        cv2.rectangle(template, (5, 5), (35, 35), (255, 255, 255), -1)
        frame = np.zeros((600, 600, 3), dtype=np.uint8)
        scaled = cv2.resize(template, (80, 80), interpolation=cv2.INTER_NEAREST)
        frame[300:380, 400:480] = scaled
        found = kit.match_template(frame, template, [300, 250, 300, 300], [0.5, 0.7, 1.0, 1.5, 2.0])
        self.assertGreaterEqual(found["score"], 0.9)
        self.assertEqual(found["scale"], 2.0)


class ResolveLayersTests(unittest.TestCase):
    def test_resolves_absolute_times(self):
        timeline = {"shots": [{"id": "ep02_s001", "start": 10.0}, {"id": "ep02_s002", "start": 14.0}]}
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "label.png"
            image.write_bytes(b"png")
            spec = {"layers": [{"shot": "ep02_s002", "image": "label.png",
                                "quad": [[0, 0], [10, 0], [10, 10], [0, 10]],
                                "start": 0.5, "end": 1.5}]}
            layers = kit.resolve_layers(spec, timeline, Path(tmp))
        self.assertEqual(layers[0]["start"], 14.5)
        self.assertEqual(layers[0]["end"], 15.5)
        self.assertEqual(layers[0]["opacity"], 1.0)


if __name__ == "__main__":
    unittest.main()