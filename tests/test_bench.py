import random, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "experiments/benchmark"))
import bench
from intelliresearch import demo


class Bench(unittest.TestCase):
    def test_versions_share_claims_and_only_one_is_checked(self):
        r = bench.compare(demo.QUESTION, demo.SOURCES, demo.ScriptedLLM)
        count = lambda arm: sum(len(s["sentences"]) for s in r[arm])
        self.assertEqual((count("off"), count("on")), (4, 3))   # the uncited sentence survives only unchecked
        items = bench.items_for(r, random.Random(1))
        self.assertEqual(sorted(set(sum(items.values(), []))), ["accepted", "off", "on", "rejected"])
        self.assertEqual(items["Growth is expected to continue."], ["off"])
        self.assertEqual(sum("rejected" in v for v in items.values()), 3)
