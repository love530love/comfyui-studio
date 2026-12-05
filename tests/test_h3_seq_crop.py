"""Box clamping: a frame read off a scaled preview lands outside the native frame, and silently cropping
whatever survives produced a "clean" close-up of the wrong object."""
import importlib.util
import unittest
from pathlib import Path

try:
    import cv2
    import numpy as np
except ImportError:  # the script needs both at module scope, so without them nothing here can run
    cv2 = np = None

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "skills" / "short-drama-pipeline" / "scripts" / "h3_seq_crop.py"
needs_cv = unittest.skipIf(cv2 is None or np is None, "cv2/numpy not installed")

if cv2 is not None and np is not None:
    spec = importlib.util.spec_from_file_location("h3_seq_crop_mod", SCRIPT)
    crop_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(crop_mod)
else:
    crop_mod = None


@needs_cv
class ClampBoxTests(unittest.TestCase):
    """Native ep04 geometry is 768 wide by 1344 tall; every bad read below came from that shot."""

    def test_in_bounds_box_passes_through(self):
        box, notes = crop_mod.clamp_box((160, 560, 760, 1120), 768, 1344)
        self.assertEqual(box, (160, 560, 760, 1120))
        self.assertEqual(notes, [])

    def test_display_pixel_box_is_reported_not_swallowed(self):
        # The s018 third read: x1=1490 and y1=1120 aimed at a 768-wide frame.
        box, notes = crop_mod.clamp_box((160, 480, 1490, 2000), 768, 1344)
        self.assertEqual(box, (160, 480, 768, 1344))
        self.assertEqual(notes, ["x1 1490->768", "y1 2000->1344"])

    def test_the_accepted_read_also_overflowed_x(self):
        # 160,480,800,760 was called the correct crop and it did show the label, but x was 32px past the edge.
        box, notes = crop_mod.clamp_box((160, 480, 800, 760), 768, 1344)
        self.assertEqual(box, (160, 480, 768, 760))
        self.assertEqual(notes, ["x1 800->768"])

    def test_negative_corner_is_clamped_to_zero(self):
        box, notes = crop_mod.clamp_box((-40, -10, 500, 500), 768, 1344)
        self.assertEqual(box, (0, 0, 500, 500))
        self.assertEqual(notes, ["x0 -40->0", "y0 -10->0"])

    def test_box_fully_right_of_the_frame_is_empty(self):
        # Display-pixel x on a native frame: nothing survives, so main() must not write a blank image.
        box, _ = crop_mod.clamp_box((1500, 100, 1900, 400), 768, 1344)
        img = np.zeros((1344, 768, 3), dtype=np.uint8)
        self.assertEqual(img[box[1]:box[3], box[0]:box[2]].size, 0)


if __name__ == "__main__":
    unittest.main()
