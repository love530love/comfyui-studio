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


class AudioTests(unittest.TestCase):
    """F45: ffmpeg writes a LIST/INFO chunk before `data`, so a fixed 44-byte skip reads
    the comment as PCM. Every case here is measured against a hand-built sine."""

    @staticmethod
    def _pcm(seconds, amp, rate=8000, freq=440.0, silent_from=None):
        import math
        import struct
        out = bytearray()
        for i in range(int(rate * seconds)):
            if silent_from is not None and i >= int(rate * silent_from):
                out += struct.pack("<h", 0)
            else:
                out += struct.pack("<h", int(32767 * amp * math.sin(2 * math.pi * freq * i / rate)))
        return bytes(out)

    @classmethod
    def _wav(cls, tmp, name, pcm, comment=None):
        import struct

        fmt = struct.pack("<HHIIHH", 1, 1, 8000, 16000, 2, 16)
        chunks = b"fmt " + struct.pack("<I", len(fmt)) + fmt
        if comment is not None:
            if len(comment) % 2:
                comment += b"\x00"
            body = b"INFO" + b"ICMT" + struct.pack("<I", len(comment)) + comment
            chunks += b"LIST" + struct.pack("<I", len(body)) + body
        chunks += b"data" + struct.pack("<I", len(pcm)) + pcm
        path = Path(tmp) / name
        path.write_bytes(b"RIFF" + struct.pack("<I", 4 + len(chunks)) + b"WAVE" + chunks)
        return path

    def test_plain_wav_reports_the_real_rms(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._wav(tmp, "plain.wav", self._pcm(1.0, 0.25))
            stats = kit.wav_stats(path)
        self.assertAlmostEqual(stats["rms"], 0.25 / 2 ** 0.5, delta=0.002)
        self.assertAlmostEqual(stats["peak"], 0.25, delta=0.002)
        self.assertAlmostEqual(stats["duration_s"], 1.0, delta=0.01)

    def test_info_chunk_does_not_inflate_rms(self):
        # The exact bug (F45): a comment block ahead of `data` read as PCM swamps a quiet track.
        # Measured on 09_logs/_s018_qc/metrics.json — 0.18238 reported for a 0.00333 track.
        from array import array

        pcm = self._pcm(1.0, 0.004)
        comment = b"major_brand Lavf61.7.100ISFT Lavf61.7.100" * 8
        with tempfile.TemporaryDirectory() as tmp:
            path = self._wav(tmp, "b.wav", pcm, comment=comment)
            stats = kit.wav_stats(path)
            raw = path.read_bytes()[44:]
            naive = array("h")
            naive.frombytes(raw[: (len(raw) // 2) * 2])
            naive_rms = (sum(v * v for v in naive) / len(naive)) ** 0.5 / 32768.0
        self.assertLess(stats["rms"], 0.005)
        self.assertGreater(naive_rms / stats["rms"], 10)

    def test_silence_is_not_loud(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._wav(tmp, "quiet.wav", self._pcm(2.0, 0.001))
            stats = kit.wav_stats(path, loud=0.05)
        self.assertLess(stats["rms"], 0.05)
        self.assertEqual(stats["loud_segments"], [])

    def test_loud_tail_is_reported_as_a_segment(self):
        pcm = self._pcm(2.0, 0.4)
        with tempfile.TemporaryDirectory() as tmp:
            stats = kit.wav_stats(self._wav(tmp, "loud.wav", pcm), loud=0.05)
        self.assertTrue(stats["loud_segments"])
        self.assertLess(stats["loud_segments"][0][0], 0.2)
        self.assertGreater(stats["loud_segments"][-1][1], 1.5)

    def test_loud_segment_closes_when_the_track_goes_quiet(self):
        pcm = self._pcm(2.0, 0.4, silent_from=0.6)
        with tempfile.TemporaryDirectory() as tmp:
            stats = kit.wav_stats(self._wav(tmp, "burst.wav", pcm), loud=0.05)
        self.assertEqual(len(stats["loud_segments"]), 1)
        self.assertLess(stats["loud_segments"][0][0], 0.2)
        self.assertLess(stats["loud_segments"][0][1], 0.9)

    def test_non_wave_file_raises_instead_of_reporting_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.wav"
            path.write_bytes(b"not a wave file at all, definitely longer than forty-four bytes")
            with self.assertRaises(kit.AudioError):
                kit.wav_stats(path)

    def test_row_line_names_the_decode_format(self):
        # F46: a hand-extracted 16 kHz mono track and a native 32 kHz stereo decode of the same mp4
        # give different numbers (s004 peak 0.66818 vs 0.87384). The log has to name which one it is.
        row = {"shot": "ep05_s004", "rms": 0.01572, "peak": 0.87384, "duration_s": 5.152,
               "rate": 32000, "channels": 2, "loud_segments": [[0.7, 0.75]]}
        line = kit.format_audio_row(row)
        self.assertIn("32000Hz/2ch", line)
        self.assertIn("rms=0.01572", line)
        self.assertIn("peak=0.87384", line)
        self.assertIn("[0.7, 0.75]", line)

    def test_quiet_row_line_reports_no_loud_segments(self):
        row = {"shot": "ep05_s018", "rms": 0.0034, "peak": 0.01797, "duration_s": 5.152,
               "rate": 32000, "channels": 2, "loud_segments": []}
        self.assertTrue(kit.format_audio_row(row).endswith("loud=none"))

    def test_missing_video_row_is_marked_not_silence(self):
        line = kit.format_audio_row({"shot": "ep05_s001", "error": "成片缺失 x.mp4"})
        self.assertIn("ep05_s001", line)
        self.assertNotIn("rms=", line)


if __name__ == "__main__":
    unittest.main()