"""Deterministic public projections with the shipped vocabulary and a tiny upstream model."""
import sys
from pathlib import Path
import unittest

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_server import _build_tiny_engine, _pack_obs_frame
from spire import schema as S
from spire.battle import forecast, outlook
from spire.lookahead import Lookahead
from spire.projection import Macro, Unsupported, action
from spire.proto import parse_frame
from spire.schema import G, Table as T, Verb, Zone, CardCol as C, SeatCol as P, OptionCol as O
from spire.vocab import Vocab, Catalog


class PublicMenus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        vdir = HERE.parents[1] / "vocab"
        cls.v = Vocab.load(vdir / "vocab.json")
        cls.catalog = Catalog.load(vdir / "catalog.json", cls.v)
        cls.engine = _build_tiny_engine(vocab=cls.v, catalog=cls.catalog)

    def setUp(self):
        self.seats = np.zeros((1, len(P)), dtype=np.int32)
        self.seats[0, [P.CHARACTER_ID, P.ALIVE, P.HP, P.MAX_HP, P.GOLD, P.DECK_COUNT]] = [
            self.v.id("character", "IRONCLAD"), 1, 32, 80, 120, 4]
        self.cards = np.zeros((2, len(C)), dtype=np.int32)
        self.cards[:, [C.CARD_ID, C.COUNT, C.ENERGY_COST, C.ZONE]] = [
            [self.v.id("card", "STRIKE_IRONCLAD"), 3, 1, Zone.DECK],
            [self.v.id("card", "BASH"), 1, 2, Zone.DECK]]
        self.cards[:, [C.POS, C.STAR_COST, C.LINK_ROW, C.VAR_OFF, C.AUX, C.ENCHANT_AMOUNT]] = -1
        self.opts = np.zeros((1, len(O)), dtype=np.int32)
        self.opts[:, [O.REF_TABLE, O.REF_ROW, O.VAR_OFF, O.PRICE]] = -1
        self.acts = [action(Verb.CHOOSE_OPTION, 0, T.OPTIONS, 0), action(Verb.PROCEED, 0)]

    def frame(self, kind, sub=0, extra=None):
        return parse_frame(_pack_obs_frame(
            vocab_hash=self.v.hash, catalog_hash=self.catalog.hash, kind=kind, kind_sub=sub,
            in_combat=False, creatures=[], table_overrides={
                T.CARDS: self.cards, T.SEATS: self.seats, T.OPTIONS: self.opts,
                T.ACTIONS: np.asarray(self.acts, dtype=np.int32), **(extra or {})}))

    def test_duplicate_reward_or_skip_and_unknown_alternative(self):
        self.cards = np.vstack([self.cards, self.cards[0].copy()])
        self.cards[2, [C.ZONE, C.COUNT, C.POS]] = Zone.OFFER, 1, 0
        self.acts[1] = action(Verb.PICK_OFFER_CARD, 0, T.CARDS, 2)
        self.opts[0, [O.KIND, O.KEY_ID]] = S.OptionKind.CARD_REWARD_ALT, self.v.id("card_reward_alt", "SKIP")
        f = self.frame(S.Kind.CARD_REWARD)
        skip = Macro(f, self.v).project(0)
        take = Macro(f, self.v).project(1)
        self.assertEqual(take.kind, S.Kind.MAP)
        self.assertEqual(take.table(T.SEATS)[0, P.DECK_COUNT], 5)
        self.assertEqual(len(take.table(T.CARDS)), 2)
        self.assertEqual(sum(skip.table(T.CARDS)[:, C.COUNT]), 4)
        self.assertEqual(f.table(T.SEATS)[0, P.DECK_COUNT], 4)
        parse_frame(take.payload, verify_hashes=True)
        self.opts[0, O.KEY_ID] = self.v.id("card_reward_alt", "REROLL")
        with self.assertRaises(Unsupported):
            Macro(self.frame(S.Kind.CARD_REWARD), self.v).project(0)

    def test_rest_range_against_healing_preview(self):
        self.opts = np.vstack([self.opts, self.opts])
        self.opts[:, O.KIND] = S.OptionKind.REST_OPTION
        self.opts[:, O.KEY_ID] = self.v.ids("rest_option", ["SMITH", "HEAL"])
        self.acts[1] = action(Verb.CHOOSE_OPTION, 0, T.OPTIONS, 1)
        heal = self.v.id("var_name", "Heal")
        self.opts[1, [O.VAR_OFF, O.VAR_CNT]] = 0, 1
        f = self.frame(S.Kind.REST, extra={T.VARS: np.array([[T.OPTIONS, 1, -1, heal, 24, 24, 24, 0]], dtype=np.int32)})
        hp = Macro(f, self.v).project(1)
        self.assertEqual(hp.table(T.SEATS)[0, P.HP], 56)
        upgraded = Macro(f, self.v).project(0, 0, self.catalog)
        self.assertEqual(sum(upgraded.table(T.CARDS)[:, C.UPGRADE_LEVEL]), 1)
        self.assertEqual(sum(upgraded.table(T.CARDS)[:, C.COUNT]), 4)
        self.assertIn(9, upgraded.table(T.VARS)[:, S.VarCol.SHOWN])
        report = Lookahead(self.engine.model, f, [dict(row=i, banned=False) for i in (0, 1)], "deep").step()
        self.assertEqual(report["rows"][0]["count"], 2)
        self.assertIn("value", report["rows"][1])

    def test_shop_removal_spends_once_and_isolated(self):
        self.opts[0, [O.KIND, O.PRICE, O.KEY_ID]] = (
            S.OptionKind.SHOP_ENTRY, 75, self.v.id("shop_section", "CARD_REMOVAL"))
        f = self.frame(S.Kind.SHOP)
        child = Macro(f, self.v).project(0, 0, self.catalog)
        self.assertEqual(child.table(T.SEATS)[0, P.GOLD], 45)
        self.assertEqual(child.table(T.SEATS)[0, P.DECK_COUNT], 3)
        self.assertEqual(f.table(T.SEATS)[0, P.GOLD], 120)
        self.opts[0, O.PRICE] = 200
        with self.assertRaises(Unsupported):
            Macro(self.frame(S.Kind.SHOP), self.v).project(0, 0, self.catalog)

    def test_no_guesses_for_random_transform(self):
        self.cards = np.vstack([self.cards, self.cards[0].copy()])
        self.cards[-1, [C.ZONE, C.LINK_ROW]] = Zone.CHOICE, 0
        self.acts[0] = action(Verb.SELECT_CARD, 0, T.CARDS, 2)
        f = self.frame(S.Kind.CARD_SELECT, S.CardSelectSub.DECK_TRANSFORM)
        with self.assertRaises(Unsupported):
            Macro(f, self.v).project(0)
        self.cards = np.vstack([self.cards, self.cards[1].copy()])
        self.cards[-1, [C.ZONE, C.LINK_ROW]] = Zone.PREVIEW, 2
        f = self.frame(S.Kind.CARD_SELECT, S.CardSelectSub.DECK_TRANSFORM)
        self.assertEqual(list(Macro(f, self.v).project(0).table(T.CARDS)[:, C.COUNT]), [2, 2])

    def test_multiple_intents_and_random_groups(self):
        atk, buff, hidden = self.v.ids("enum:IntentType", ["Attack", "Buff", "Hidden"])
        rows = np.asarray([
            [1, 0, atk, 2, 0, 5, -1, -1, -1, 0, 1, 0, 2, 2, 7500, 8, 1],
            [1, 1, buff, 0, 0, -1, -1, -1, -1, 0, 1, 0, 2, 2, 7500, 8, 1],
            [1, 0, atk, 1, 0, 20, -1, -1, -1, 0, 1, 1, 2, 2, 2500, 7, 1],
            [1, 0, hidden, 0, 0, -1, -1, -1, -1, 0, 2, 0, 1, 3, 10000, 6, 1],
        ], dtype=np.int32)
        creatures = np.zeros((2, len(S.CreatureCol)), dtype=np.int32)
        creatures[1, [S.CreatureCol.KIND, S.CreatureCol.ALIVE]] = S.CreatureKind.ENEMY, 1
        frame = parse_frame(_pack_obs_frame(
            vocab_hash=self.v.hash, catalog_hash=self.catalog.hash, include_forecast=True,
            table_overrides={S.FORECAST_TABLE: rows, T.CREATURES: creatures, T.INTENTS: rows[:1, :10]}))
        self.assertEqual(len(forecast(frame, self.v, 1)[1]), 2)
        self.assertEqual(outlook(frame, self.v)[1], dict(low=10, high=20, effects=["Buff"], conditional=True))
        self.assertIsNone(outlook(frame, self.v)[2])

    def test_route_uses_projected_upstream_actions_only(self):
        # A public fork, two children converge at the act boss.
        nodes = np.array([[0, 1, 7, 3, 0, 8], [1, 0, 7, 1, 0, 0], [1, 2, 7, 1, 0, 0],
                          [2, 1, 7, 0, 0, 0], [3, 1, 9, 0, 0, 2]], dtype=np.int32)
        edges = np.array([[0, 1], [0, 2], [1, 3], [2, 3], [3, 4]], dtype=np.int32)
        self.acts = [action(Verb.TRAVEL, 0, T.MAP_NODES, i) for i in (1, 2)]
        f = self.frame(S.Kind.MAP, extra={T.MAP_NODES: nodes, T.MAP_EDGES: edges})
        job = Lookahead(self.engine.model, f, [dict(row=i, banned=False) for i in (1, 0)], "deep")
        report = job.step()
        first = report["rows"]
        while report["more"]:
            report = job.step()
        self.assertEqual(report["rows"], first)
        self.assertEqual(report["route"], [[2, 1], [3, 1]])
        self.assertEqual([r["row"] for r in report["rows"]], [1, 0])
        self.assertEqual(f.table(T.MAP_NODES)[0, S.MapNodeCol.STATE], S.MapNodeState.CURRENT)

    def test_visible_prices_and_gold(self):
        self.opts[0, [O.KIND, O.KEY_ID, O.AMOUNT]] = (
            S.OptionKind.REWARD_ITEM, self.v.id("enum:RewardType", "Gold"), 17)
        f = self.frame(S.Kind.REWARD)
        child = Macro(f, self.v).project(0)
        self.assertEqual(child.table(T.SEATS)[0, P.GOLD], 137)
        # A banned row never becomes a branch.
        job = Lookahead(self.engine.model, f, [dict(row=1, banned=False), dict(row=0, banned=True)], "deep")
        self.assertEqual(job.step()["rows"], [])
