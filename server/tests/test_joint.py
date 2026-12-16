"""Public-deck team search contracts with observable, deterministic model choices."""
import hashlib
import struct
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import test_coop_combat as combat
from test_server import _build_tiny_engine, _pack_obs_frame
from spire import schema as S
from spire.joint import Joint, decode_hands
from spire.lookahead import Lookahead
from spire.projection import Board, Unsupported, action
from spire.proto import parse_frame
from spire.schema import (G, Kind, Table as T, CreatureCol as R, SeatCol as P, CardCol as C,
                          ActionCol as A, Verb, Zone)


class JointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        combat.TestCoopCombat.setUpClass()

    def setUp(self):
        self.t = t = combat.TestCoopCombat()
        t.setUp()
        t.seats[:, P.MAX_ENERGY] = 3
        t.seats[0, [P.ENERGY, P.DECK_COUNT, P.HAND_COUNT]] = [1, 2, 1]
        t.seats[1, P.DECK_COUNT] = 2
        t.seats[:, P.BLOCK] = 0
        t.turn[0, [2, 7]] = 0, 10
        t.creatures[:, R.MAX_HP] = 70
        atk = t.vocab.id("enum:IntentType", "Attack")
        t.extra[T.INTENTS] = np.array([[2, 0, atk, 1, 0, -1, 10, -1, -1, 1]], dtype=np.int32)
        t.extra[S.FORECAST_TABLE] = np.array([
            [2, 0, atk, 1, 0, -1, 7, -1, -1, 0, 1, 0, 2, 2, 5000, 8, 1],
            [2, 0, atk, 1, 0, -1, 13, -1, -1, 0, 1, 1, 2, 2, 5000, 9, 1]], dtype=np.int32)
        self.actions = [dict(row=i, banned=False, prob=p) for i, p in enumerate([.6, .3, .1])]
        self.models = {i: SimpleNamespace(vocab=t.vocab, catalog=t.catalog,
                                          forward_batch_with_trunk=self.forward) for i in range(2)}
        self.calls = 0
        self.seen = []

    def overview(self, private=False):
        t = self.t
        cards = t.cards.copy()
        cards[:, [C.ZONE, C.SEAT, C.HAND_FLAGS, C.POS]] = [Zone.HAND if private else Zone.DECK, 0, 0, -1]
        cards[:, C.CARD_ID] = t.vocab.ids("card", ["STRIKE_IRONCLAD", "DEFEND_IRONCLAD"])
        cards = np.concatenate([cards, *(cards.copy() for _ in range(len(t.seats) - 2))])
        for i in range(2, len(t.seats)):
            cards[(i - 1) * 2:i * 2, C.SEAT] = i
        seats = t.seats.copy()
        seats[:, P.CREATURE_ROW] = -1
        return parse_frame(_pack_obs_frame(
            vocab_hash=t.vocab.hash, catalog_hash=t.catalog.hash, kind=Kind.MAP, in_combat=False,
            creatures=[], global_overrides=t.g,
            table_overrides={T.SEATS: seats, T.CARDS: cards, T.VARS: t.vars,
                             T.ACTIONS: np.array([action(Verb.PROCEED, 1)])}))

    def forward(self, frames, **kw):
        self.calls += 1
        picks, values = [], []
        for f in frames:
            parse_frame(f.payload, verify_hashes=True)
            seat = int(f.gvals[G.ACTING_SEAT])
            self.assertEqual(seat, f.gvals[G.VIEW_SEAT])
            if f.kind == Kind.COMBAT:
                self.assertTrue(all(r[C.SEAT] == seat for r in f.table(T.CARDS)))
                self.assertEqual(list(f.table(T.SEATS)[:, P.PRIVATE_VISIBLE]), [int(i == seat) for i in range(f.n_seats)])
                hp = f.table(T.CREATURES)[2, R.HP]
                self.seen.append((seat, hp, f.gvals[G.COMBAT_ROUND]))
                if f.gvals[G.COMBAT_ROUND]:
                    # Both seats have been attacked exactly once, not once per actor.
                    self.assertTrue(all(50 <= h <= 55 for h in f.table(T.SEATS)[:, P.HP]))
                values.append(.85 - hp * .01 + .001 * f.table(T.INTENTS)[0, 5 + seat])
            else:
                values.append(.73)
            # The teammate chooses an available attack, else the first card.
            picks.append(next((i for i, a in enumerate(f.actions) if a[A.TGT_ROW] == 2),
                              1 if f.n_actions > 1 else 0) if seat == 0 else 0)
        return picks, [], values, None

    def packet(self, frame, *, replace=None):
        rows, variables = [], []
        for i, seat in enumerate(self.t.seats):
            if i == 1:
                continue
            for pos in range(int(seat[P.HAND_COUNT])):
                idx = pos % 2
                row = self.t.cards[idx].copy()
                row[C.SEAT], row[C.POS] = i, pos
                row[C.CARD_ID] = self.t.vocab.id("card", ("STRIKE_IRONCLAD", "DEFEND_IRONCLAD")[idx])
                if replace:
                    replace(row)
                var = self.t.vars[idx * 2].copy()
                var[S.VarCol.OWNER_ROW] = len(rows)
                variables.append(var)
                rows.append(row)
        data = (struct.pack("<4sii", b"HND1", len(rows), len(variables))
                + np.asarray(rows, dtype="<i4").tobytes()
                + np.asarray(variables, dtype="<i4").tobytes())
        return hashlib.sha256(frame.payload + data).digest() + data

    def job(self, auto=True):
        j = Lookahead(self.models[1], self.t.frame(), self.actions, "balanced", search=auto)
        j.deadline += 4
        return Joint(j, self.overview(), self.models, auto, self.packet(j.source))

    def finish(self, joint):
        for _ in range(40):
            before = self.calls
            result = joint.step()
            self.assertLessEqual(self.calls - before, 1)
            if not result["more"]:
                return result
            self.assertNotIn("choice", result.get("search", {}))
        self.fail("joint report did not terminate")

    def test_sandpit_clock_is_local_only(self):
        from spire.battle import public_hazards
        for remaining in (4, 2):
            self.t.powers = [(2, self.t.vocab.id("power", "SANDPIT_POWER"), remaining)]
            job = Lookahead(self.models[1], self.t.frame(), self.actions, "balanced", search=True)
            self.assertEqual(job.report["sandpit"], remaining)
            with self.assertRaises(Unsupported):
                Joint(job, self.overview(), self.models, True, self.packet(job.source))
        flags = S.FoeCalc5Col.FLAGS
        row = np.zeros(len(S.FoeCalc5Col), dtype=np.int32)
        row[flags] = S.FoeCalc5Flag.IS_SANDPIT_LETHAL_NEXT_TURN
        self.assertEqual(public_hazards(SimpleNamespace(foe_calc5=[row], foe_calc6=None)), ["sandpit"])

    def test_identical_continuations_cannot_override_policy(self):
        result = self.finish(self.job())
        self.assertEqual(result["search"]["reason"], "identical")
        self.assertNotIn("choice", result["search"])

    def test_role_separation_reaction_and_synchronized_next_turn(self):
        # Only different future enemy moves provide independent evidence
        # here. Do not invent a different opening hand to force a choice.
        self.t.extra[S.FORECAST_TABLE][:, S.ForecastCol.PROB] = [1500, 8500]
        j = self.job()
        source = bytes(j.job.source.payload)
        result = self.finish(j)
        self.assertEqual(result["joint"]["reason"], "complete")
        self.assertEqual(result["scenarios"], 2)
        self.assertEqual(result["joint"]["hand_source"], "dealt")
        self.assertIn((0, 51, 0), self.seen)  # ally saw the guest's strike
        self.assertEqual(source, j.job.source.payload)
        for b in j.branches:
            self.assertEqual(len(b.scores), 2)
            self.assertEqual(b.settled[0].table(T.INTENTS)[0, 5], b.settled[1].table(T.INTENTS)[0, 6])
            self.assertEqual(b.settled[0].table(T.CREATURES)[2, R.HP], b.settled[1].table(T.CREATURES)[2, R.HP])
        self.assertNotEqual(j.branches[0].scores, j.branches[len(j.job.legal)].scores)
        self.assertEqual(result["search"].get("choice"), 1)

    def test_display_only_and_timeout(self):
        j = self.job(False)
        self.assertNotIn("search", self.finish(j))
        j = self.job()
        j.job.deadline = 0
        result = self.finish(j)
        self.assertEqual(result["search"]["reason"], "budget")
        self.assertNotIn("choice", result["search"])

    def test_joint_kill_uses_inventory_value_and_keeps_local_board(self):
        self.t.creatures[2, R.HP] = 12
        self.t.seats[0, P.HAND_COUNT] = 2
        j = self.job()
        result = self.finish(j)
        strikes = [b for b in j.branches if b.root == 1]
        self.assertTrue(all(b.cleared for b in strikes))
        self.assertTrue(all(b.scores == [.73, .73] for b in strikes))
        self.assertEqual(result["rows"][1]["clears"], 2)
        self.assertEqual(result["search"]["reason"], "terminal")
        self.assertNotIn("choice", result["search"])
        self.assertEqual(j.job.source.table(T.CREATURES)[2, R.HP], 12)

    def test_no_private_or_stale_deck_and_no_double_turn(self):
        j = self.job()
        with self.assertRaises(Unsupported):
            Joint(j.job, self.overview(True), self.models, True, self.packet(j.job.source))
        self.t.seats[0, P.HP] -= 1
        with self.assertRaises(Unsupported):
            Joint(j.job, self.overview(), self.models, True, self.packet(j.job.source))
        self.t.seats[0, P.READY_TO_END_TURN] = 1
        with self.assertRaises(Unsupported):
            self.job()

    def test_actual_hand_is_fixed_across_samples_and_subtracted_once(self):
        j = self.job()
        f = j.views[0]
        self.assertEqual(f.table(T.SEATS)[1, P.DRAW_COUNT], -1)
        self.assertTrue(all(c[C.SEAT] == 0 for c in f.table(T.CARDS)))
        self.assertEqual(f.turn[0, S.TurnCol.OWNER_ROW], 0)
        by_zone = {r[C.ZONE]: r[C.CARD_ID] for r in f.table(T.CARDS)}
        self.assertEqual(by_zone, {Zone.HAND: self.t.vocab.id("card", "STRIKE_IRONCLAD"),
                                   Zone.DRAW: self.t.vocab.id("card", "DEFEND_IRONCLAD")})
        self.assertEqual(self.finish(j)["joint"]["hand_source"], "dealt")
        self.assertEqual({b.traces[1]["card"] for b in j.branches}, {by_zone[Zone.HAND]})

    def test_generated_duplicate_hand_larger_than_deck_and_modified_cost(self):
        self.t.seats[0, P.HAND_COUNT] = 3
        j = self.job()
        def replace(card):
            card[C.CARD_ID] = self.t.vocab.id("card", "STRIKE_IRONCLAD")
            card[C.ENERGY_COST] = 0
            card[C.UPGRADE_LEVEL] = int(card[C.POS] == 2)
        actual = Joint(j.job, j.overview, self.models, False, self.packet(j.job.source, replace=replace))
        cards = actual.views[0].table(T.CARDS)
        hand = cards[cards[:, C.ZONE] == Zone.HAND]
        self.assertEqual(hand[:, C.UPGRADE_LEVEL].tolist(), [0, 0, 1])
        self.assertEqual(hand[:, C.ENERGY_COST].tolist(), [0, 0, 0])
        self.assertEqual(sum(r[C.COUNT] for r in cards if r[C.ZONE] == Zone.DRAW), 1)

    def test_missing_stale_or_foreign_hands_cannot_be_guessed(self):
        j = self.job()
        src = j.job.source
        packet = self.packet(src)
        for body in [None, b"", packet[:-4], bytes(32) + packet[32:]]:
            with self.assertRaises(Unsupported):
                Joint(j.job, j.overview, self.models, True, body)
        for col, value in ((C.ZONE, Zone.DRAW), (C.SEAT, 1), (C.COUNT, 2), (C.POS, 2)):
            invalid = self.packet(src, replace=lambda r: r.__setitem__(col, value))
            with self.assertRaises(Unsupported):
                decode_hands(src, invalid, self.t.vocab)
        self.t.seats[0, P.ENERGY] += 1
        with self.assertRaises(Unsupported):
            decode_hands(self.t.frame(), packet, self.t.vocab)

    def test_three_and_four_players_share_one_enemy_response(self):
        t = self.t
        for n in (3, 4):
            seat = n - 1
            self.models[seat] = self.models[0]  # duplicate roles keep distinct views
            t.seats = np.vstack([t.seats, t.seats[0]])
            t.creatures = np.vstack([t.creatures, t.creatures[0]])
            t.seats[seat, [P.SEAT, P.CREATURE_ROW]] = [seat, n]
            t.creatures[n, R.SEAT] = seat
            t.seats[seat, P.READY_TO_END_TURN] = int(n == 4)
            j = self.job()
            result = self.finish(j)
            self.assertEqual(result["joint"]["reason"], "complete")
            self.assertEqual(result["joint"]["actors"], [1, 0, 2])
            for b in j.branches:
                self.assertEqual(len(b.scores), n)
                self.assertNotIn(3, [step["seat"] for step in b.traces])
                for i, frame in b.settled.items():
                    self.assertEqual(list(frame.table(T.SEATS)[:, P.READY_TO_END_TURN]), [0] * n)
                    self.assertTrue(all(c[C.SEAT] == i for c in frame.table(T.CARDS)))

    def test_early_ally_replies_are_never_commands(self):
        j = self.job()
        report = j.step()
        self.assertTrue(report["more"])
        self.assertTrue(report["joint"]["responses"])
        self.assertNotIn("choice", report["search"])
        j.job.deadline = 0
        result = self.finish(j)
        self.assertEqual(report["joint"]["responses"], result["joint"]["responses"])
        self.assertNotIn("choice", result["search"])

    def test_extra_wait_only_when_all_roots_are_still_viable(self):
        j = self.job()
        before = j.job.deadline
        first = j.step()
        self.assertEqual(first["budget_ms"], 1000)
        self.assertAlmostEqual(j.job.deadline, before + .5)
        j.branches[0].unsupported = True
        second = j.step()
        self.assertEqual(second["search"]["reason"], "incomplete")
        self.assertEqual(second["budget_ms"], 500)
        self.assertEqual(j.job.deadline, before)
        self.assertNotIn("choice", self.finish(j)["search"])

    def test_protocol_keeps_raw_actions_and_cancels_on_new_input(self):
        e = _build_tiny_engine(vocab=self.t.vocab, catalog=self.t.catalog, calc=True, forecast=True)
        e.model.character = "SILENT"
        f, d = self.t.frame().payload, self.overview().payload
        req = dict(op="infer", game="p", id=43, peek=True)
        raw = e.handle_request(req, f)
        with patch.object(e, "_party_model", return_value=e.model):
            self.assertEqual(e.hello()["joint_hands"], 1)
            for body in (b"", b"broken"):
                req_old = dict(req, joint_size=len(d), lookahead="balanced")
                if body:
                    req_old["joint_hands_size"] = len(body)
                out = e.handle_request(req_old, f + d + body)
                self.assertEqual(raw["actions"], out["actions"])
                self.assertNotIn("joint", e.handle_request(dict(op="lookahead", id=43), b""))
            packet = self.packet(parse_frame(f))
            r = e.handle_request(dict(req, joint_size=len(d), joint_hands_size=len(packet),
                                      lookahead="balanced"), f + d + packet)
            self.assertEqual(raw["actions"], r["actions"])
            result = e.handle_request(dict(op="lookahead", id=43), b"")
            self.assertIn("joint", result)
            e.handle_request(dict(req, id=44), f)
            self.assertFalse(e.handle_request(dict(op="lookahead", id=43), b"")["ok"])
