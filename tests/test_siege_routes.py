import unittest

from coinhunters import siege_routes as r
from coinhunters.targets import pending_updates, render_target


class Routes(unittest.TestCase):
    def test_condos_add_one_map_edge_and_market_does_not(self):
        cells = [
            dict(name=n, rowIndex=i, columnIndex=0)
            for n, i in [("a", 0), ("b", 4), ("c", 8)]
        ]
        shelters = [dict(region=n, isOnMarket=n == "c") for n in ["a", "b", "c"]]
        graph = r.build_graph(cells, shelters, 5400)
        self.assertEqual(graph["a"], {"b": 5400})
        self.assertEqual(graph["b"], {"a": 5400})
        self.assertFalse(graph["c"])

    def test_shortest_path_uses_condo_shortcut(self):
        self.assertEqual(
            r.shortest({"a": {"b": 90, "c": 90}, "b": {"c": 90}, "c": {}}, "a")["c"],
            (90, ["a", "c"]),
        )

    def test_deadline_categories_and_exact_boundary(self):
        self.assertEqual(r.category(180, 120, 400, 100), "possible")
        self.assertEqual(r.category(180, 119, 400, 100), "safe")
        self.assertEqual(r.category(300, 0, 400, 100), "late")
        self.assertEqual(r.category(0, None, 400, 100), "possible")
        self.assertEqual(r.category(None, 0, 400, 100), "late")

    def test_unknown_ak_does_not_borrow_other_players_level(self):
        table = {"ak420:7": 4200, "vaporizer:6": 21600}
        hop, reserve, fallback, estimated = r.durations(
            {"weapon": "vaporizer", "weaponLevel": 6}, table, {}
        )
        self.assertEqual(
            (hop, reserve, fallback, estimated), (5400, 21600, True, False)
        )
        self.assertEqual(
            r.durations({"weapon": "ak420", "weaponLevel": 7}, table, {})[:2],
            (4200, 4200),
        )

    def test_current_level_not_next_level(self):
        table, bases = r.timing_table(
            [
                dict(
                    name="ak420",
                    userLevel=7,
                    level=8,
                    isUserOwn=True,
                    farmTime=70,
                    nextFarmTime=65,
                    base={"farmTime": 150},
                )
            ]
        )
        self.assertEqual(table, {"ak420:7": 4200, "ak420:8": 3900})

    def test_initial_reserve_added_once_to_multistop_route(self):
        graph = {"a": {"b": 90}, "b": {"c": 90}, "c": {}}
        route = r.best_tour(graph, "a", 100, {"b": 250, "c": 350}, 0)
        self.assertEqual(
            [(v["region"], v["seconds"], v["status"]) for v in route],
            [("b", 90, "safe"), ("c", 180, "safe")],
        )

    def test_intermediate_siege_and_deadline_not_just_final(self):
        route = r.best_tour(
            {"a": {"b": 90}, "b": {"c": 90}, "c": {}}, "a", 100, {"b": 100, "c": 350}, 0
        )
        self.assertEqual(
            [(v["region"], v["status"]) for v in route],
            [("b", "possible"), ("c", "safe")],
        )

    def test_tour_can_revisit_junction_without_double_counting(self):
        route = r.best_tour(
            {"a": {"b": 10, "c": 10}, "b": {"a": 10}, "c": {}},
            "a",
            0,
            {"b": 100, "c": 100},
            0,
        )
        self.assertEqual({v["region"] for v in route}, {"b", "c"})
        self.assertEqual(len(route), 2)

    def test_paid_and_special_cells_excluded(self):
        cells = [
            dict(name="a", rowIndex=0, columnIndex=0),
            dict(
                name="b",
                rowIndex=0,
                columnIndex=1,
                require=[{"type": "payment", "huntAmount": 1}],
            ),
        ]
        self.assertFalse(r.build_graph(cells, [], 90)["a"])

    def test_mentions_escape_and_command_routing(self):
        self.assertIn("@alice", r.mention({"name": "alice"}))
        self.assertEqual(r.mention({"name": "<script>"}), "&lt;script&gt;")
        u = {"update_id": 1, "message": {"chat": {"id": 4}, "text": "/sieges@bot"}}

        class State:
            def get(self, k, d):
                return d

        self.assertEqual(pending_updates(State(), [u], 4), [u])
        self.assertFalse(pending_updates(State(), [u], 5))

    def test_unknown_shelters_not_empty_inventory(self):
        snap = {
            "at": 0,
            "lands": [
                {"region": "a", "state": "siege", "siegeEndsAt": "2030-01-01T00:00:00Z"}
            ],
            "members": [
                {"userId": "u", "user": {"name": "alice", "currentRegion": "a"}}
            ],
            "regions": [dict(name="a", rowIndex=0, columnIndex=0)],
            "shelters": {},
            "times": {},
            "bases": {},
        }
        report = r.calculate(snap, now=0)
        self.assertEqual(len(report["targets"]["a"]["unknown"]), 1)
        self.assertFalse(report["targets"]["a"]["safe"])
        self.assertIn("@alice", r.target_html(report, "a"))

    def test_render_target_contains_lists(self):
        def land():
            return {
                "region": "mines",
                "state": "siege",
                "siegeStartAt": "2026-10-05T00:00:00Z",
                "siegeEndsAt": "2099-10-06T00:00:00Z",
                "standings": [
                    {
                        "clan": {"id": "ours", "tag": "TEST"},
                        "damage": 200_000_000,
                        "rank": 2,
                    },
                    {
                        "clan": {"id": "other", "tag": "<enemy>"},
                        "damage": 2_000_000_000,
                        "rank": 1,
                    },
                ],
            }

        def target():
            return {
                "id": "1",
                "region": "mines",
                "base": 3_000_000_000,
                "land": land(),
                "siege_start": land()["siegeStartAt"],
                "message_id": 123,
                "contributions": {},
                "observed_at": "now",
            }

        t = target()
        t["routes"] = {
            "at": 0,
            "total": 1,
            "targets": {
                t["region"]: {
                    "safe": [{"name": "alice"}],
                    "possible": [],
                    "unknown": [],
                    "late": [],
                    "free": False,
                }
            },
        }
        self.assertIn("@alice", render_target(t, {}))


if __name__ == "__main__":
    unittest.main()
