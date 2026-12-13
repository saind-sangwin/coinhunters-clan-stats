import tempfile
import unittest
from pathlib import Path

from coinhunters import contributions as c
from coinhunters.service import State


class ContributionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "state.sqlite3"
        self.state = State(self.path)
        c.schema(self.state)
        self.now = c.timestamp("2026-10-20T12:00:00Z")
        self.roster = {
            "id": "clan",
            "tag": "TEST",
            "members": [
                {"userId": "a", "user": {"name": "Alice"}},
                {"userId": "b", "user": {"name": "Bob"}},
            ],
        }
        c.save_roster(self.state, self.roster, self.now)
        self.state.set("contribution_clan", "clan")

    def tearDown(self):
        self.state.db.close()
        self.tmp.cleanup()

    def event(self, ident="1", **kwargs):
        return dict(
            id=ident,
            createdAt="2026-10-20T10:00:00Z",
            type="contribution",
            currency="coins",
            amount=100,
            actorName="Alice",
            info={},
            **kwargs,
        )

    def save(self, events):
        c.save_ledger(self.state, "clan", events, self.now)

    def text(self, days=7):
        return "\n".join(c.report(self.state, days, now=self.now))

    def test_dedup_and_restart(self):
        self.save([self.event()])
        self.save([self.event()])
        self.state.db.close()
        self.state = State(self.path)
        self.save([self.event()])
        self.assertIn("Казна: 100 монет", self.text())
        self.assertEqual(
            self.state.db.execute(
                "SELECT COUNT(*) FROM contribution_events"
            ).fetchone()[0],
            1,
        )

    def test_period_and_clan_isolation(self):
        old = self.event()
        old["createdAt"] = "2026-10-01T10:00:00Z"
        self.save([old])
        c.save_ledger(self.state, "other", [self.event("2")], self.now)
        self.assertNotIn("Казна: 100 монет", self.text())
        self.assertIn("Казна: 100 монет", self.text(30))

    def test_duplicate_name_is_unresolved(self):
        self.roster["members"][1]["user"]["name"] = "Alice"
        c.save_roster(self.state, self.roster, self.now + 1)
        self.save([self.event()])
        self.assertIn("Событий без однозначного участника: 1", self.text())
        self.assertNotIn("Казна: 100 монет", self.text())

    def test_rename_keeps_stable_identity(self):
        self.save([self.event()])
        self.roster["members"][0]["user"]["name"] = "Alicia"
        c.save_roster(self.state, self.roster, self.now + 1)
        text = self.text()
        self.assertIn("Alicia\nКазна: 100 монет", text)
        self.assertNotIn("Alice\n", text)

    def test_member_without_name(self):
        self.roster["members"][0]["user"]["name"] = None
        c.save_roster(self.state, self.roster, self.now + 1)
        self.assertIn("a\nКазна: 0", self.text())

    def test_payout_recipient_and_internal_xp(self):
        payout = self.event("1")
        payout.update(
            type="distribute", currency="hunt", amount=-5, info={"userId": "b"}
        )
        xp = self.event("2")
        xp.update(
            type="xp:hunt-received",
            currency="xp",
            amount=50,
            actorName="Bob",
            info={"type": "clan:distribute:hunt", "amount": 5},
        )
        self.save([payout, xp])
        text = self.text()
        self.assertIn("XP клана: 0 (от выплат отдельно: 50)", text)
        bob = text.split("Bob\n")[1]
        self.assertIn("Получено: 5 HUNT", bob)
        self.assertNotIn("Получено: 5 HUNT", text.split("Bob\n")[0])

    def test_mission_materials_separate_from_treasury_and_xp(self):
        event = self.event()
        event.update(
            type="mission-contribution",
            amount=1000,
            currency="xp",
            info={
                "points": 2,
                "coins": 20,
                "items": [{"amount": 3, "iconName": "wood"}],
            },
        )
        self.save([event])
        self.assertIn("Миссии: 2 очк. · 20 монет · 3 предм.", self.text())
        self.assertIn("Казна: 0 монет", self.text())
        self.assertIn("XP клана: 0", self.text())

    def test_gap_detection(self):
        self.save([self.event()])
        self.save([self.event("2")])
        self.save([self.event("2")])
        self.assertIn("возможных пропусков: 1", self.text())

    def test_empty_window_flags_possible_gap(self):
        self.save([self.event()])
        self.save([])
        self.assertIn("возможных пропусков: 1", self.text())

    def test_siege_maximum_no_polling_double_count(self):
        data = dict(
            region="circus",
            **{"from": "2026-10-18T10:00:00Z", "to": "2026-10-19T10:00:00Z"},
            attackers=[
                dict(userId="a", name="Alice", clan={"id": "clan"}, damage=100, hits=1),
                dict(userId="b", name="Bob", clan={"id": "other"}, damage=500, hits=3),
            ],
        )
        c.save_siege(self.state, "clan", data, self.now)
        data["attackers"][0].update(damage=200, hits=2)
        c.save_siege(self.state, "clan", data, self.now)
        c.save_siege(self.state, "clan", data, self.now)
        self.assertIn("Осады: 1 · ударов 2 · урон 200", self.text())
        self.assertNotIn("урон 500", self.text())
        self.assertNotIn("урон 200", self.text(1))

    def test_active_siege_then_completion(self):
        data = dict(
            region="circus",
            **{"from": "2026-10-18T10:00:00Z", "to": None},
            attackers=[
                dict(userId="a", name="Alice", clan={"id": "clan"}, damage=100, hits=1)
            ],
        )
        c.save_siege(self.state, "clan", data, self.now)
        self.assertNotIn("урон 100", self.text())
        data["to"] = "2026-10-19T10:00:00Z"
        c.save_siege(self.state, "clan", data, self.now)
        self.assertIn("Осады: 1 · ударов 1 · урон 100", self.text())
