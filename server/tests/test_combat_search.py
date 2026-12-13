"""Search contract with real public combat transitions and controlled network outputs."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_coop_combat as combat
from spire import schema as S
from spire.combat_search import Node, eligible, policy
from spire.lookahead import Lookahead
from spire.projection import Unsupported


class SearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        combat.TestCoopCombat.setUpClass()

    def setUp(self):
        self.fixture = t = combat.TestCoopCombat()
        t.setUp()
        attack = t.vocab.id("enum:IntentType", "Attack")
        moves = np.array([
            [2, 0, attack, 1, 0, 10, 10, -1, -1, 0, 1, 0, 2, 2, 5000, 8, 1],
            [2, 0, attack, 1, 0, 10, 17, -1, -1, 0, 1, 1, 2, 2, 5000, 9, 1],
        ], dtype=np.int32)
        t.extra = {S.Table.INTENTS: moves[:1, :10], S.FORECAST_TABLE: moves}
        t.seats[1, S.SeatCol.MAX_ENERGY] = 3
        self.model = SimpleNamespace(vocab=t.vocab, catalog=t.catalog,
                                     forward_batch_with_trunk=self.forward)
        self.actions = [dict(row=i, banned=False, prob=p) for i, p in enumerate([.6, .3, .1])]
        self.values = {10: (.4, .7, .6), 17: (.5, .8, .6)}
        self.calls = 0

    def forward(self, frames, **kwargs):
        self.calls += 1
        self.assertTrue(kwargs["strict_values"])
        values = []
        for frame in frames:
            # Deliberately rank intermediate frames in the opposite order.
            hp = frame.table(S.Table.CREATURES)[:, S.CreatureCol.HP]
            if not frame.gvals[S.G.COMBAT_ROUND]:
                values.append(.01 if hp[2] == 51 else .99)
                continue
            attack = frame.table(S.Table.INTENTS)[0, 6]
            index = 1 if hp[2] == 51 else 2 if hp[1] == 55 else 0
            values.append(self.values[attack][index])
        return None, [np.zeros(f.n_actions) for f in frames], values, None, [None] * len(frames)

    def job(self, **kwargs):
        return Lookahead(self.model, self.fixture.frame(), self.actions, kwargs.pop("mode", "balanced"),
                         search=kwargs.pop("search", True), **kwargs)

    def finish(self, job):
        job.deadline += 5
        for _ in range(30):
            before = self.calls
            report = job.step()
            self.assertLessEqual(self.calls - before, 1)
            if not report["more"]:
                return report["search"]
            self.assertNotIn("choice", report["search"])
        self.fail("search did not finish")

    def test_matched_next_turn_values_can_change_the_action(self):
        job = self.job()
        original = bytes(job.source.payload)
        result = self.finish(job)
        self.assertEqual((result["original"], result["choice"]), (0, 1))
        self.assertEqual(result["sweeps"], 4)
        self.assertGreater(result["choice_mean"], result["policy_mean"])
        self.assertEqual([e.visits for e in job.tree.edges], [4, 4, 4])
        self.assertEqual(result["backups"], 4 * (1 + 2 + 2))
        self.assertGreater(result["cache_hits"], 0)
        self.assertEqual(original, bytes(job.source.payload))
        self.assertEqual(self.actions[0]["row"], 0)

    def test_policy_prior_then_puct_exploration_and_backup(self):
        edges = policy([0, .1, -np.inf])
        self.assertEqual(len(edges), 2)
        node = Node(None, edges, None, None)
        self.assertEqual(node.select().row, 1)
        edges[1].observe(.1)
        self.assertEqual(node.select().row, 0)
        edges[0].observe(.9)
        self.assertEqual(node.select().row, 0)
        for invalid in ([np.nan, .1], [np.inf, .1], [-np.inf]):
            with self.assertRaises(Unsupported):
                policy(invalid)

    def test_no_promotion_on_disagreement_duplicates_or_ties_with_original(self):
        for last in ((.7, .6, .4), self.values[10], (.8, .80001, .6)):
            self.values[17] = last
            result = self.finish(self.job())
            self.assertNotIn("choice", result)
            self.assertIn(result["reason"], ("mixed", "identical", "policy"))

    def test_partial_or_terminal_comparisons_never_back_up(self):
        job = self.job()
        job.depth_limit = 1
        self.assertEqual(self.finish(job)["reason"], "incomplete")
        self.assertEqual(job.paired, [])
        self.fixture.creatures[2, S.CreatureCol.HP] = 9
        job = self.job()
        result = self.finish(job)
        self.assertNotIn("choice", result)
        self.assertEqual(result["reason"], "terminal")
        self.assertEqual(result["endings"], [dict(row=1, outcome="clear", scenario=0, path=[1])])
        self.assertEqual(job.results[1]["outcome"], "clear")
        self.assertEqual(result["backups"], 0)

    def test_clear_after_a_followup_has_a_path_but_no_synthetic_value(self):
        self.fixture.seats[1, S.SeatCol.ENERGY] = 2
        self.fixture.creatures[2, S.CreatureCol.HP] = 9
        def prefer_play(frames, **kwargs):
            _, logits, values, _, samples = self.forward(frames, **kwargs)
            for z in logits:
                z[-1] = 1
            return None, logits, values, None, samples
        self.model.forward_batch_with_trunk = prefer_play
        job = self.job()
        result = self.finish(job)
        self.assertEqual(result["reason"], "terminal")
        self.assertIn(dict(row=2, outcome="clear", scenario=0, path=[2, 1]), result["endings"])
        self.assertNotIn("choice", result)
        self.assertEqual(result["backups"], 0)

    def test_search_session_isolated_and_cancelled_by_fresh_observation(self):
        from copy import deepcopy
        from test_server import _build_tiny_engine

        t = self.fixture
        engine = _build_tiny_engine(vocab=t.vocab, catalog=t.catalog, forecast=True, calc=True)
        frame = t.frame()
        req = dict(op="infer", id=9, game="test", combat_search=True, lookahead="deep")
        reply = engine.handle_request(req, frame.payload)
        original = deepcopy(reply)
        state = engine.games["test"]
        history = state.history.data.copy()
        pending = state.pending_recommended
        poll = dict(op="lookahead", id=9)
        result = engine.handle_request(poll, b"")
        self.assertTrue(result["more"])
        self.assertGreater(result["search"]["nodes"], 0)
        self.assertNotIn("choice", result["search"])
        self.assertEqual(reply, original)
        self.assertEqual(state.pending_recommended, pending)
        np.testing.assert_array_equal(history, state.history.data)
        engine.handle_request(dict(req, id=10, peek=True, combat_search=False), frame.payload)
        self.assertFalse(engine.handle_request(poll, b"")["ok"])
        self.assertNotIn("search", engine.handle_request(dict(poll, id=10), b""))

    def test_timeout_and_single_sweep(self):
        job = self.job()
        job.deadline = 0
        self.assertNotIn("choice", job.step()["search"])
        self.assertEqual(self.calls, 0)
        job = self.job()
        job.trials = 1
        self.assertEqual(self.finish(job)["reason"], "insufficient")

    def test_opt_in_and_safeguards(self):
        self.assertIsNone(self.job(search=False).tree)
        self.assertIsNone(self.job(mode="fast").tree)
        self.fixture.turn[0, -1] = int(S.TurnFlag.UNKNOWN_INCOMING)
        self.assertIsNone(self.job().tree)
        self.assertTrue(eligible({"status": {"rule_row": None}}))
        for reply in ({"ux_guard_event": "poison_lethal"}, {"character_mismatch": True},
                      {"status": {"cycle_banned": True}}, {"status": {"rule_row": 0}},
                      {"status": {"ux_guard_banned_rows": [1]}}):
            self.assertFalse(eligible(reply))
