"""Incremental, session-local lookahead. Never produces a control action.

One client poll = at most one bounded forward call. A new observation discards
this job. All policy history used here is private to its individual path.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import numpy as np

from . import schema as S
from .battle import Battle, outlook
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


class Lookahead:
    def __init__(self, model, source, actions, mode, history=None):
        require(public(source) and mode in MODES)
        self.start = time.monotonic()
        self.model, self.source = model, source
        self.combat = source.kind == S.Kind.COMBAT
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
        self.roots = self.legal[:MAX_BATCH]
        self.report = dict(kind="combat" if self.combat else "route" if source.kind == S.Kind.MAP else "inventory",
                           legal=len(self.legal), budget_ms=self.budget, depth=0, scenarios=0, rows=[],
                           coop=source.n_seats > 1)
        if self.combat:
            self.report["intents"] = outlook(source, model.vocab)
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
        self.reset()

    def reset(self):
        self.frontier = [Path(i, self.source, i, self.history, self.sample) for i in self.roots]
        self.leaves = {}
        self.depth = 0

    def expired(self):
        return time.monotonic() >= self.deadline

    def transition(self, path):
        if not self.combat:
            return Macro(path.frame, self.model.vocab).project(path.row), True, None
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
        for p in self.frontier:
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
        self.frontier = []
        if not projected or self.expired():
            return
        before = time.monotonic()
        choices, _, values, _, samples = self.model.forward_batch_with_trunk(
            projected, states=states if self.history is not None else None, want_g=False,
            mutate_states=True, return_samples=True)
        self.last_batch = time.monotonic() - before
        if self.expired():
            return
        self.depth += 1
        self.report["depth"] = max(self.report["depth"], self.depth)
        for j, (p, settled) in enumerate(paths):
            value = float(values[j])
            if not np.isfinite(value):
                continue
            if self.depth == 1 and not self.trial:
                self.results[p.root] = dict(row=p.root, value=value, next_turn=self.combat and settled)
            if settled:
                self.leaves[p.root] = value
            else:
                self.frontier.append(Path(p.root, projected[j], int(choices[j]), states[j][0], samples[j]))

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
                if len(np.unique(mat, axis=0)) > 1:
                    wins = mat == mat.max(axis=1, keepdims=True)
                    wins[wins.sum(axis=1) != 1] = False
                    for item in rows:
                        if item["row"] in common:
                            item["first"] = int(wins[:, eligible.index(item["row"])].sum())
                    self.report["compared"] = len(eligible)
            self.report["scenarios"] = len(self.paired)
        return dict(self.report, rows=rows, more=not self.finished,
                    elapsed_ms=round((time.monotonic() - self.start) * 1000, 1))

    def step(self):
        if self.finished or self.expired():
            self.finished = True
            return self.snapshot()
        if len(self.legal) > 1:
            self.run_batch()
        else:
            self.finished = True
        if not self.combat:
            if len(self.legal) > MAX_BATCH and self.roots[-1:] != self.legal[-1:]:
                n = len(self.roots)
                self.roots = self.legal[:n + MAX_BATCH]
                self.frontier = [Path(i, self.source, i, self.history, self.sample) for i in self.roots[n:]]
                self.depth = 0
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
        if time.monotonic() + self.last_batch >= self.deadline:
            self.finished = True
        return self.snapshot()
