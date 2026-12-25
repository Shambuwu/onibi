import base64
import struct
import unittest
from companion_frames import FRAMES
from companion_window import Pose, PreviewModel

class CompanionModelTests(unittest.TestCase):
    def test_exact_four_states_cycle(self):
        model = PreviewModel()
        self.assertEqual(model.card.pose, Pose.IDLE)
        self.assertEqual([model.advance().pose for _ in range(4)],
                         [Pose.HAPPY, Pose.ALERT, Pose.THINKING, Pose.IDLE])

    def test_examples_bound_to_existing_demo_engines(self):
        model = PreviewModel()
        self.assertIn("1 trial swap", model.advance().detail)
        self.assertIn("3/3", model.card.detail)
        self.assertIn("2.5", model.advance().detail)
        self.assertIn("Verify access", model.advance().detail)

    def test_original_preview_frames_valid_and_distinct(self):
        self.assertEqual(set(FRAMES), {p.value for p in Pose})
        for frames in FRAMES.values():
            self.assertEqual(len(set(frames)), 3)
            for s in frames:
                data = base64.b64decode(s, validate=True)
                self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
                self.assertEqual(struct.unpack(">II", data[16:24]), (144, 124))
