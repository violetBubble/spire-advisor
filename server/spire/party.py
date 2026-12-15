"""Public, stateless co-op decisions. Each seat contributes one policy."""
from __future__ import annotations

from itertools import permutations
import time

import numpy as np

from . import schema as S
from .projection import Macro, Unsupported, at, name, public, require
from .schema import (ActionCol as A, CardCol as C, G, Kind, MapNodeCol as N, OptionCol as O,
                     RelicCol as R, SeatCol as P, Table as T, Verb)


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


def _treasure_values(frames, models, keys, fixed, preferred):
    """Compare whole inventories. A partial batch must never decide the winner."""
    taken = {x for x in fixed if x is not None}
    free = [i for i, x in enumerate(fixed) if x is None]
    require(len(taken) + len(free) == len(fixed))  # disputed votes have no known owner
    plans = [preferred]
    for cols in permutations([j for j in range(len(keys)) if j not in taken], len(free)):
        plan = fixed.copy()
        for i, j in zip(free, cols):
            plan[i] = j
        if plan != preferred:
            plans.append(plan)
    votes = []
    start = time.monotonic()
    for frame, model in zip(frames, models):
        rows = options(frame)
        refs = [int(frame.table(T.OPTIONS)[frame.actions[rows[k], A.SRC_ROW], O.REF_ROW]) for k in keys]
        require(len(set(refs)) == len(keys))
        scores = []
        for offset in range(0, len(plans), 24):
            # A normal 2-4 player chest has at most 24 permutations. Bound
            # custom encounters with many more offers without cherry-picking.
            if offset or len(plans) > 24:
                require(time.monotonic() - start < 1.5)
            batch = []
            for plan in plans[offset:offset + 24]:
                board = Macro(frame, model.vocab)
                for owner, col in enumerate(plan):
                    board.acquire(T.RELICS, refs[col], owner=owner)
                    board.g[G.SEAT_SCREEN0 + owner] = Kind.MAP
                batch.append(board.inventory())
            _, _, values, _ = model.forward_batch_with_trunk(batch, want_g=False, strict_values=True)
            values = np.asarray(values, dtype=np.float64)
            require(values.shape == (len(batch),) and np.isfinite(values).all()
                    and ((0 <= values) & (values <= 1)).all())
            scores.extend(values)
        votes.append(scores)
    means = np.mean(votes, axis=0)
    best = int(means.argmax())  # preferred is first for exact ties
    return plans[best], dict(basis="value", plans=len(plans), team_value=float(means[best]),
                             preference_value=float(means[0]), seat_values=[float(v[best]) for v in votes],
                             preferred_slots=[keys[j][0] for j in preferred])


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
        review = dict(basis="preference")
        try:
            plan, review = _treasure_values(frames, models, keys, fixed, plan)
        except (ValueError, KeyError, IndexError, RuntimeError, FloatingPointError):
            # Missing or incompatible value heads still permit a policy match.
            pass
        col = plan[seat]
        details = dict(kind="treasure", **review, assignments=[rows[keys[j]] for j in plan],
                       slots=[keys[j][0] for j in plan], locked=[j is not None for j in fixed])
    return dict(details, covered=len(frames), row=rows[keys[col]], original=actions[0]["row"],
                support=matrix[:, col].tolist())


def _camp_values(frames, models, seat, variants):
    """Score identical public HP/deck changes from every seat, without advancing history."""
    vocab, catalog = models[seat].vocab, models[seat].catalog
    votes = []
    for frame, model in zip(frames, models):
        branches = []
        for _, idx, hp in variants:
            board = Macro(frame, vocab)
            if idx is not None:
                board.edit_deck(idx, "upgrade", catalog, owner=seat)
            else:
                for player, value in zip(board.tables[T.SEATS], hp):
                    player[P.HP] = value
            branches.append(board.finish())
        _, _, values, _ = model.forward_batch_with_trunk(branches, want_g=False, strict_values=True)
        values = np.asarray(values, dtype=np.float64)
        require(values.shape == (len(variants),) and np.isfinite(values).all())
        votes.append(values)
    return np.stack(votes)


def _rest_order(frames, models, seat, heals):
    """An acyclic order for outstanding players, even when everyone wants to Mend."""
    seats = frames[0].table(T.SEATS)
    require(isinstance(heals, list) and len(heals) == len(seats))
    variants = []
    for i, heal in enumerate(heals):
        require(type(heal) is int and heal >= 0)
        hp = seats[:, P.HP].copy()
        hp[i] = min(int(seats[i, P.MAX_HP]), int(hp[i]) + heal)
        variants.append((i, None, hp))
    return _camp_values(frames, models, seat, variants).mean(axis=0).tolist()


def review_rest(local, actions, frames, models, ready, heals):
    """Compare Mend with the upstream policy's best personal alternative after settlement."""
    n = local.n_seats
    require(local.kind == Kind.REST and public(local) and len(frames) == len(models) == n
            and type(ready) is int and 0 <= ready < (1 << n))
    seat = int(local.gvals[G.ACTING_SEAT])
    original = actions[0]["row"]
    vocab, catalog = models[seat].vocab, models[seat].catalog
    seats = local.table(T.SEATS)
    cols = [P.CHARACTER_ID, P.ALIVE, P.HP, P.MAX_HP, P.DECK_COUNT, P.GOLD]
    for i, frame in enumerate(frames):
        require(public(frame) and frame.kind == Kind.MAP and frame.gvals[G.ACTING_SEAT] == i
                and all(local.gvals[k] == frame.gvals[k] for k in
                        (G.TOTAL_FLOOR, G.CUR_ROW, G.CUR_COL, G.ACT_INDEX, G.GAME_MODE, G.ASCENSION))
                and np.array_equal(seats[:, cols], frame.table(T.SEATS)[:, cols])
                and np.array_equal(frame.table(T.CARDS), frames[0].table(T.CARDS)))

    # Keep the actual local policy order for ties. Never replace a potion, a
    # special camp action, or an ordinary choice with another ordinary choice.
    options_by_row = {}
    personal = pending = None
    for item in actions:
        if item["banned"]:
            continue
        row = item["row"]
        a = at(local.actions, row)
        if a[A.VERB] != Verb.CHOOSE_OPTION or a[A.SRC_TABLE] != T.OPTIONS:
            if row == original:
                return None
            continue
        opt = at(local.table(T.OPTIONS), a[A.SRC_ROW])
        require(opt[O.KIND] == S.OptionKind.REST_OPTION and a[A.SEAT] == seat)
        key = name(vocab, "rest_option", opt[O.KEY_ID])
        if key == "MEND":
            target = int(a[A.AUX])
            require(0 <= target < n and target != seat)
            if ready & (1 << target):
                options_by_row[row] = key
            elif row == original:
                pending = target
        elif personal is None:
            if key not in ("HEAL", "SMITH"):
                return None
            personal = row
            options_by_row[row] = key
    if pending is not None:
        # Only wait towards a higher-priority recipient. The player who would
        # benefit the team more by receiving Mend takes their own action first.
        # This orders the turns only. It never authorizes an early Mend.
        order = _rest_order(frames, models, seat, heals)
        result = dict(kind="rest", ready=ready, original=original, recipient_values=order, covered=n)
        if (personal is None or ready & (1 << seat)
                or (order[pending], -pending) > (order[seat], -seat)):
            return dict(result, waiting=pending, row=original)
        if len(options_by_row) == 1:
            return dict(result, first=seat, row=personal)
    if personal is None or len(options_by_row) < 2:
        return None

    # Each branch is the same public post-camp map for all roles. Smith is
    # represented by its best projectable upgrade, chosen AFTER averaging seats.
    variants = []
    for row, key in options_by_row.items():
        if key == "SMITH":
            board = Macro(frames[0], vocab)
            start = len(variants)
            for idx, card in enumerate(board.cards):
                if card[C.SEAT] != seat or card[C.ZONE] != S.Zone.DECK:
                    continue
                try:
                    Macro(frames[0], vocab).edit_deck(idx, "upgrade", catalog, owner=seat)
                except Unsupported:
                    continue
                variants.append((row, idx, None))
            require(len(variants) > start)
        else:
            after = Macro(local, vocab).project(row, mend_heals=heals)
            hp = after.table(T.SEATS)[:, P.HP]
            if key == "MEND" and np.array_equal(hp, seats[:, P.HP]):
                continue  # No HP to restore.
            variants.append((row, None, hp))

    votes = _camp_values(frames, models, seat, variants)
    means = np.mean(votes, axis=0)
    scores = {}
    for j, (row, _, _) in enumerate(variants):
        if row not in scores or means[j] > scores[row]["value"]:
            scores[row] = dict(row=row, value=float(means[j]), support=[float(v[j]) for v in votes])
    best = max(scores, key=lambda r: scores[r]["value"])
    return dict(kind="rest", covered=n, original=original, row=best, ready=ready,
                estimates=list(scores.values()), smith_variants=sum(idx is not None for _, idx, _ in variants))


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
