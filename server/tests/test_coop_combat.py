"""Exercise the co-op combat guard with the wire format and the shipped vocabulary."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
from test_server import _build_tiny_engine, _pack_obs_frame
from spire import schema as S
from spire.coop_combat import suggest
from spire.proto import parse_frame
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
        return parse_frame(_pack_obs_frame(
            vocab_hash=self.vocab.hash, catalog_hash=self.catalog.hash,
            powers=self.powers, relics=self.relics, include_forecast=True, include_calc=True,
            include_struct_ref=bool(self.extra), include_public_v2=bool(self.extra),
            include_calc5=bool(self.extra), include_calc6=bool(self.extra),
            global_overrides=self.g, table_overrides={
                S.Table.SEATS: self.seats, S.Table.CREATURES: self.creatures, S.Table.CARDS: self.cards,
                S.Table.ACTIONS: self.actions, S.Table.VARS: self.vars,
                S.TURN_TABLE: self.turn, S.FOE_TABLE: self.foe, **self.extra,
            },
        ))

    def guard(self, top=0, banned=()):
        ranked = [{"row": i, "banned": i in banned} for i in sorted(range(3), key=lambda i: i != top)]
        result = suggest(self.frame(), self.vocab, ranked)
        return (result["row"], result["reason"]) if result else None

    def test_idle_or_covered_guest_and_free_attack(self):
        self.assertEqual(self.guard(), (1, "use_attack"))
        self.assertEqual(self.guard(2), (1, "covered"))
        self.assertIsNone(self.guard(1))
        self.assertIsNone(self.guard(banned=(1,)))
        self.seats[1, S.SeatCol.ENERGY] = 0
        self.assertIsNone(self.guard())
        self.cards[0, S.CardCol.ENERGY_COST] = 0
        self.assertEqual(self.guard(), (1, "use_attack"))
        self.vars[1, S.VarCol.SHOWN] = 0
        self.assertIsNone(self.guard())

    def test_incoming_damage_and_last_enemy_lethal(self):
        self.turn[0, S.TurnCol.HP_LOSS_NOW] = 8
        self.assertEqual(self.guard(), (2, "prevent_loss"))
        self.assertIsNone(self.guard(2))
        self.foe[0, S.FoeCol.FLAGS] = S.FoeFlag.KILL
        self.foe[0, S.FoeCol.DMG_REACHABLE] = 100
        self.assertIsNone(self.guard(2))  # whole-hand lethal does not make this Strike lethal
        self.creatures[2, S.CreatureCol.HP] = self.foe[0, S.FoeCol.TO_KILL] = 9
        self.assertEqual(self.guard(2), (1, "finish"))
        self.foe[0, S.FoeCol.FLAGS] |= S.FoeFlag.GUARDED
        self.assertIsNone(self.guard(2))

    def test_pressure_requires_health_low_loss_and_no_previous_attack(self):
        self.turn[0, S.TurnCol.HP_LOSS_NOW] = 2
        self.assertIsNone(self.guard(2))
        self.g[S.G.ROOM_TYPE] = self.vocab.id("enum:RoomType", "Boss")
        self.assertEqual(self.guard(2), (1, "pressure"))
        self.assertEqual(self.guard(), (1, "pressure"))
        self.seats[1, S.SeatCol.ENERGY] = 2
        self.assertIsNone(self.guard(2))
        self.assertEqual(self.guard(), (2, "prevent_loss"))
        self.seats[1, S.SeatCol.ENERGY] = 1
        self.seats[1, S.SeatCol.ATTACKS_PLAYED_TURN] = 1
        self.assertIsNone(self.guard(2))
        self.seats[1, S.SeatCol.ATTACKS_PLAYED_TURN] = 0
        self.turn[0, S.TurnCol.HP_LOSS_NOW] = 3
        self.assertIsNone(self.guard(2))
        self.turn[0, S.TurnCol.HP_LOSS_NOW] = 1
        self.turn[0, S.TurnCol.HP] = 18
        self.assertIsNone(self.guard(2))

    def test_skip_passive_kills_and_special_foes(self):
        for table, cols, risk in [
            (S.PUB_FOE_PASSIVE_TABLE, S.PubFoePassiveCol, S.PubFoePassiveFlag.DIES_BEFORE_ENEMY_ACTS_NOW),
            (S.FOE_CALC5_TABLE, S.FoeCalc5Col, S.FoeCalc5Flag.DIRECT_KILL_DEALS_HP_LOSS),
            (S.FOE_CALC6_TABLE, S.FoeCalc6Col, S.FoeCalc6Flag.WOULD_REVIVE_OR_PHASE),
            (S.FOE_CALC6_TABLE, S.FoeCalc6Col, S.FoeCalc6Flag.PARTNER_DEATH_ENRAGES),
        ]:
            rows = np.zeros((1, len(cols)), dtype=np.int32)
            rows[0, cols.OWNER_ROW] = 2
            self.extra = {table: rows}
            self.assertEqual(self.guard(), (1, "use_attack"))
            rows[0, cols.FLAGS] = risk
            self.assertIsNone(self.guard(), risk)

    def test_channel_attacks_require_an_empty_slot(self):
        self.seats[1, S.SeatCol.CHARACTER_ID] = self.vocab.id("character", "DEFECT")
        self.seats[1, S.SeatCol.ORB_CAPACITY] = 1
        self.cards[0, S.CardCol.CARD_ID] = self.vocab.id("card", "BALL_LIGHTNING")
        self.assertEqual(self.guard(), (1, "use_attack"))
        self.extra[S.Table.ORBS] = np.array([[1, 0, self.vocab.id("orb", "DARK_ORB"), 6, 48]], dtype=np.int32)
        self.assertIsNone(self.guard())

    def test_skip_risky_plays(self):
        for target, name in [(2, "THORNS_POWER"), (2, "REFLECT_POWER"), (2, "ASLEEP_POWER"),
                             (1, "BARRICADE_POWER"), (2, "EXPLOSIVE_POWER")]:
            self.powers = [(target, self.vocab.id("power", name), 3)]
            self.assertIsNone(self.guard(), name)
        self.powers = []
        self.relics = [(S.ItemZone.OWNED, 1, self.vocab.id("relic", "ICE_CREAM"), 0)]
        self.assertIsNone(self.guard())
        self.relics = []
        self.creatures[2, S.CreatureCol.POISON_NEXT_TURN] = 60
        self.assertIsNone(self.guard())
        self.creatures[2, S.CreatureCol.POISON_NEXT_TURN] = 0
        self.cards[0, S.CardCol.CARD_ID] = self.vocab.id("card", "HEMOKINESIS")
        self.assertIsNone(self.guard())

    def test_no_foreign_or_uncertain_actions(self):
        for col, val in [(S.G.N_SEATS, 1), (S.G.VIEW_SEAT, 0), (S.G.VIEW_MODE, 0), (S.G.KIND, S.Kind.CARD_SELECT)]:
            self.g[col] = val
            self.assertIsNone(self.guard())
            del self.g[col]
        self.turn[0, S.TurnCol.FLAGS] = S.TurnFlag.UNKNOWN_INCOMING
        self.assertIsNone(self.guard())
        self.turn[0, S.TurnCol.FLAGS] = 0
        for col, val in [(S.ActionCol.SEAT, 0), (S.ActionCol.TGT_ROW, 0), (S.ActionCol.SRC_ROW, -1)]:
            before = self.actions[1, col]
            self.actions[1, col] = val
            self.assertIsNone(self.guard())
            self.actions[1, col] = before

    def test_infer_preserves_model_scores_and_peek_history(self):
        engine = _build_tiny_engine(vocab=self.vocab, catalog=self.catalog, forecast=True, calc=True)
        model = engine.model
        forward = model.net.forward

        def pass_first(batch):
            out = forward(batch)
            out["logits"][0, 0] = 20
            model.raw_score_box[0].view(-1)[0] = 20
            return out

        with patch.object(model.net, "forward", side_effect=pass_first):
            reply = engine.infer(req_id=1, game="party", frame_bytes=self.frame().payload)
            self.assertEqual(reply["actions"][0]["row"], 0)
            self.assertEqual(reply["coop_combat"]["row"], 1)
            self.turn[0, S.TurnCol.HP_LOSS_NOW] = 5
            refresh = engine.infer(req_id=2, game="party", frame_bytes=self.frame().payload, peek=True)
            self.assertEqual(refresh["coop_combat"]["row"], 2)
            self.assertFalse(refresh["trackers_reset"])
            self.assertEqual(engine._get_game("party").pending_frame.turn[0, S.TurnCol.HP_LOSS_NOW], 0)
            engine.set_ux_guard_enabled(False)
            raw = engine.infer(req_id=3, game="raw", frame_bytes=self.frame().payload)
            self.assertNotIn("coop_combat", raw)
