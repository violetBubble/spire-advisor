"""Public, stateless co-op decisions. Each seat contributes one policy."""
from __future__ import annotations

from itertools import permutations
import time

import numpy as np

from . import schema as S
from .projection import Macro, Unsupported, at, public, require
from .schema import ActionCol as A, G, Kind, MapNodeCol as N, OptionCol as O, RelicCol as R, Table as T, Verb


def options(frame, *, local=False):
    """Align actions by public map coordinate or chest slot and relic identity."""
    result = {}
    for row, action in enumerate(frame.actions):
        require(action[A.SEAT] == frame.gvals[G.ACTING_SEAT])
        verb, table, src = int(action[A.VERB]), int(action[A.SRC_TABLE]), int(action[A.SRC_ROW])
        if local and verb in (Verb.USE_POTION, Verb.DISCARD_POTION):
            continue
        if frame.kind == Kind.MAP:
            require(verb == Verb.TRAVEL and table == T.MAP_NODES)
            point = at(frame.table(T.MAP_NODES), src)
            key = int(point[N.ROW]), int(point[N.COL]), int(point[N.POINT_TYPE])
        else:
            require(frame.kind == Kind.TREASURE and verb == Verb.CHOOSE_OPTION and table == T.OPTIONS)
            opt = at(frame.table(T.OPTIONS), src)
            require(opt[O.KIND] == S.OptionKind.TREASURE_RELIC and opt[O.REF_TABLE] == T.RELICS
                    and not opt[O.FLAGS] & S.OptionFlag.LOCKED)
            relic = at(frame.table(T.RELICS), opt[O.REF_ROW])
            require(relic[R.ZONE] == S.ItemZone.OFFER and relic[R.RELIC_ID] > 1)
            key = int(opt[O.POS]), int(relic[R.RELIC_ID])
        require(key not in result)
        result[key] = row
    require(result)
    return result


def preference(model, frame, rows):
    _, logits, _, _ = model.forward_batch_with_trunk([frame], want_g=False)
    raw = np.asarray(logits[0], dtype=np.float64)[[rows[k] for k in sorted(rows)]]
    require(np.isfinite(raw).all())
    probs = np.exp(raw - raw.max())
    return probs / probs.sum()


def allocation(probabilities, fixed):
    """Maximize the sum of seat preferences over feasible, distinct assignments."""
    n, m = probabilities.shape
    require(2 <= n <= 4 and n <= m <= 8 and len(fixed) == n)
    require(all(x is None or 0 <= x < m for x in fixed))
    taken = {x for x in fixed if x is not None}
    free = [i for i, x in enumerate(fixed) if x is None]
    # Seat order and then slot order settle exact ties identically on all clients.
    plans = permutations([j for j in range(m) if j not in taken], len(free))
    best = max(plans, key=lambda cols: sum(probabilities[i, j] for i, j in zip(free, cols)))
    result = list(fixed)
    for i, j in zip(free, best):
        result[i] = j
    return result


def eligible(reply):
    # A local potion veto does not veto travel or a chest pick. Preserve forced
    # choices and UXGuard, then check the shared rows themselves in recommend.
    status = reply.get("status") or {}
    return (not reply.get("character_mismatch") and not reply.get("auto_switch_error")
            and not reply.get("ux_guard_event") and not status.get("ux_guard_event")
            and not status.get("removal_rule") and status.get("rule_row") in (None, -1))


def recommend(local, actions, frames, models):
    require(public(local) and len(frames) == len(models) == local.n_seats)
    seat = int(local.gvals[G.ACTING_SEAT])
    rows = options(local, local=True)
    keys = sorted(rows)
    allowed = {a["row"] for a in actions if not a["banned"]}
    require(actions[0]["row"] in rows.values() and set(rows.values()) <= allowed)
    require(all(local.gvals[k] == frames[0].gvals[k] for k in
                (G.TOTAL_FLOOR, G.CUR_ROW, G.CUR_COL, G.ACT_INDEX, G.GAME_MODE, G.ASCENSION)))
    require(np.array_equal(local.table(T.SEATS)[:, S.SeatCol.CHARACTER_ID],
                           frames[0].table(T.SEATS)[:, S.SeatCol.CHARACTER_ID]))
    prefs = []
    for frame, model in zip(frames, models):
        require(public(frame) and frame.kind == local.kind)
        aligned = options(frame)
        require(sorted(aligned) == keys)
        prefs.append(preference(model, frame, aligned))
    matrix = np.stack(prefs)
    if local.kind == Kind.MAP:
        avg = matrix.mean(axis=0)
        col = int(avg.argmax())
        details = dict(kind="map", point=list(keys[col][:2]), mean=float(avg[col]),
                       ranking=[dict(row=rows[key], prob=float(avg[j])) for j, key in enumerate(keys)])
    else:
        fixed = [None] * local.n_seats
        for j, key in enumerate(keys):
            opt = local.table(T.OPTIONS)[local.actions[rows[key], A.SRC_ROW]]
            for i in range(local.n_seats):
                if opt[O.FLAGS] & (int(S.OptionFlag.VOTE_SEAT0) << i):
                    require(fixed[i] is None and i != seat)
                    fixed[i] = j
        plan = allocation(matrix, fixed)
        col = plan[seat]
        details = dict(kind="treasure", assignments=[rows[keys[j]] for j in plan],
                       slots=[keys[j][0] for j in plan], locked=[j is not None for j in fixed])
    return dict(details, covered=len(frames), row=rows[keys[col]], original=actions[0]["row"],
                support=matrix[:, col].tolist())


class PartyRoute:
    """Extend the same joint choice one public map layer at a time, one seat per poll."""
    def __init__(self, frames, models, point, budget):
        self.frames, self.models, self.point = frames, models, point
        self.start = time.monotonic()
        self.budget = budget
        self.deadline = self.start + budget / 1000
        self.route, self.children, self.prefs = [], [], []
        self.keys = None
        self.finished = False

    def step(self):
        start = time.monotonic()
        if not self.finished and start < self.deadline:
            try:
                i = len(self.children)
                frame, model = self.frames[i], self.models[i]
                row = next(row for key, row in options(frame).items() if list(key[:2]) == self.point)
                child = Macro(frame, model.vocab).project(row)
                rows = options(child)
                keys = sorted(rows)
                require(self.keys is None or self.keys == keys)
                self.keys = keys
                self.children.append(child)
                self.prefs.append(preference(model, child, rows) if len(keys) > 1 else np.ones(1))
                if len(self.children) == len(self.models) and time.monotonic() < self.deadline:
                    self.point = list(keys[int(np.mean(self.prefs, axis=0).argmax())][:2])
                    require(self.point not in self.route)
                    self.route.append(self.point)
                    self.frames, self.children, self.prefs, self.keys = self.children, [], [], None
            except (Unsupported, StopIteration, KeyError, ValueError, IndexError):
                self.finished = True
        now = time.monotonic()
        self.finished |= now + (now - start) >= self.deadline or len(self.route) >= 32
        return dict(kind="route", rows=[], legal=0, coop=True, route=list(self.route), depth=len(self.route),
                    more=not self.finished, elapsed_ms=round((now - self.start) * 1000, 1),
                    budget_ms=self.budget, scenarios=0)
