"""Co-op menu decisions on per-seat public frames."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_server import _build_tiny_engine, _pack_obs_frame
from spire import schema as S
from spire.party import PartyRoute, allocation, eligible, recommend, review_rest
from spire.projection import Macro, Unsupported, action
from spire.proto import parse_frame
from spire.schema import CardCol as C, G, Kind, OptionCol as O, SeatCol as P, Table as T, Verb
from spire.vocab import Catalog, Vocab


class TeamMenus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base = HERE.parents[1] / "vocab"
        cls.v = Vocab.load(base / "vocab.json")
        cls.catalog = Catalog.load(base / "catalog.json", cls.v)

    def setUp(self):
        self.seats = np.zeros((2, len(P)), dtype=np.int32)
        self.seats[:, P.SEAT] = [0, 1]
        self.seats[:, P.CHARACTER_ID] = self.v.ids("character", ["IRONCLAD", "SILENT"])
        self.seats[:, [P.CREATURE_ROW, P.ALIVE, P.HP, P.MAX_HP]] = [-1, 1, 45, 60]
        self.policy = [dict(row=i, banned=False) for i in (0, 1)]

    def frame(self, seat, kind=Kind.MAP, *, reverse=False, reserved=None, potion=False, personal="HEAL", cards=None):
        tables = {T.SEATS: self.seats}
        if cards is not None:
            tables[T.CARDS] = cards
        if kind == Kind.MAP:
            tables[T.MAP_NODES] = np.array([[1, i, 7, S.MapNodeState.REACHABLE, 0, 0] for i in (2, 4)]
                                           + [[2, i, 7, S.MapNodeState.NORMAL, 0, 0] for i in (3, 5)])
            tables[T.MAP_EDGES] = np.array([[0, 2], [0, 3], [1, 2], [1, 3]])
            actions = [action(Verb.TRAVEL, seat, T.MAP_NODES, i) for i in range(2)]
        else:
            opts = np.zeros((2, len(O)), dtype=np.int32)
            opts[:, O.SEAT], opts[:, O.POS] = seat, [0, 1]
            opts[:, [O.REF_TABLE, O.REF_ROW, O.VAR_OFF, O.PRICE]] = -1
            if kind == Kind.TREASURE:
                relics = np.zeros((2, len(S.RelicCol)), dtype=np.int32)
                relics[:, [0, 1]] = seat, S.ItemZone.OFFER
                relics[:, 2], relics[:, 3] = [0, 1], [3, 4]
                tables[T.RELICS] = relics
                opts[:, O.KIND] = S.OptionKind.TREASURE_RELIC
                opts[:, O.REF_TABLE], opts[:, O.REF_ROW] = T.RELICS, [0, 1]
                if reserved is not None:
                    opts[reserved, O.FLAGS] = int(S.OptionFlag.VOTE_SEAT0) << (1 - seat)
            else:
                opts[:, O.KIND] = S.OptionKind.REST_OPTION
                opts[:, O.KEY_ID] = self.v.ids("rest_option", ["MEND", personal])
                if personal == "HEAL":
                    opts[1, [O.VAR_OFF, O.VAR_CNT]] = [0, 1]
                    tables[T.VARS] = np.array([[T.OPTIONS, 1, -1, self.v.id("var_name", "Heal"), 18, 18, 18, 0]])
            tables[T.OPTIONS] = opts
            actions = [action(Verb.CHOOSE_OPTION, seat, T.OPTIONS, i) for i in range(2)]
            if kind == Kind.REST:
                actions[0][S.ActionCol.AUX] = 1 - seat
        if potion:
            tables[T.POTIONS] = np.zeros((1, len(S.PotionCol)), dtype=np.int32)
            actions.insert(0, action(Verb.DISCARD_POTION, seat, T.POTIONS, 0))
        tables[T.ACTIONS] = np.asarray(actions[::-1] if reverse else actions, dtype=np.int32)
        return parse_frame(_pack_obs_frame(
            vocab_hash=self.v.hash, catalog_hash=self.catalog.hash, kind=kind, creatures=[], in_combat=False,
            global_overrides={G.VIEW_MODE: S.ViewMode.SEAT, G.VIEW_SEAT: seat, G.ACTING_SEAT: seat},
            table_overrides={k: a.astype(np.int32) for k, a in tables.items()}))

    def model(self, probabilities):
        class Model:
            vocab = self.v

            def forward_batch_with_trunk(self, frames, **kwargs):
                return [], [np.log(probabilities)], [], None
        return Model()

    def test_team_win_keeps_scoring_both_views_after_death_and_revival(self):
        engine = _build_tiny_engine(vocab=self.v, catalog=self.catalog)
        engine.model.character = "IRONCLAD"

        def value(frames, *, want_g):
            self.assertFalse(want_g)
            frame, = frames
            seat = frame.gvals[G.VIEW_SEAT]
            self.assertEqual(frame.gvals[G.ACTING_SEAT], seat)
            self.assertTrue(np.array_equal(frame.table(T.SEATS), self.seats))
            return [], [], [frame.table(T.SEATS)[seat, P.HP] / 100], None

        with patch.object(engine, "_party_model", return_value=engine.model), \
                patch.object(engine.model, "forward_batch_with_trunk", side_effect=value):
            for step, hp in enumerate(((45, 45), (45, 0), (20, 0), (40, 0), (40, 10), (0, 10))):
                self.seats[:, P.HP] = hp
                self.seats[:, P.ALIVE] = self.seats[:, P.HP] > 0
                frames = [self.frame(i).payload for i in range(2)]
                req = dict(op="team_win", id=step, sizes=list(map(len, frames)))
                result = engine.handle_request(req, b"".join(frames))
                self.assertEqual(result["covered"], 2)
                self.assertEqual(result["id"], step)
                self.assertAlmostEqual(result["pwin"], sum(hp) / 200)
                self.assertNotIn("actions", result)
        self.assertFalse(engine.games)

    def test_map_aligns_coordinates_and_projects_same_next_fork(self):
        frames = [self.frame(0), self.frame(1, reverse=True)]
        models = [self.model([.6, .4]), self.model([.9, .1])]
        for i, f in enumerate(frames):
            pick = recommend(f, self.policy, frames, models)
            self.assertEqual(pick["point"], [1, 4])
            self.assertEqual(pick["row"], 1 - i)
            self.assertAlmostEqual(pick["mean"], .65)
            route = PartyRoute(frames, models, pick["point"], 2000)
            self.assertFalse(route.step()["route"])
            self.assertEqual(route.step()["route"], [[2, 3]])

    def test_relic_assignment_prefers_global_matching_and_honors_votes(self):
        frames = [self.frame(i, Kind.TREASURE) for i in range(2)]
        models = [self.model([.6, .4]), self.model([.95, .05])]
        for i, f in enumerate(frames):
            pick = recommend(f, self.policy, frames, models)
            self.assertEqual(pick["slots"], [1, 0])
            self.assertEqual(pick["row"], 1 - i)
            voted = self.frame(i, Kind.TREASURE, reserved=1 - i)
            self.assertEqual(recommend(voted, self.policy, frames, models)["row"], i)
        self.assertEqual(allocation(np.ones((4, 4)), [None] * 4), [0, 1, 2, 3])
        self.assertEqual(allocation(np.ones((3, 3)), [None, 0, None]), [1, 0, 2])
        with self.assertRaises(Unsupported):
            allocation(np.ones((3, 2)), [None] * 3)

    def test_chest_keeps_personal_pick_when_assignment_and_votes_change(self):
        frames = [self.frame(0, Kind.TREASURE), self.frame(1, Kind.TREASURE, reverse=True)]
        models = [self.model([.93, .07]), self.model([.001, .999])]
        # Row 0 is a potion. The first relic in the room is action row 1.
        policy = [dict(row=i, banned=i == 0) for i in (1, 2, 0)]
        local = self.frame(0, Kind.TREASURE, potion=True)
        plan = recommend(local, policy, frames, models)
        self.assertEqual((plan["original"], plan["row"]), (1, 2))
        self.assertEqual(plan["assignments"], [2, 1])
        self.assertEqual(plan["slots"], [1, 0])
        voted = self.frame(0, Kind.TREASURE, potion=True, reserved=1)
        updated = recommend(voted, policy, frames, models)
        self.assertEqual((updated["original"], updated["row"]), (1, 1))
        self.assertEqual(updated["assignments"], [1, 2])
        self.assertEqual(updated["locked"], [False, True])
        self.assertEqual([a["row"] for a in policy], [1, 2, 0])

    def test_chest_value_compares_whole_inventories_and_falls_back_atomically(self):
        frames = [self.frame(i, Kind.TREASURE, reverse=bool(i)) for i in range(2)]
        models = [self.model([.9, .1]), self.model([.9, .1])]
        def scoring(model, seat):
            policy = model.forward_batch_with_trunk
            def score(batch, **kw):
                if not kw.get("strict_values"):
                    return policy(batch, **kw)
                scores = []
                for f in batch:
                    self.assertEqual(f.kind, Kind.MAP)
                    self.assertEqual(f.gvals[G.ACTING_SEAT], seat)
                    self.assertFalse(len(f.table(T.OPTIONS)))
                    relics = f.table(T.RELICS)
                    self.assertEqual(relics[:, 0].tolist(), [0, 1])
                    self.assertTrue((relics[:, 1] == S.ItemZone.OWNED).all())
                    scores.append((.8 if seat else .6) if relics[0, 3] == 4 else .4)
                return [], [], scores, None
            return score
        for i, m in enumerate(models):
            m.forward_batch_with_trunk = scoring(m, i)
        for f in frames:
            pick = recommend(f, self.policy, frames, models)
            self.assertEqual(pick["preferred_slots"], [0, 1])
            self.assertEqual(pick["slots"], [1, 0])
            self.assertAlmostEqual(pick["team_value"], .7)
            self.assertEqual(pick["plans"], 2)
        locked = recommend(self.frame(0, Kind.TREASURE, reserved=1), self.policy, frames, models)
        self.assertEqual(locked["slots"], [0, 1])
        self.assertEqual(locked["plans"], 1)
        models[1] = self.model([.9, .1])
        fallback = recommend(frames[0], self.policy, frames, models)
        self.assertEqual(fallback["basis"], "preference")
        self.assertEqual(fallback["slots"], [0, 1])
        self.assertTrue((frames[0].table(T.RELICS)[:, 1] == S.ItemZone.OFFER).all())

    def test_unrelated_potion_veto_does_not_block_the_team(self):
        frames = [self.frame(i) for i in range(2)]
        models = [self.model([.4, .6]), self.model([.3, .7])]
        local = self.frame(1, potion=True)
        policy = [dict(row=1, banned=False), dict(row=2, banned=False), dict(row=0, banned=True)]
        self.assertTrue(eligible(dict(status=dict(cycle_banned=True, banned_rows=[0]))))
        self.assertFalse(eligible(dict(ux_guard_event="forced")))
        self.assertEqual(recommend(local, policy, frames, models)["row"], 2)
        policy[1]["banned"] = True
        with self.assertRaises(Unsupported):
            recommend(local, policy, frames, models)

    def test_protocol_preserves_original_policy_and_falls_back_without_every_model(self):
        frames = [self.frame(i).payload for i in range(2)]
        e = _build_tiny_engine(vocab=self.v, catalog=self.catalog)
        e.model.character = "IRONCLAD"
        req = dict(op="infer", id=1, game="test", peek=True)
        original = e.handle_request(req, frames[0])
        req.update(party_sizes=list(map(len, frames)), local_size=len(frames[0]), lookahead="balanced")
        blob = frames[0] + b"".join(frames)
        self.assertNotIn("party", e.handle_request(req, blob))
        with patch.object(e, "_party_model", return_value=e.model):
            reply = e.handle_request(req, blob)
            self.assertEqual(reply["party"]["covered"], 2)
            self.assertEqual(reply["actions"], original["actions"])
            self.assertEqual(e.handle_request(dict(op="lookahead", id=1), b"")["kind"], "route")
            self.assertNotIn("party", e.handle_request(req, blob[:-4]))

    def test_mend_only_heals_the_target_including_seat_zero(self):
        for seat in (0, 1):
            f = self.frame(seat, Kind.REST)
            child = Macro(f, self.v).project(0, mend_heals=[7, 30])
            self.assertEqual(child.table(T.SEATS)[seat, P.HP], 45)
            self.assertEqual(child.table(T.SEATS)[1 - seat, P.HP], 60 if seat == 0 else 52)
            self.assertEqual(f.table(T.SEATS)[1 - seat, P.HP], 45)
            with self.assertRaises(Unsupported):
                Macro(f, self.v).project(0)

    def values(self, fn):
        class Model:
            vocab, catalog = self.v, self.catalog

            def forward_batch_with_trunk(self, frames, **kwargs):
                assert kwargs == dict(want_g=False, strict_values=True)
                assert all(f.kind == Kind.MAP for f in frames)
                return [], [], [fn(f) for f in frames], None
        return Model()

    def test_two_pending_mends_order_by_team_value_and_never_mend_early(self):
        frames = [self.frame(i) for i in range(2)]
        models = [self.values(lambda f: .5), self.values(lambda f: f.table(T.SEATS)[1, P.HP] / 100)]
        reviews = [review_rest(self.frame(i, Kind.REST), self.policy, frames, models, 0, [10, 10])
                   for i in range(2)]
        self.assertEqual(reviews[0]["waiting"], 1)
        self.assertEqual(reviews[1]["first"], 1)
        self.assertEqual(reviews[1]["row"], 1)
        self.assertEqual(reviews[0]["recipient_values"], reviews[1]["recipient_values"])
        tied = [models[0], models[0]]
        self.assertEqual(review_rest(self.frame(0, Kind.REST), self.policy, frames, tied, 0, [10, 10])["first"], 0)
        self.assertEqual(review_rest(self.frame(1, Kind.REST), self.policy, frames, tied, 0, [10, 10])["waiting"], 0)

    def test_reconsider_after_ally_heals_and_when_target_is_seat_zero(self):
        self.seats[:, P.HP] = [7, 40]
        models = [self.values(lambda f: min(25, f.table(T.SEATS)[0, P.HP]) / 100),
                  self.values(lambda f: f.table(T.SEATS)[1, P.HP] / 200)]
        frames = [self.frame(i) for i in range(2)]
        local = self.frame(1, Kind.REST)
        review = review_rest(local, self.policy, frames, models, 1, [18, 18])
        self.assertEqual(review["row"], 0)
        self.assertEqual(review["estimates"][0]["support"], [.25, .2])
        self.seats[0, P.HP] = 25
        with self.assertRaises(Unsupported):
            review_rest(self.frame(1, Kind.REST), self.policy, frames, models, 1, [18, 18])
        frames = [self.frame(i) for i in range(2)]
        review = review_rest(self.frame(1, Kind.REST), self.policy, frames, models, 1, [18, 18])
        self.assertEqual(review["row"], 1)
        self.assertEqual(review["ready"], 1)
        self.assertEqual(local.table(T.SEATS)[0, P.HP], 7)

    def test_smith_changes_the_actors_deck_for_both_models_even_at_low_ally_hp(self):
        self.seats[1, P.HP] = 7
        cards = np.zeros((2, len(C)), dtype=np.int32)
        cards[:, [C.ZONE, C.SEAT, C.COUNT, C.POS, C.LINK_ROW, C.VAR_OFF]] = [S.Zone.DECK, 0, 1, -1, -1, -1]
        cards[:, C.CARD_ID] = self.v.ids("card", ["BASH", "STRIKE_IRONCLAD"])
        cards[:, C.ENERGY_COST] = [2, 1]
        self.seats[0, P.DECK_COUNT] = 2
        local = self.frame(0, Kind.REST, personal="SMITH", cards=cards)
        frames = [self.frame(i, cards=cards) for i in range(2)]

        def value(f):
            owner = f.table(T.CARDS)
            self.assertTrue((owner[:, C.SEAT] == 0).all())
            if f.table(T.SEATS)[1, P.HP] > 7:
                return .6
            self.assertEqual(owner[:, C.UPGRADE_LEVEL].sum(), 1)
            return .9 if owner[0, C.UPGRADE_LEVEL] else .35

        review = review_rest(local, self.policy, frames, [self.values(value)] * 2, 2, [20, 18])
        self.assertEqual(review["row"], 1)
        self.assertEqual(review["smith_variants"], 2)
        self.assertEqual(review["estimates"][1]["value"], .9)
        self.assertTrue((frames[0].table(T.CARDS)[:, C.UPGRADE_LEVEL] == 0).all())

    def test_rest_never_replaces_a_potion_or_accepts_missing_or_invalid_estimates(self):
        frames = [self.frame(i) for i in range(2)]
        models = [self.values(lambda f: np.nan)] * 2
        local = self.frame(0, Kind.REST)
        self.assertIsNone(review_rest(self.frame(0, Kind.REST, potion=True), self.policy,
                                      frames, models, 2, [18, 18]))
        for ready, amounts in [(None, [18, 18]), (4, [18, 18]), (2, None), (2, [18, 18])]:
            with self.assertRaises(Unsupported):
                review_rest(local, self.policy, frames, models, ready, amounts)
        with self.assertRaises(Unsupported):
            review_rest(local, self.policy, frames, models[:1], 2, [18, 18])

    def test_rest_protocol_rechecks_the_same_frame_without_changing_policy_or_requiring_lookahead(self):
        frames = [self.frame(i).payload for i in range(2)]
        local = self.frame(0, Kind.REST).payload
        e = _build_tiny_engine(vocab=self.v, catalog=self.catalog)
        e.model.character = "IRONCLAD"
        req = dict(op="infer", id=4, game="same", peek=True, local_size=len(local),
                   party_sizes=list(map(len, frames)), rest_ready=0, mend_heals=[10, 18])
        data = local + b"".join(frames)
        with patch.object(e, "infer", return_value=dict(ok=True, actions=self.policy)), \
                patch.object(e, "_party_model", return_value=e.model):
            before = e.handle_request(req, data)
            self.assertNotIn("estimates", before["party"])
            after = e.handle_request(dict(req, rest_ready=2), data)
            self.assertEqual(len(after["party"]["estimates"]), 2)
            self.assertEqual(after["actions"], self.policy)
            self.assertEqual(before["party"]["ready"], 0)
            self.assertEqual(after["party"]["ready"], 2)
            self.assertNotIn("party", e.handle_request(req, data[:-1]))

    def test_mend_cannot_restore_a_full_target_and_banned_rows_stay_banned(self):
        self.seats[1, P.HP] = 60
        models = [self.values(lambda f: .5)] * 2
        frames = [self.frame(i) for i in range(2)]
        local = self.frame(0, Kind.REST)
        self.assertEqual(review_rest(local, self.policy, frames, models, 2, [10, 18])["row"], 1)
        policy = [dict(row=1, banned=False), dict(row=0, banned=True)]
        self.assertIsNone(review_rest(local, policy, frames, models, 2, [10, 18]))

    def test_one_vote_per_role_with_duplicate_characters_and_four_seats(self):
        self.seats = np.tile(self.seats, (2, 1))
        self.seats[:, P.SEAT] = np.arange(4)
        local = self.frame(0, Kind.REST)
        frames = [self.frame(i) for i in range(4)]
        on_mend = self.values(lambda f: .75 if f.table(T.SEATS)[1, P.HP] > 45 else .25)
        on_rest = self.values(lambda f: .25 if f.table(T.SEATS)[1, P.HP] > 45 else .75)
        models = [on_rest, on_mend, on_mend, on_mend]
        result = review_rest(local, self.policy, frames, models, 2, [10] * 4)
        self.assertEqual(result["row"], 0)
        self.assertEqual(result["covered"], 4)
        self.assertEqual(result["estimates"][0]["value"], .625)
        self.assertEqual(review_rest(local, self.policy, frames, models, 8, [10] * 4)["waiting"], 1)
