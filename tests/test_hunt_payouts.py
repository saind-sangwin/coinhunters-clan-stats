import unittest

from coinhunters.hunt_payouts import allocate


class PayoutTests(unittest.TestCase):
    def mission(self, total=17):
        return dict(
            id="mission",
            status="completed",
            completedAt="2026-10-22",
            paidHunt=total,
            progressPoints=3,
            requiredPoints=3,
            contributors=[dict(userId=x, points=1) for x in "cba"],
        )

    def test_conservation_and_batches(self):
        for total in range(1, 101):
            rows = allocate(self.mission(total))
            self.assertEqual(sum(r["amount"] for r in rows), total)
            for r in rows:
                self.assertEqual(sum(r["batches"]), r["amount"])
                self.assertTrue(all(1 <= n <= 5 for n in r["batches"]))

    def test_tie(self):
        self.assertEqual(
            {
                r["user_id"]: r["amount"]
                for r in allocate(self.mission(), gold={"a": 3, "b": 2})
            },
            dict(a=6, b=6, c=5),
        )

    def test_incomplete(self):
        for field, value in [
            ("status", "active"),
            ("paidHunt", 0),
            ("progressPoints", 4),
        ]:
            m = self.mission()
            m[field] = value
            with self.assertRaises(ValueError):
                allocate(m)
