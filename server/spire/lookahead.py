"""Incremental, session-local lookahead with optional policy-guided combat search.

One client poll = at most one bounded forward call. A new observation discards
this job. All policy history used here is private to its individual path.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import numpy as np

from . import schema as S
from .battle import Battle, outlook, public_hazards
from .combat_search import CombatSearch
from .projection import Macro, Unsupported, public, require
from .proto import Frame

# Combat ms, macro ms, maximum depth, paired scenarios. Estimated time limits
# are soft for a forward already in flight, but late results are never published.
MODES = {"fast": (200, 500, 2, 1), "balanced": (500, 1500, 7, 4), "deep": (2000, 5000, 12, 16)}
MAX_BATCH = 16


@dataclass
class Path:
    root: int
    frame: Frame
    row: int
    history: Any = None
    sample: Any = None
    deck_index: int | None = None


class Lookahead:
    def __init__(self, model, source, actions, mode, history=None, *, search=False, mend_heals=None):
        require(public(source) and mode in MODES)
        self.start = time.monotonic()
        self.model, self.source = model, source
        self.mend_heals = mend_heals
        self.combat = bool(source.gvals[S.G.IN_COMBAT])
        settings = MODES[mode]
        self.budget = settings[0 if self.combat else 1]
        self.deadline = self.start + self.budget / 1000
        self.depth_limit, self.trials = settings[2:]
        self.history = history.fork() if history is not None else None
        self.sample = None
        if self.history is not None:
            self.history.observe(source)
            self.sample = model.tok.encode_batch([source], sort=False).samples()[0]
        self.legal = [int(a["row"]) for a in actions if not a["banned"]]
        self.roots = self.legal
        self.report = dict(kind="combat" if self.combat else "route" if source.kind == S.Kind.MAP else "inventory",
                           legal=len(self.legal), budget_ms=self.budget, depth=0, scenarios=0, rows=[],
                           coop=source.n_seats > 1)
        if self.combat:
            self.report["intents"] = outlook(source, model.vocab)
            self.report["hazards"] = public_hazards(source)
            # The Insatiable exposes a different timer to each player, even
            # though the power belongs to the same monster in both views.
            sandpit = model.vocab.id("power", "SANDPIT_POWER")
            if sandpit > 1:
                timers = [int(r[S.PowerCol.AMOUNT]) for r in source.table(S.Table.POWERS)
                          if r[S.PowerCol.POWER_ID] == sandpit and r[S.PowerCol.AMOUNT] > 0]
                if timers:
                    self.report["sandpit"] = min(timers)
            me = source.table(S.Table.SEATS)[source.gvals[S.G.ACTING_SEAT]]
            if source.turn is not None:
                for r in source.turn:
                    if r[0] == me[S.SeatCol.CREATURE_ROW] and not r[-1] & S.TurnFlag.UNKNOWN_INCOMING:
                        self.report["pass_loss"] = int(r[S.TurnCol.HP_LOSS_NOW])
        self.results = {}
        self.paired = []
        self.trial = 0
        self.depth = 0
        self.frontier = []
        self.leaves = {}
        self.finished = False
        self.last_batch = 0.0
        self.ranges = {}
        self.route = source.kind == S.Kind.MAP
        self.route_path = None
        self.tree = None
        if (search and mode != "fast" and self.combat and source.kind == S.Kind.COMBAT
                and len(self.legal) > 1 and self.report.get("pass_loss") is not None
                and not self.report["hazards"]):
            self.tree = CombatSearch(self, actions)
        self.reset()
        self.queue = []
        if not self.combat:
            board = Macro(source, model.vocab)
            nested = []
            for i in self.legal:
                try:
                    menu = board.deck_menu(i)
                except (Unsupported, IndexError, ValueError):
                    continue
                if menu:
                    nested.extend(Path(i, source, i, self.history, self.sample, j)
                                  for j, r in enumerate(board.cards)
                                  if r[S.CardCol.ZONE] == S.Zone.DECK and r[S.CardCol.SEAT] == board.seat)
                else:
                    self.queue.append(Path(i, source, i, self.history, self.sample))
            self.queue.extend(nested)
            self.next_menu_batch()

    def next_menu_batch(self):
        self.frontier = self.queue[:MAX_BATCH]
        del self.queue[:MAX_BATCH]
        self.depth = 0

    def reset(self):
        self.frontier = [Path(i, self.source, i, self.history, self.sample) for i in self.roots]
        self.leaves = {}
        self.continuations = []
        self.depth = 0

    def expired(self):
        return time.monotonic() >= self.deadline

    def transition(self, path):
        if not self.combat:
            return Macro(path.frame, self.model.vocab).project(
                path.row, path.deck_index, self.model.catalog, mend_heals=self.mend_heals), True, None
        board = Battle(path.frame, self.model.vocab, self.model.catalog, self.trial * 1009 + self.depth)
        # Use identical sampled enemy plans and next-turn shuffle across
        # different-length candidate lines. Never use a save or game seed.
        if path.frame.actions[path.row, S.ActionCol.VERB] == S.Verb.END_TURN:
            board.seed = self.trial
            board.draw_rng.seed(self.trial)
        child = board.project(path.row)
        return child, board.end, board.finished

    def run_batch(self):
        projected, paths, states = [], [], []
        layer = self.frontier[:MAX_BATCH]
        self.frontier = self.frontier[MAX_BATCH:]
        for p in layer:
            if self.expired():
                return
            try:
                child, settled, terminal = self.transition(p)
                if terminal:
                    if not self.depth and not self.trial:
                        self.results[p.root] = dict(row=p.root, outcome=terminal)
                    continue
                hist = None
                if p.history is not None:
                    hist = p.history.fork()
                    hist.record(p.frame, p.sample, p.row)
                states.append((hist, None))
                projected.append(child)
                paths.append((p, settled))
            except (Unsupported, KeyError, IndexError, ValueError, OverflowError):
                # No score is preferable to inventing the outcome of a prompt.
                continue
        if not projected or self.expired():
            return
        before = time.monotonic()
        choices, _, values, _, samples = self.model.forward_batch_with_trunk(
            projected, states=states if self.history is not None else None, want_g=False,
            mutate_states=True, return_samples=True)
        self.last_batch = time.monotonic() - before
        if self.expired():
            return
        self.report["depth"] = max(self.report["depth"], self.depth + 1)
        for j, (p, settled) in enumerate(paths):
            value = float(values[j])
            if not np.isfinite(value):
                continue
            if self.route and p.root == self.roots[0]:
                child = projected[j]
                pick = int(choices[j])
                a = child.actions[pick]
                self.route_path = None
                if a[S.ActionCol.VERB] == S.Verb.TRAVEL:
                    node = child.table(S.Table.MAP_NODES)[a[S.ActionCol.SRC_ROW]]
                    coords = [int(node[S.MapNodeCol.ROW]), int(node[S.MapNodeCol.COL])]
                    trace = self.report.setdefault("route", [])
                    if coords not in trace and len(trace) < 32:
                        trace.append(coords)
                        self.route_path = Path(p.root, child, pick, states[j][0], samples[j])
            if p.deck_index is not None:
                samples_for_option = self.ranges.setdefault(p.root, [])
                samples_for_option.append(value)
                self.results[p.root] = dict(row=p.root, minimum=min(samples_for_option),
                                            maximum=max(samples_for_option), count=len(samples_for_option))
                continue
            if self.depth == 0 and not self.trial and p.frame is self.source:
                self.results[p.root] = dict(row=p.root, value=value, next_turn=self.combat and settled)
            if settled:
                self.leaves[p.root] = value
            else:
                self.continuations.append(Path(p.root, projected[j], int(choices[j]), states[j][0], samples[j]))

    def snapshot(self):
        # Only compare lines reaching the same horizon on exactly the same
        # scenario set. Distinct deck/menu projections are not repeated trials.
        rows = [dict(self.results[r]) for r in self.roots if r in self.results]
        if self.paired:
            common = set.intersection(*(set(s) for s in self.paired))
            for item in rows:
                root = item["row"]
                if root in common:
                    item["next_mean"] = sum(s[root] for s in self.paired) / len(self.paired)
            eligible = [r for r in self.roots if r in common]
            if len(eligible) >= 2 and len(self.paired) > 1:
                mat = np.array([[s[r] for r in eligible] for s in self.paired])
                # Match HUD precision. Float jitter and duplicate cards are ties.
                mat = np.round(mat, decimals=3)
                if len(np.unique(mat, axis=0)) > 1:
                    wins = mat == mat.max(axis=1, keepdims=True)
                    wins[wins.sum(axis=1) != 1] = False
                    for item in rows:
                        if item["row"] in common:
                            item["first"] = int(wins[:, eligible.index(item["row"])].sum())
                    self.report["compared"] = len(eligible)
            self.report["scenarios"] = len(self.paired)
        if self.tree is not None:
            self.report["search"] = self.tree.report()
        return dict(self.report, rows=rows, more=not self.finished,
                    elapsed_ms=round((time.monotonic() - self.start) * 1000, 1))

    def step(self):
        if self.expired() and not self.finished:
            if self.tree is not None:
                self.tree.stop("budget")
            self.finished = True
        if self.finished:
            return self.snapshot()
        started = time.monotonic()
        if self.tree is not None:
            self.tree.batch(MAX_BATCH)
            elapsed = time.monotonic() - started
            if not self.finished and time.monotonic() + elapsed >= self.deadline:
                self.tree.stop("budget")
            return self.snapshot()
        if len(self.legal) > 1 or (self.route and self.legal):
            self.run_batch()
        else:
            self.finished = True
        if not self.frontier:
            self.depth += 1
            self.frontier, self.continuations = self.continuations, []
        if not self.combat:
            if self.queue:
                self.next_menu_batch()
            elif self.route_path is not None and not self.expired():
                self.frontier = [self.route_path]
                self.route_path = None
            else:
                self.finished = True
        elif not self.frontier or self.depth >= self.depth_limit:
            if self.leaves and not self.expired():
                self.paired.append(self.leaves)
            self.trial += 1
            if self.trial >= self.trials or len(self.leaves) < 2:
                self.finished = True
            else:
                self.reset()
        # Include projection and tokenization cost in the admission check.
        self.last_batch = max(self.last_batch, time.monotonic() - started)
        if time.monotonic() + self.last_batch >= self.deadline:
            self.finished = True
        return self.snapshot()
