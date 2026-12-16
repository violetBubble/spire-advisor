"""Bounded multi-role response search from dealt hands, without future pile order.

Each model sees its own hand and the shared board. The public deck supplies
only an unordered approximation for subsequent hypothetical draws.
"""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field

import numpy as np

from . import schema as S
from .battle import Battle
from .projection import Board, Macro, Unsupported, action, at, public, require
from .schema import (ActionCol as A, CardCol as C, CreatureCol as R, G, IntentCol as I,
                     Kind, PowerCol as W, SeatCol as P, Table as T, TurnCol as U, Verb, Zone)


def _transfer(dst, src, row):
    new = row.copy()
    dst.vars[id(new)] = [x.copy() for x in src.vars.get(id(row), ())]
    return new


def decode_hands(source, packet, vocab):
    """Validate the mod-only HND1 packet. It cannot supply draw or discard rows."""
    require(isinstance(packet, bytes) and 44 <= len(packet) <= 262144 and len(packet) % 4 == 0)
    digest = hashlib.sha256(source.payload)
    digest.update(packet[32:])
    require(packet[:32] == digest.digest() and packet[32:36] == b"HND1")
    words = np.frombuffer(packet, dtype="<i4", offset=36)
    n, nv = map(int, words[:2])
    require(0 <= n <= 10 * (source.n_seats - 1) and nv >= 0 and len(words) == 2 + n * len(C) + nv * len(S.VarCol))
    local = int(source.gvals[G.ACTING_SEAT])
    seats = source.table(T.SEATS)
    hands = {i: [] for i in range(source.n_seats) if i != local}
    variables = [[] for _ in range(n)]
    for var in words[2 + n * len(C):].reshape(nv, len(S.VarCol)):
        require(var[S.VarCol.OWNER_TABLE] == T.CARDS and var[S.VarCol.TARGET_ROW] == -1
                and 1 < var[S.VarCol.VAR_ID] < vocab.size("var_name"))
        at(variables, int(var[S.VarCol.OWNER_ROW])).append(var)
    for idx, card in enumerate(words[2:2 + n * len(C)].reshape(n, len(C))):
        seat = int(card[C.SEAT])
        require(seat in hands and card[C.ZONE] == Zone.HAND and card[C.COUNT] == 1
                and card[C.POS] == len(hands[seat]) and card[C.LINK_ROW] == -1
                and 1 < card[C.CARD_ID] < vocab.size("card") and card[C.UPGRADE_LEVEL] >= 0)
        hands[seat].append((card, variables[idx]))
    for seat, hand in hands.items():
        require(len(hand) == seats[seat, P.HAND_COUNT] and len(hand) <= 10)
    return hands


def dealt_view(source, deck, model, seat, hand):
    """Replace local card rows with the corresponding ally's actual hand."""
    b = Board(source, model.vocab)
    original = b.seat
    require(original != seat)
    b.g[G.VIEW_SEAT] = b.g[G.ACTING_SEAT] = seat
    for i, player in enumerate(b.tables[T.SEATS]):
        player[P.PRIVATE_VISIBLE] = int(i == seat)
        player[P.DRAW_COUNT:P.EXHAUST_COUNT + 1] = -1 if i != seat else 0
    player = b.tables[T.SEATS][seat]
    b.cards.clear()
    b.actions[:] = [action(Verb.END_TURN, seat)]
    b.tables[T.REFS].clear()
    b.tables[T.CELLS].clear()
    # Subtract a matching deck entry at most once. Temporary cards, status
    # cards and in-combat upgrades must survive even without a deck match.
    require(len(hand) == player[P.HAND_COUNT])
    pool = [(r, int(r[C.COUNT])) for r in deck.cards if r[C.SEAT] == seat]
    require(all(0 < n <= 1000 for _, n in pool) and sum(n for _, n in pool) == player[P.DECK_COUNT])
    for card, variables in hand:
        r = card.copy()
        b.cards.append(r)
        b.vars[id(r)] = [v.copy() for v in variables]
        match = next((i for i, (c, n) in enumerate(pool) if n and c[C.CARD_ID] == r[C.CARD_ID]
                      and c[C.UPGRADE_LEVEL] == r[C.UPGRADE_LEVEL]), None)
        if match is not None:
            original_card, copies = pool[match]
            pool[match] = original_card, copies - 1
    for card, copies in pool:
        if copies:
            r = _transfer(b, deck, card)
            r[C.COUNT], r[C.ZONE], r[C.POS] = copies, Zone.DRAW, -1
            b.cards.append(r)
    player[P.DRAW_COUNT] = sum(n for _, n in pool)
    # The remote damage column is masked. Use the public attack as a
    # conditional estimate only when player-specific modifiers agree.
    owners = [b.tables[T.SEATS][i][P.CREATURE_ROW] for i in (original, seat)]
    effects = []
    for owner in owners:
        effects.append(sorted((int(p[W.POWER_ID]), int(p[W.AMOUNT])) for p in b.tables[T.POWERS]
                              if p[W.OWNER_ROW] == owner and model.vocab.name("power", int(p[W.POWER_ID]))
                              in ("VULNERABLE_POWER", "INTANGIBLE_POWER", "BUFFER_POWER")))
    require(effects[0] == effects[1])
    for p in b.tables[T.POWERS]:
        p[W.VISIBLE_MASK] = 1 << seat
    for rows in (b.tables[T.INTENTS], b.ext(S.FORECAST_TABLE)):
        for r in rows:
            r[I.DMG_SEAT0 + seat] = r[I.DMG_SEAT0 + original]
            r[I.DMG_SEAT0 + original] = -1
    require(all(r[I.DMG_SEAT0 + seat] >= 0 for r in b.tables[T.INTENTS] if r[I.HITS]))
    incoming = sum(int(r[I.HITS]) * int(r[I.DMG_SEAT0 + seat]) for r in b.tables[T.INTENTS] if r[I.HITS])
    require(incoming >= 0)
    turn = b.ext(S.TURN_TABLE)
    require(len(turn) == 1)
    turn[0, :] = 0
    turn[0, :4] = owners[1], player[P.HP], player[P.BLOCK], incoming
    turn[0, U.HP_LOSS_NOW] = max(0, incoming - player[P.BLOCK])
    b.clear(S.TURN_CALC6_TABLE, S.PUB_RUN_TABLE, S.CALC6R6_RUN_TABLE)
    view = Battle(b.finish(), model.vocab, model.catalog, 0)
    view.turn[U.END_BLOCK] = view.passive_block(view.hero[R.BLOCK])
    view.starting_loss = max(0, incoming - view.hero[R.BLOCK] - view.turn[U.END_BLOCK])
    view.touched.add("STRENGTH_POWER")  # recompute printed attack/block previews
    view.rebuild()
    return view.finish()


def synchronize(frame, latest, model, scenario):
    """Apply public consequences while retaining this seat's own hand and draw sample."""
    if frame is latest:
        return frame
    active = int(latest.gvals[G.ACTING_SEAT])
    b = Battle(frame, model.vocab, model.catalog, scenario)
    other = Board(latest, model.vocab)
    require(len(b.units) == len(other.tables[T.CREATURES]))
    for i, r in enumerate(other.tables[T.SEATS]):
        local = b.tables[T.SEATS][i]
        local[P.HP:P.STARS + 1] = r[P.HP:P.STARS + 1]
        local[P.HAND_COUNT] = r[P.HAND_COUNT]
        local[P.READY_TO_END_TURN:] = r[P.READY_TO_END_TURN:]
    for unit, r in zip(b.units, other.tables[T.CREATURES]):
        require(unit[R.MODEL_ID] == r[R.MODEL_ID])
        unit[:] = r
    b.stopped = {i for i in b.enemies if not b.units[i][R.ALIVE]}
    b.powers[:] = [_transfer(b, other, p) for p in other.tables[T.POWERS]]
    for p in b.powers:
        p[W.VISIBLE_MASK] = 1 << b.seat
    for dst, src in zip(b.tables[T.RELICS], other.tables[T.RELICS]):
        require(np.array_equal(dst[:4], src[:4]))
        dst[S.RelicCol.COUNTER:S.RelicCol.STATUS + 1] = src[S.RelicCol.COUNTER:S.RelicCol.STATUS + 1]
    b.tables[T.POTIONS] = [_transfer(b, other, p) for p in other.tables[T.POTIONS]]
    b.tables[T.INTENTS] = [r.copy() for r in other.tables[T.INTENTS]]
    if S.FORECAST_TABLE in other.extra:
        b.extra[S.FORECAST_TABLE] = other.extra[S.FORECAST_TABLE].copy()
    for rows in (b.tables[T.INTENTS], b.ext(S.FORECAST_TABLE)):
        for r in rows:
            r[I.DMG_SEAT0 + b.seat] = r[I.DMG_SEAT0 + active]
            r[I.DMG_SEAT0 + active] = -1
    b.touched.add("VULNERABLE_POWER")
    b.rebuild()
    if b.me[P.READY_TO_END_TURN]:
        b.actions[:] = [action(Verb.END_TURN, b.seat)]
    return b.finish()


@dataclass
class Branch:
    root: int
    scenario: int
    views: dict
    latest: object
    traces: list = field(default_factory=list)
    scores: list = field(default_factory=list)
    cleared: bool = False
    unsupported: bool = False
    settled: dict = field(default_factory=dict)
    replies: dict = field(default_factory=dict)


class Joint:
    """One poll advances one bounded inference batch, with a deadline for the whole job."""

    def __init__(self, job, overview, models, search, hand_packet=None):
        self.job = job
        self.models = models
        self.last_seat = next(reversed(models))
        src = job.source
        self.local = int(src.gvals[G.ACTING_SEAT])
        self.actors = [self.local] + [i for i in sorted(models) if i != self.local
                                      and not src.table(T.SEATS)[i, P.READY_TO_END_TURN]]
        require(len(self.actors) > 1 and public(overview) and overview.kind == Kind.MAP
                and src.kind == Kind.COMBAT and not job.report["hazards"]
                # A public deck does not include the ally's own sandpit clock.
                and "sandpit" not in job.report
                and src.n_seats == overview.n_seats and not overview.gvals[G.IN_COMBAT]
                and src.vocab_hash == overview.vocab_hash and src.n_seats == len(models)
                and np.all(overview.table(T.CARDS)[:, C.ZONE] == Zone.DECK)
                and all(src.gvals[k] == overview.gvals[k] for k in
                        (G.TOTAL_FLOOR, G.ACT_INDEX, G.ASCENSION, G.GAME_MODE, G.ACTING_SEAT))
                and not len(src.table(T.ORBS)) and not len(src.table(T.ARROWS)))
        for col in (P.CHARACTER_ID, P.HP, P.MAX_HP, P.DECK_COUNT):
            require(np.array_equal(src.table(T.SEATS)[:, col], overview.table(T.SEATS)[:, col]))
        hands = decode_hands(src, hand_packet, job.model.vocab)
        deck = Board(overview, job.model.vocab)
        self.views = {i: src if i == self.local else dealt_view(src, deck, m, i, hands[i])
                      for i, m in models.items()}
        self.overview = overview
        self.auto = search and job.tree is not None
        self.rounds = job.depth_limit
        self.count = 3 if job.budget > 500 else 2
        # Every active role needs a separate model forward. Grant the next
        # seat its time only after seeing progress on every legal opening.
        self.base_deadline = job.deadline
        self.limit = min(2000, job.budget * len(self.actors))
        self.viable = True
        self.branches = []
        self.done = False
        self.reason = "running"
        self.batches = 0
        self.work = self.run()

    def play(self, line, seat, frame, row):
        m = self.models[seat]
        b = Battle(frame, m.vocab, m.catalog, line.scenario * 65537 + len(line.traces))
        act = frame.actions[row]
        verb = Verb(int(act[A.VERB]))
        step = dict(seat=seat, verb=verb.name, target=int(act[A.TGT_ROW]),
                    card=int(frame.table(T.CARDS)[act[A.SRC_ROW], C.CARD_ID])
                    if verb == Verb.PLAY_CARD else None)
        # A model reply is useful even when its effect cannot be resolved.
        # Only successfully applied steps enter the simulated trace.
        if seat != self.local:
            line.replies.setdefault(seat, step)
        if verb == Verb.END_TURN:
            # Ending one player's turn must not advance the enemies.
            b.me[P.READY_TO_END_TURN] = 1
            b.actions[:] = [action(Verb.END_TURN, seat)]
            child = b.finish()
        else:
            child = b.project(row)
            if b.finished == "clear":
                line.cleared = True
                b.me[P.HP] = b.hero[R.HP]
                b.actions[:] = [action(Verb.END_TURN, seat)]
                child = b.finish()
            require(child is not None and child.kind in (Kind.COMBAT, Kind.CARD_SELECT))
        line.latest = line.views[seat] = child
        line.traces.append(step)

    def view(self, line, seat):
        model = self.models[seat]
        if line.cleared:
            # A clear earns no fixed reward. Ask the checkpoint to price the
            # remaining public inventory, without guessing future rewards.
            m = Macro(self.overview, model.vocab)
            latest = Board(line.latest, model.vocab)
            for p, r in zip(m.tables[T.SEATS], latest.tables[T.SEATS]):
                p[P.HP] = r[P.HP]
                p[P.PRIVATE_VISIBLE] = int(p[P.SEAT] == seat)
            m.tables[T.POTIONS] = [_transfer(m, latest, r) for r in latest.tables[T.POTIONS]]
            m.seat = m.g[G.ACTING_SEAT] = m.g[G.VIEW_SEAT] = seat
            return m.inventory()
        if line.settled:
            return line.settled[seat]
        return synchronize(line.views[seat], line.latest, model, line.scenario)

    def advance(self, line):
        # Each seat resolves the SAME public enemy move with the same scenario
        # draw, starting from the shared pre-attack state. Merge only hero rows
        # after all projections succeed, so monster effects are applied once.
        final = {}
        for seat, model in self.models.items():
            f = self.view(line, seat)
            b = Battle(f, model.vocab, model.catalog, line.scenario)
            for player in b.tables[T.SEATS]:
                player[P.READY_TO_END_TURN] = 0
            b.advance()
            require(not b.finished)
            b.rebuild()
            final[seat] = b
        for i, b in final.items():
            for k, other in final.items():
                if i == k:
                    continue
                target = b.tables[T.SEATS][k]
                target[P.HP:P.HAND_COUNT + 1] = other.me[P.HP:P.HAND_COUNT + 1]
                target[P.TURN_NUMBER:] = other.me[P.TURN_NUMBER:]
                b.units[other.owner][R.HP] = other.hero[R.HP]
                b.units[other.owner][R.BLOCK] = other.hero[R.BLOCK]
                for idx in b.enemies:
                    require(np.array_equal(b.units[idx][R.HP:R.BLOCK + 1], other.units[idx][R.HP:R.BLOCK + 1]))
            line.settled[i] = b.finish()

    @staticmethod
    def ready(line):
        return all(s[P.READY_TO_END_TURN] or not s[P.ALIVE] for s in line.latest.table(T.SEATS))

    def prompts(self, seat):
        if any(not b.unsupported and b.latest.kind == Kind.CARD_SELECT for b in self.branches):
            yield from self.evaluate(seat, play=True, prompts=True)

    def run(self):
        j = self.job
        for sample in range(self.count):
            for root in j.legal:
                if j.expired():
                    return
                line = Branch(root, sample, self.views.copy(), j.source)
                self.branches.append(line)
                try:
                    self.play(line, self.local, j.source, root)
                except (Unsupported, IndexError, ValueError, KeyError):
                    line.unsupported = True
        # All samples start with identical dealt hands. Responses
        # therefore see kills, changes in block, debuffs and lost targets.
        yield from self.prompts(self.local)
        for step in range(1, self.rounds * len(self.actors)):
            if j.expired():
                return
            if all(b.unsupported or b.cleared or self.ready(b) for b in self.branches):
                break
            seat = self.actors[step % len(self.actors)]
            yield from self.evaluate(seat, play=True)
            yield from self.prompts(seat)
        for line in self.branches:
            if j.expired():
                return
            if line.unsupported or line.cleared:
                continue
            try:
                require(self.ready(line))
                self.advance(line)
            except (Unsupported, ValueError, KeyError, IndexError):
                line.unsupported = True
        for seat in self.models:
            yield from self.evaluate(seat, play=False)
        self.reason = "complete"

    def evaluate(self, seat, *, play, prompts=False):
        model = self.models[seat]
        pending = []
        for line in self.branches:
            if prompts and line.latest.kind != Kind.CARD_SELECT:
                continue
            if line.unsupported or (play and (line.cleared or line.latest.table(T.SEATS)[seat, P.READY_TO_END_TURN])):
                continue
            if self.job.expired():
                return
            try:
                view = self.view(line, seat)
                if play and view.n_actions == 1:
                    self.play(line, seat, view, 0)
                else:
                    pending.append((line, view))
            except (Unsupported, IndexError, ValueError, KeyError):
                line.unsupported = True
        # Identical projections (e.g. two identical Strikes) need one
        # inference but retain separate rows and action histories.
        unique = {}
        for line, frame in pending:
            unique.setdefault(frame.payload, []).append((line, frame))
        groups = list(unique.values())
        for lo in range(0, len(groups), 16):
            batch = groups[lo:lo + 16]
            if self.job.expired():
                return
            choices, _, values, _ = model.forward_batch_with_trunk(
                [group[0][1] for group in batch], want_g=False, strict_values=True)
            self.batches += 1
            for group, row, value in zip(batch, choices, values):
                for line, frame in group:
                    if play:
                        try:
                            self.play(line, seat, frame, int(row))
                        except (Unsupported, IndexError, ValueError, KeyError):
                            line.unsupported = True
                    else:
                        require(np.isfinite(value) and 0 <= value <= 1)
                        line.scores.append(float(value))
            # Publish the final result in this response. A second poll can
            # miss the click deadline even if all values arrived in time.
            if play or seat != self.last_seat or lo + len(batch) < len(groups):
                yield

    def step(self):
        j = self.job
        try:
            if not j.expired():
                next(self.work)
        except StopIteration:
            self.done = True
        except (ValueError, IndexError, KeyError, RuntimeError):
            self.reason, self.done = "incomplete", True
        if not self.done and not j.expired():
            self.viable = not any(b.unsupported for b in self.branches)
            extra = self.limit - j.budget if self.viable else 0
            j.deadline = self.base_deadline + extra / 1000
        if j.expired():
            self.reason, self.done = "budget", True
        return self.report()

    def report(self):
        j = self.job
        rows, groups = [], []
        valid = [b for b in self.branches if not b.unsupported and len(b.scores) == len(self.models)]
        for k in range(self.count):
            group = [b for b in valid if b.scenario == k]
            if len(group) == len(j.legal):
                groups.append([float(np.mean(b.scores)) for b in group])
        for r in j.legal:
            samples = [b for b in valid if b.root == r]
            if samples:
                rows.append(dict(row=r, value=float(np.mean([b.scores for b in samples])),
                                 next_turn=True, samples=len(samples), clears=sum(b.cleared for b in samples)))
        reason = self.reason
        if reason == "complete" and len(groups) != self.count:
            reason = "incomplete"
        search = dict(original=j.legal[0], sweeps=len(groups), reason=reason)
        if not self.viable and not self.done:
            search["reason"] = "incomplete"
        if self.auto and self.done and reason == "complete" and any(b.cleared for b in valid) \
                and not all(b.cleared for b in valid):
            # A cleared room is scored on an inventory view, while a live
            # fight is scored in combat. Never rerank across the two horizons.
            search["reason"] = "terminal"
        elif self.auto and self.done and reason == "complete":
            scores = np.asarray(groups)
            means = scores.mean(axis=0)
            best = int(means.argmax())
            shown = scores.round(3)
            if not best:
                search["reason"] = "policy"
            elif len(np.unique(shown, axis=0)) < 2:
                search["reason"] = "identical"
            elif np.all(shown[:, best] == shown.max(axis=1)) and np.all(shown[:, best] > shown[:, 0]):
                search.update(reason="consistent", choice=j.legal[best],
                              policy_mean=float(means[0]), choice_mean=float(means[best]))
            else:
                search["reason"] = "mixed"
        focus = search.get("choice", j.legal[0])
        example = next((b.traces for b in valid if b.root == focus),
                       next((b.traces for b in self.branches if b.root == focus), []))
        # At most one example per root from the SAME sample. These describe
        # teammate policy responses only and never enter the value comparison.
        replies = [dict(row=b.root, steps=list(b.replies.values())) for b in self.branches
                   if b.scenario == 0 and b.replies]
        joint = dict(hand_source="dealt", actors=self.actors, depth_limit=self.rounds, samples=self.count,
                     responses=replies, example=example, batches=self.batches, reason=reason)
        result = dict(j.report, joint=joint, budget_ms=self.limit if self.viable else j.budget,
                      rows=rows, more=not self.done, scenarios=len(groups),
                      elapsed_ms=round((time.monotonic() - j.start) * 1000, 1))
        if self.auto:
            result["search"] = search
        return result
