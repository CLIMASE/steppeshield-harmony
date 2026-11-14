"""scripts/build_boundaries.py: simplification keeps real shape (segment distance, not infinite line)."""
import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("build_boundaries", Path(__file__).resolve().parent.parent /
                                              "scripts/build_boundaries.py")
bb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bb)


class Simplify(unittest.TestCase):
    def test_collinear_spur_kept(self):
        # a 20 km spur back along the same line: the infinite-line distance is 0, the segment distance is 20 km
        line = [(80.0, 50.0), (80.3, 50.0), (80.1, 50.0)]
        self.assertEqual(bb.simplify(line), line)

    def test_small_wiggle_dropped_closed_ring_ok(self):
        self.assertEqual(bb.simplify([(80.0, 50.0), (80.1, 50.0003), (80.2, 50.0)]), [(80.0, 50.0), (80.2, 50.0)])
        ring = [(80.0, 50.0), (80.1, 50.0), (80.1, 50.1), (80.0, 50.0)]
        self.assertEqual(bb.simplify(ring), ring)


if __name__ == "__main__":
    unittest.main()
