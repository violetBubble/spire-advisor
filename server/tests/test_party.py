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
from spire.party import PartyRoute, allocation, eligible, recommend
from spire.projection import Macro, Unsupported, action
from spire.proto import parse_frame
from spire.schema import G, Kind, OptionCol as O, SeatCol as P, Table as T, Verb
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

    def frame(self, seat, kind=Kind.MAP, *, reverse=False, reserved=None, potion=False):
        tables = {T.SEATS: self.seats}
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
                opts[:, O.KEY_ID] = self.v.ids("rest_option", ["MEND", "HEAL"])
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
