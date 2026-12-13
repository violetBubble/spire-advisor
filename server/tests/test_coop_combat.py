"""Exercise public combat projections with the wire format and the shipped vocabulary."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
from test_server import _pack_obs_frame
from spire import schema as S
from spire.proto import parse_frame
from spire.battle import Battle, Unsupported, outlook
from spire.vocab import Catalog, Vocab


class TestCoopCombat(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base = _HERE.parents[1] / "vocab"
        cls.vocab = Vocab.load(base / "vocab.json")
        cls.catalog = Catalog.load(base / "catalog.json", cls.vocab)

    def setUp(self):
        # A guest with 1 energy, a Strike and a Defend. The host has no energy.
        self.g = {S.G.VIEW_MODE: 1, S.G.VIEW_SEAT: 1, S.G.ACTING_SEAT: 1}
        self.seats = np.zeros((2, len(S.SeatCol)), dtype=np.int32)
        self.seats[:, S.SeatCol.SEAT] = [0, 1]
        self.seats[:, S.SeatCol.CREATURE_ROW] = [0, 1]
        self.seats[:, S.SeatCol.CHARACTER_ID] = self.vocab.ids("character", ["IRONCLAD", "SILENT"])
        self.seats[:, [S.SeatCol.ALIVE, S.SeatCol.HP, S.SeatCol.MAX_HP]] = [1, 60, 70]
        self.seats[1, [S.SeatCol.PRIVATE_VISIBLE, S.SeatCol.ENERGY, S.SeatCol.HAND_COUNT]] = [1, 1, 2]
        self.creatures = np.zeros((3, len(S.CreatureCol)), dtype=np.int32)
        self.creatures[:, S.CreatureCol.SEAT] = [0, 1, -1]
        self.creatures[:, S.CreatureCol.KIND] = [S.CreatureKind.PLAYER, S.CreatureKind.PLAYER, S.CreatureKind.ENEMY]
        self.creatures[:, [S.CreatureCol.ALIVE, S.CreatureCol.HITTABLE, S.CreatureCol.HP]] = [1, 1, 60]
        self.cards = np.zeros((2, len(S.CardCol)), dtype=np.int32)
        self.cards[:, [S.CardCol.ZONE, S.CardCol.SEAT, S.CardCol.ENERGY_COST, S.CardCol.COUNT,
                       S.CardCol.HAND_FLAGS, S.CardCol.LINK_ROW]] = [S.Zone.HAND, 1, 1, 1, S.HandFlag.CAN_PLAY, -1]
        self.cards[:, S.CardCol.CARD_ID] = self.vocab.ids("card", ["STRIKE_SILENT", "DEFEND_SILENT"])
        self.cards[:, S.CardCol.POS] = [0, 1]
        self.cards[:, S.CardCol.VAR_OFF] = [0, 2]
        self.cards[:, S.CardCol.VAR_CNT] = [2, 1]
        dmg, block = self.vocab.ids("var_name", ["Damage", "Block"])
        self.vars = np.array([
            [S.Table.CARDS, 0, -1, dmg, 6, 6, 6, 0],
            [S.Table.CARDS, 0, 2, dmg, 9, 6, 6, 0],
            [S.Table.CARDS, 1, -1, block, 5, 5, 5, 0],
        ], dtype=np.int32)
        self.actions = np.array([
            [S.Verb.END_TURN, 1, -1, -1, -1, 0, 0],
            [S.Verb.PLAY_CARD, 1, S.Table.CARDS, 0, 2, 0, 0],
            [S.Verb.PLAY_CARD, 1, S.Table.CARDS, 1, -1, 0, 0],
        ], dtype=np.int32)
        self.turn = np.array([[1, 60, 10, 10, 0, 0, 0, 0, 5, 0, 0]], dtype=np.int32)
        self.foe = np.array([[2, 60, 9, 10, 0]], dtype=np.int32)
        self.powers = []
        self.relics = []
        self.extra = {}

    def frame(self):
        calc6 = S.FOE_CALC6_TABLE in self.extra
        return parse_frame(_pack_obs_frame(
            vocab_hash=self.vocab.hash, catalog_hash=self.catalog.hash,
            powers=self.powers, relics=self.relics, include_forecast=True, include_calc=True,
            include_struct_ref=calc6, include_public_v2=calc6,
            include_calc5=calc6, include_calc6=calc6,
            global_overrides=self.g, table_overrides={
                S.Table.SEATS: self.seats, S.Table.CREATURES: self.creatures, S.Table.CARDS: self.cards,
                S.Table.ACTIONS: self.actions, S.Table.VARS: self.vars,
                S.TURN_TABLE: self.turn, S.FOE_TABLE: self.foe, **self.extra,
            },
        ))

    def test_coop_frame_keeps_legal_choices(self):
        self.assertEqual(self.frame().n_actions, 3)

    def test_project_both_actions_independently(self):
        f = self.frame()
        payload = bytes(f.payload)
        strike = Battle(f, self.vocab, self.catalog, 42).project(1)
        block = Battle(f, self.vocab, self.catalog, 42).project(2)
        self.assertEqual(strike.table(S.Table.CREATURES)[2, S.CreatureCol.HP], 51)
        self.assertEqual(block.table(S.Table.SEATS)[1, S.SeatCol.BLOCK], 5)
        self.assertEqual(block.table(S.Table.CREATURES)[2, S.CreatureCol.HP], 60)
        self.assertEqual(strike.table(S.Table.SEATS)[1, S.SeatCol.ENERGY], 0)
        self.assertEqual(strike.n_actions, 1)
        for x in (strike, block):
            parse_frame(x.payload, verify_hashes=True)
        self.assertEqual(payload, bytes(f.payload))

    def test_missing_intent_is_not_zero_damage(self):
        f = self.frame()
        self.assertEqual(outlook(f, self.vocab), [None, None, None])
        with self.assertRaises(Unsupported):
            Battle(f, self.vocab, self.catalog, 42).project(0)

    def nibbit(self, hiss, ascension=0):
        self.g.update({S.G.GAME_MODE: self.vocab.id("enum:GameMode", "Standard"),
                       S.G.ASCENSION: ascension})
        self.creatures[2, S.CreatureCol.MODEL_ID] = self.vocab.id("monster", "NIBBIT")
        atk, guard, buff = self.vocab.ids("enum:IntentType", ["Attack", "Defend", "Buff"])
        first = [2, 0, atk, 1, 0, -1, 12 + int(ascension >= 9), -1, -1, 1]
        second = [[2, 0, atk, 1, 0, -1, 6, -1, -1, 1],
                  [2, 1, guard, 0, 0, -1, -1, -1, -1, 1]]
        third = [2, 0, buff, 0, 0, -1, -1, -1, -1, 1]
        incoming = 0 if hiss else 6
        self.turn[0, [S.TurnCol.BLOCK, S.TurnCol.INCOMING, S.TurnCol.HP_LOSS_NOW]] = 0, incoming, incoming
        nxt = first + [1, 0, 1, 0, 10000, 1, 3] if hiss else third + [1, 0, 1, 0, 10000, 3, 2]
        self.extra = {S.Table.INTENTS: np.array([third] if hiss else second, dtype=np.int32),
                      S.FORECAST_TABLE: np.array([nxt], dtype=np.int32)}

    def test_slice_applies_attack_once_and_replaces_old_block(self):
        for asc, expected in ((0, 10), (8, 12)):
            self.nibbit(False, asc)
            self.creatures[2, S.CreatureCol.BLOCK] = 4
            child = Battle(self.frame(), self.vocab, self.catalog, 0).project(0)
            self.assertEqual(child.table(S.Table.CREATURES)[2, S.CreatureCol.BLOCK], expected)
            self.assertEqual(child.table(S.Table.SEATS)[1, S.SeatCol.HP], 54)
            self.assertEqual(child.turn[0, S.TurnCol.INCOMING], 0)
            parse_frame(child.payload, verify_hashes=True)

    def test_hiss_updates_strength_and_visible_attack_without_mutating_forecast(self):
        for asc, gain, hit in ((0, 2, 14), (8, 2, 14), (9, 3, 16)):
            self.nibbit(True, asc)
            f = self.frame()
            before = f.forecast.copy()
            child = Battle(f, self.vocab, self.catalog, 0).project(0)
            self.assertEqual(child.table(S.Table.SEATS)[1, S.SeatCol.HP], 60)
            self.assertEqual(child.table(S.Table.INTENTS)[0, S.IntentCol.DMG_SEAT0], -1)
            self.assertEqual(child.turn[0, S.TurnCol.INCOMING], hit)
            self.assertEqual(child.turn[0, S.TurnCol.HP_LOSS_NOW], hit)
            power = child.table(S.Table.POWERS)[0]
            self.assertEqual(power[S.PowerCol.APPLIER_ROW], 2)
            self.assertEqual(power[S.PowerCol.POWER_ID], self.vocab.id("power", "STRENGTH_POWER"))
            self.assertEqual(power[S.PowerCol.AMOUNT], gain)
            np.testing.assert_array_equal(f.forecast, before)
            parse_frame(child.payload, verify_hashes=True)

    def test_unknown_buff_never_inherits_hiss_effects(self):
        for col, bad in ((S.ForecastCol.SHOWN_ORD, 2), (S.ForecastCol.DMG_SEAT1, 15),
                         (S.ForecastCol.CLASS, S.ForecastClass.CONDITIONAL)):
            self.nibbit(True)
            self.extra[S.FORECAST_TABLE][0, col] = bad
            with self.assertRaises(Unsupported):
                Battle(self.frame(), self.vocab, self.catalog, 0).project(0)
        self.nibbit(True)
        self.creatures[2, S.CreatureCol.MODEL_ID] = self.vocab.id("monster", "JAW_WORM")
        with self.assertRaises(Unsupported):
            Battle(self.frame(), self.vocab, self.catalog, 0).project(0)

    def test_phase_has_no_synthetic_win(self):
        self.creatures[2, S.CreatureCol.HP] = 9
        self.extra[S.FOE_CALC6_TABLE] = np.array([[2] + [0] * 12 + [int(S.FoeCalc6Flag.WOULD_REVIVE_OR_PHASE)]], dtype=np.int32)
        with self.assertRaises(Unsupported):
            Battle(self.frame(), self.vocab, self.catalog, 42).project(1)

    def test_session_analysis_never_replaces_the_policy(self):
        from copy import deepcopy
        from test_server import _build_tiny_engine
        engine = _build_tiny_engine(vocab=self.vocab, catalog=self.catalog, calc=True, forecast=True)
        session = engine.new_session()
        f = self.frame()
        request = dict(op="infer", id=19, game="offline", lookahead="deep")
        reply = session.handle_request(request, f.payload)
        original = deepcopy(reply)
        state = session.games["offline"]
        hist = state.history.data.copy()
        pending = state.pending_recommended
        self.assertFalse(engine.handle_request({"op": "lookahead", "id": 19}, b"")["ok"])
        self.assertFalse(session.handle_request({"op": "lookahead", "id": 18}, b"")["ok"])
        result = session.handle_request({"op": "lookahead", "id": 19}, b"")
        self.assertTrue(result["ok"])
        self.assertTrue(result["rows"])
        self.assertNotIn("actions", result)
        self.assertNotIn("coop_combat", reply)
        self.assertEqual(original, reply)
        self.assertEqual(state.pending_recommended, pending)
        np.testing.assert_array_equal(hist, state.history.data)
        session.handle_request(dict(request, id=20, peek=True, lookahead="off"), f.payload)
        self.assertFalse(session.handle_request({"op": "lookahead", "id": 19}, b"")["ok"])
        self.assertFalse(session.handle_request({"op": "lookahead", "id": 20}, b"")["ok"])

    def test_expired_job_does_no_model_work(self):
        from types import SimpleNamespace
        from spire.lookahead import Lookahead
        model = SimpleNamespace(vocab=self.vocab, catalog=self.catalog)
        job = Lookahead(model, self.frame(), [dict(row=i, banned=False) for i in range(3)], "balanced")
        job.deadline = 0
        report = job.step()
        self.assertFalse(report["more"])
        self.assertFalse(report["rows"])

    def test_discard_is_a_model_choice(self):
        self.cards[1, S.CardCol.CARD_ID] = self.vocab.id("card", "SURVIVOR")
        self.cards[1, S.CardCol.STAR_COST] = -1
        prompt = Battle(self.frame(), self.vocab, self.catalog, 5).project(2)
        self.assertEqual(prompt.kind_sub, S.CardSelectSub.HAND_DISCARD)
        self.assertEqual(prompt.actions[0, S.ActionCol.VERB], S.Verb.SELECT_CARD)
        next_obs = Battle(prompt, self.vocab, self.catalog, 5).project(0)
        self.assertEqual(next_obs.kind, S.Kind.COMBAT)
        self.assertEqual(next_obs.table(S.Table.SEATS)[1, S.SeatCol.DISCARD_COUNT], 2)
        self.assertEqual(next_obs.table(S.Table.SEATS)[1, S.SeatCol.HAND_COUNT], 0)
        parse_frame(next_obs.payload, verify_hashes=True)

    def test_known_draws_and_multisets(self):
        added = self.cards.copy()
        added[:, [S.CardCol.ZONE, S.CardCol.HAND_FLAGS]] = S.Zone.DRAW, 0
        added[:, S.CardCol.POS] = [-1, 0]
        self.cards = np.vstack([self.cards, added])
        board = Battle(self.frame(), self.vocab, self.catalog, 123)
        board.draw(1)
        self.assertEqual(board.cards[-1][S.CardCol.CARD_ID], self.vocab.id("card", "DEFEND_SILENT"))
        self.assertEqual(board.cards[-1][S.CardCol.ZONE], S.Zone.HAND)
        self.assertEqual(board.cards[2][S.CardCol.COUNT], 1)

    def test_boss_warning_and_stun(self):
        from spire.battle import public_hazards
        spec = np.zeros((1, len(S.FoeCalc6Col)), dtype=np.int32)
        spec[0, [0, 3, -1]] = 2, 55, int(S.FoeCalc6Flag.HAS_STUN_THRESHOLD)
        self.extra[S.FOE_CALC6_TABLE] = spec
        f = self.frame()
        self.assertIn("stun", public_hazards(f))
        child = Battle(f, self.vocab, self.catalog, 1).project(1)
        self.assertEqual(child.table(S.Table.INTENTS)[0, S.IntentCol.INTENT_TYPE],
                         self.vocab.id("enum:IntentType", "Stun"))

    def test_stability_uses_same_scenarios_without_counting_ties(self):
        from types import SimpleNamespace
        from spire.lookahead import Lookahead
        job = Lookahead(SimpleNamespace(vocab=self.vocab, catalog=self.catalog), self.frame(),
                        [dict(row=i, banned=False) for i in (2, 1, 0)], "deep")
        job.results = {i: dict(row=i, value=0.5) for i in job.roots}
        job.paired = [{2: .5, 1: .7, 0: .9}, {2: .6, 1: .5}, {2: .600001, 1: .6}]
        report = job.snapshot()
        self.assertEqual(report["compared"], 2)
        self.assertEqual(report["scenarios"], 3)
        self.assertEqual([r.get("first") for r in report["rows"]], [1, 1, None])

    def test_many_targets_split_between_polls(self):
        from test_server import _build_tiny_engine
        from spire.lookahead import Lookahead, MAX_BATCH
        engine = _build_tiny_engine(vocab=self.vocab, catalog=self.catalog, calc=True, forecast=True)
        self.actions = np.repeat(self.actions[1:2], MAX_BATCH + 2, axis=0)
        rows = [dict(row=i, banned=False) for i in range(len(self.actions))]
        job = Lookahead(engine.model, self.frame(), rows, "deep")
        before = job.step()
        self.assertTrue(before["more"])
        self.assertEqual(len(before["rows"]), MAX_BATCH)
        after = job.step()
        self.assertEqual(len(after["rows"]), len(self.actions))
        self.assertEqual(after["depth"], 1)

    def test_unknown_view_is_rejected(self):
        self.g[S.G.VIEW_SEAT] = 0
        with self.assertRaises(Unsupported):
            Battle(self.frame(), self.vocab, self.catalog, 1)

    def test_interrupted_job_cannot_reenter_the_policy(self):
        from unittest.mock import patch
        from test_server import _build_tiny_engine
        eng = _build_tiny_engine(vocab=self.vocab, catalog=self.catalog, calc=True, forecast=True)
        frame = self.frame()
        request = dict(id=5, game="game", op="infer", lookahead="fast")
        original = eng.handle_request(request, frame.payload)
        with patch.object(eng.model, "forward_batch_with_trunk", side_effect=RuntimeError("test")):
            self.assertFalse(eng.handle_request(dict(id=5, op="lookahead"), b"")["ok"])
        self.assertEqual(original["actions"], eng.games["game"].last_response["actions"])
        self.assertFalse(eng.handle_request(dict(id=5, op="lookahead"), b"")["ok"])
        next_reply = eng.handle_request(dict(request, id=6, peek=True), frame.payload)
        self.assertTrue(next_reply["ok"])
