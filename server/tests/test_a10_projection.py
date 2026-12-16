"""Small public A10 observations mirroring actions seen in the double-client benchmark."""
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import test_coop_combat as combat
from spire import schema as S
from spire.battle import Battle
from spire.projection import Unsupported, action
from spire.proto import parse_frame
from spire.schema import (CardCol as C, CreatureCol as R, G, IntentCol as I, PowerCol as W,
                          SeatCol as P, Table as T, TurnCol as U, Verb, Zone)


class A10Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        combat.TestCoopCombat.setUpClass()

    def setUp(self):
        self.t = t = combat.TestCoopCombat()
        t.setUp()
        t.nibbit(False, 10)
        t.seats[1, [P.MAX_ENERGY, P.ENERGY, P.BLOCK]] = [3, 3, 0]
        self.v = t.vocab
        self.b = Battle(t.frame(), t.vocab, t.catalog, 1)

    def vars(self, row, **values):
        self.b.vars[id(row)] = [np.array([0, 0, -1, self.v.id("var_name", key), val, val, val, 0],
                                         dtype=np.int32) for key, val in values.items()]

    def card(self, key, i=0):
        row = self.b.cards[i]
        row[C.CARD_ID] = self.v.id("card", key)
        info = self.b.info(row)
        row[C.ENERGY_COST] = info["energy_cost"]
        row[C.KEYWORD_BITS] = int("Exhaust" in info["keywords"])
        self.vars(row, **{k: x["base"] for k, x in info["vars"].items() if x["printed"]})
        return row

    def relic(self, key, **values):
        r = np.array([1, 1, len(self.b.owned), self.v.id("relic", key), 0, 2, 0, -1, 0], dtype=np.int32)
        self.vars(r, **values)
        self.b.owned[key] = r
        self.b.tables[T.RELICS].append(r)
        return r

    def test_slippery_caps_unblocked_hits_and_does_not_renew(self):
        b = self.b
        b.grant(2, "SLIPPERY_POWER", 2)
        b.units[2][R.BLOCK] = 7
        b.hit(2, 6)
        self.assertEqual(b.amount(2, "SLIPPERY_POWER"), 2)
        b.hit(2, 6, 3)
        self.assertEqual((b.units[2][R.HP], b.units[2][R.BLOCK]), (52, 0))
        self.assertEqual(b.amount(2, "SLIPPERY_POWER"), 0)
        b.hit(2, 6)
        self.assertEqual(b.units[2][R.HP], 46)

    def test_dismantle_with_vulnerable_and_one_slippery(self):
        b = self.b
        self.card("DISMANTLE")
        b.grant(2, "VULNERABLE_POWER", 2)
        b.grant(2, "SLIPPERY_POWER", 1)
        b.rebuild()
        self.assertEqual(b.values(b.cards[0], 2)["Damage"], 1)
        b.project(1)
        self.assertEqual(b.units[2][R.HP], 47)  # capped first hit, full second hit

    def test_fan_replaces_orichalcum_and_plating_ticks_once(self):
        b = self.b
        self.relic("ORNAMENTAL_FAN", Cards=3, Block=4)
        self.relic("ORICHALCUM", Block=6)
        b.grant(1, "PLATING_POWER", 4)
        self.vars(b.power(1, "PLATING_POWER"), Decrement=1)
        b.me[P.ATTACKS_PLAYED_TURN] = 2
        b.turn[U.END_BLOCK] = 10
        before = b.finish()
        after = Battle(before, self.v, self.t.catalog, 0).project(1)
        self.assertEqual(tuple(after.turn[0, [U.BLOCK, U.END_BLOCK]]), (4, 4))
        nxt = Battle(after, self.v, self.t.catalog, 0)
        nxt.project(0)
        self.assertEqual(nxt.amount(1, "PLATING_POWER"), 3)
        self.assertEqual(nxt.turn[U.END_BLOCK], 9)

    def test_setup_strike_only_boosts_its_owner_until_next_turn(self):
        b = self.b
        self.card("SETUP_STRIKE")
        b.grant(1, "STRENGTH_POWER", 1)
        b.project(1)
        self.assertEqual((b.amount(1, "STRENGTH_POWER"), b.amount(2, "STRENGTH_POWER")), (4, 0))
        b.advance()
        b.rebuild()
        self.assertEqual(b.amount(1, "STRENGTH_POWER"), 1)
        self.assertIsNone(b.power(1, "SETUP_STRIKE_POWER"))

    def test_predator_and_pyre_next_turn(self):
        b = self.b
        self.card("PREDATOR")
        for _ in range(8):
            b.merge(b.cards[1], Zone.DRAW)
        b.grant(1, "PYRE_POWER", 1)
        b.project(1)
        b.advance()
        b.rebuild()
        self.assertEqual((b.me[P.HAND_COUNT], b.me[P.ENERGY]), (7, 4))
        self.assertIsNone(b.power(1, "DRAW_CARDS_NEXT_TURN_POWER"))

    def test_slimed_exhaust_draw_and_block(self):
        b = self.b
        self.card("SLIMED", 1)
        b.merge(b.cards[0], Zone.DRAW)
        b.grant(1, "FEEL_NO_PAIN_POWER", 3)
        b.project(2)
        self.assertEqual((b.me[P.EXHAUST_COUNT], b.me[P.HAND_COUNT], b.me[P.BLOCK]), (1, 2, 3))
        self.assertEqual((b.me[P.SKILLS_PLAYED_TURN], b.me[P.CARDS_PLAYED_TURN]), (0, 1))

    def test_anger_copy_and_stomp_discount(self):
        b = self.b
        self.card("ANGER")
        stomp = self.card("STOMP", 1)
        b.project(1)
        self.assertEqual((b.me[P.DISCARD_COUNT], stomp[C.ENERGY_COST]), (2, 2))

    def test_vantom_buff_requires_exact_a10_move_and_weak(self):
        t = self.t
        t.nibbit(True, 10)
        t.creatures[2, R.MODEL_ID] = self.v.id("monster", "VANTOM")
        nxt = t.extra[S.FORECAST_TABLE][0]
        nxt[S.ForecastCol.MOVE_ORD] = 0
        nxt[I.DMG_SEAT1] = 8
        b = Battle(t.frame(), self.v, t.catalog, 0)
        b.grant(2, "WEAK_POWER", 4)
        b = Battle(b.finish(), self.v, t.catalog, 0)
        frame = b.project(0)
        parse_frame(frame.payload, verify_hashes=True)
        self.assertEqual((b.amount(2, "STRENGTH_POWER"), b.incoming()), (2, 7))
        t.g[G.ASCENSION] = 9
        with self.assertRaises(Unsupported):
            Battle(t.frame(), self.v, t.catalog, 0).project(0)

    def test_vantom_wounds_and_slime_status_stay_distinct(self):
        b = self.b
        intent = b.tables[T.INTENTS][1]
        intent[I.INTENT_TYPE] = self.v.id("enum:IntentType", "StatusCard")
        intent[I.CARD_COUNT] = 3
        b.units[2][R.MODEL_ID] = self.v.id("monster", "VANTOM")
        b.enemy_move(2, b.ext(S.FORECAST_TABLE))
        b.units[2][R.MODEL_ID] = self.v.id("monster", "LEAF_SLIME_S")
        b.tables[T.INTENTS] = [intent]
        intent[I.CARD_COUNT] = 1
        b.enemy_move(2, b.ext(S.FORECAST_TABLE))
        self.assertEqual({self.v.name("card", int(r[C.CARD_ID])): int(r[C.COUNT])
                          for r in b.cards if r[C.ZONE] == Zone.DISCARD}, {"WOUND": 3, "SLIMED": 1})

    def test_potion_single_and_total_are_one_effect(self):
        for key, target, best, total, expected in (
            ("EXPLOSIVE_AMPOULE", -1, 10, 20, (50, 50)),
            ("FIRE_POTION", 2, 20, 20, (40, 60)),
        ):
            b = self.b = Battle(self.t.frame(), self.v, self.t.catalog, 0)
            b.units.append(b.units[2].copy())
            b.enemies.append(3)
            pot = np.array([1, 1, 0, self.v.id("potion", key), 3, -1, 0])
            self.vars(pot, Damage=best)
            b.tables[T.POTIONS].append(pot)
            row = np.zeros((1, len(S.PotCalcCol)), dtype=np.int32)
            row[0, [1, 2, 3, -1]] = 2, best, total, int(S.PotCalcFlag.DETERMINISTIC_EXACT)
            b.extra[S.POT_CALC_TABLE] = row
            b.potion(action(Verb.USE_POTION, 1, T.POTIONS, 0, target))
            self.assertEqual(tuple(b.units[i][R.HP] for i in b.enemies), expected)

    def test_teammate_potion_targets_and_unknown_choices(self):
        for key, field, amount in (("BLOCK_POTION", S.PotCalcCol.BLOCK_GAIN, 12),
                                   ("ENERGY_POTION", S.PotCalcCol.ENERGY_GAIN, 2)):
            b = Battle(self.t.frame(), self.v, self.t.catalog, 0)
            b.tables[T.POTIONS].append(np.array([1, 1, 0, self.v.id("potion", key), 3, -1, 0]))
            calc = np.zeros((1, len(S.PotCalcCol)), dtype=np.int32)
            calc[0, field] = amount
            b.extra[S.POT_CALC_TABLE] = calc
            use = action(Verb.USE_POTION, 1, T.POTIONS, 0, 0)
            with self.assertRaises(Unsupported):
                b.potion(use)
            calc[0, -1] = int(S.PotCalcFlag.DETERMINISTIC_EXACT)
            b.potion(use)
            self.assertFalse(b.tables[T.POTIONS])
            self.assertEqual((b.hero[R.BLOCK], b.me[P.ENERGY]), (0, 3))
            self.assertEqual(b.tables[T.SEATS][0][P.BLOCK if key == "BLOCK_POTION" else P.ENERGY], amount)

    def test_killing_one_enemy_preserves_live_forecast(self):
        b = self.b
        b.units.append(b.units[2].copy())
        b.enemies.append(3)
        b.extra[S.FORECAST_TABLE] = np.repeat(b.ext(S.FORECAST_TABLE), 2, axis=0)
        b.extra[S.FORECAST_TABLE][1, 0] = 3
        b.hit(3, 60)
        b.rebuild()
        self.assertEqual(b.ext(S.FORECAST_TABLE)[:, 0].tolist(), [2])

    def test_demonic_shield_targets_ally_and_pays_before_exhaust(self):
        b = self.b
        self.card("DEMONIC_SHIELD")
        b.actions[1][S.ActionCol.TGT_ROW] = 0
        b.hero[R.BLOCK] = 8
        b.grant(1, "FEEL_NO_PAIN_POWER", 3)
        b.project(1)
        self.assertEqual((b.me[P.HP], b.me[P.BLOCK]), (59, 11))
        self.assertEqual((b.units[0][R.BLOCK], b.tables[T.SEATS][0][P.BLOCK]), (8, 8))

    def test_expertise_retains_cards_but_not_ethereal(self):
        b = self.b
        self.card("EXPERTISE", 1)
        for _ in range(10):
            b.merge(b.cards[0], Zone.DRAW)
        b.project(2)
        self.assertEqual(b.me[P.HAND_COUNT], 3)
        b.cards[0][C.KEYWORD_BITS] = 2
        b.advance()
        b.rebuild()
        self.assertEqual((b.me[P.HAND_COUNT], b.me[P.EXHAUST_COUNT]), (7, 1))
        self.assertEqual(b.amount(1, "RETAIN_HAND_POWER"), 0)

    def test_relax_bonus_expires_and_demon_form_is_delayed(self):
        b = self.b
        self.card("RELAX", 1)
        b.project(2)
        self.assertEqual((b.me[P.ENERGY], b.me[P.BLOCK]), (0, 16))
        b.advance()
        b.rebuild()
        self.assertEqual(b.me[P.ENERGY], 5)
        self.assertEqual(b.amount(1, "ENERGY_NEXT_TURN_POWER"), 0)
        self.b = b = Battle(self.t.frame(), self.v, self.t.catalog, 0)
        self.card("DEMON_FORM", 1)
        b.project(2)
        self.assertEqual(b.amount(1, "STRENGTH_POWER"), 0)
        b.advance()
        self.assertEqual(b.amount(1, "STRENGTH_POWER"), 3)

    def test_playing_toxic_removes_end_damage(self):
        b = self.b
        self.card("TOXIC", 1)
        b.turn[U.END_DMG] = 5
        b.turn[U.HP_LOSS_NOW] = 11
        nxt = Battle(b.finish(), self.v, self.t.catalog, 0).project(2)
        self.assertEqual((nxt.turn[0, U.END_DMG], nxt.turn[0, U.HP_LOSS_NOW]), (0, 6))

    def test_territorial_growth_respects_expiring_weak(self):
        b = self.b
        b.units[2][R.MODEL_ID] = self.v.id("monster", "BYRDONIS")
        b.tables[T.INTENTS] = b.tables[T.INTENTS][:1]
        b.grant(2, "TERRITORIAL_POWER", 1)
        b.grant(2, "WEAK_POWER", 1)
        b.grant(2, "STRENGTH_POWER", 1)
        next_move = b.ext(S.FORECAST_TABLE)[0].copy()
        next_move[I.INTENT_TYPE] = self.v.id("enum:IntentType", "Attack")
        next_move[I.DMG_SEAT1], next_move[I.HITS] = 15, 1
        next_move[S.ForecastCol.SHOWN_ORD], next_move[S.ForecastCol.MOVE_ORD] = 1, 0
        b.enemy_move(2, [next_move])
        self.assertEqual(next_move[I.DMG_SEAT1], 21)
        self.assertEqual(b.amount(2, "STRENGTH_POWER"), 2)

    def test_infested_zero_stacks_are_not_a_clear(self):
        b = self.b
        b.grant(2, "INFESTED_POWER", 1)
        b.power(2, "INFESTED_POWER")[W.AMOUNT] = 0
        b.rebuild()
        with self.assertRaises(Unsupported):
            b.hit(2, 100)
