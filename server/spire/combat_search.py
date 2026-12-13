"""Policy-guided, paired Monte Carlo tree search for one public player turn.

A sweep visits every legal root once under the same draw/intent scenario.
Inside each root PUCT allocates subsequent visits. Values are backed up only
from the following player turn, never from mixed horizons. A combat clear or
a downed player is not a run result, so neither receives a synthetic value.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite, sqrt
from typing import Any

import numpy as np

from . import schema as S
from .battle import Battle
from .projection import Unsupported, require
from .proto import Frame


@dataclass
class Edge:
    row: int
    prior: float
    visits: int = 0
    total: float = 0.0
    # Chance outcomes are separate children even for the same action.
    children: dict[bytes, Node] = field(default_factory=dict)

    def observe(self, value):
        self.visits += 1
        self.total += value

    def score(self, parent_visits, average):
        q = self.total / self.visits if self.visits else average
        return q + self.prior * sqrt(parent_visits + 1) / (1 + self.visits)


@dataclass
class Node:
    frame: Frame
    edges: list[Edge]
    history: Any
    sample: Any
    value: float | None = None

    def select(self):
        visits = sum(e.visits for e in self.edges)
        average = sum(e.total for e in self.edges) / visits if visits else 0.0
        return max(self.edges, key=lambda e: e.score(visits, average))


@dataclass
class Walk:
    node: Node
    trace: list[Edge]

    @property
    def root(self):
        return self.trace[0].row


def policy(logits):
    """Use only finite model logits, preserving the upstream order for ties."""
    z = np.asarray(logits, dtype=np.float64)
    require(z.ndim == 1 and not np.isnan(z).any() and not np.isposinf(z).any())
    legal = np.flatnonzero(np.isfinite(z))
    require(len(legal))
    weights = np.exp(z[legal] - z[legal].max())
    weights /= weights.sum()
    return [Edge(int(i), float(p)) for i, p in zip(legal, weights)]


def eligible(reply):
    """Leave upstream forced choices and vetoes alone."""
    status = reply.get("status") or {}
    return (not reply.get("ux_guard_event") and not reply.get("character_mismatch")
            and not reply.get("auto_switch_error") and not status.get("cycle_banned")
            and not status.get("banned_rows") and not status.get("ux_guard_event")
            and not status.get("removal_rule") and status.get("rule_row") in (None, -1)
            and not status.get("ux_guard_banned_rows"))


class CombatSearch:
    def __init__(self, job, actions):
        self.job = job
        self.edges = [Edge(int(a["row"]), float(a["prob"])) for a in actions if not a["banned"]]
        require(len(self.edges) >= 2 and all(isfinite(e.prior) and e.prior >= 0 for e in self.edges))
        self.root = Node(job.source, self.edges, job.history, job.sample)
        self.expanded = 0
        self.backups = 0
        self.reused = 0
        self.reason = "running"
        self.unsupported = False
        self.endings = {}
        self.queue = []
        self.leaves = {}
        self.begin_sweep()

    def begin_sweep(self):
        self.queue = [Walk(self.root, [edge]) for edge in self.edges]
        self.leaves = {}

    def stop(self, reason):
        if self.unsupported:
            self.reason = "incomplete"
        elif self.endings:
            # A known combat ending is distinct from an unknown effect.
            # It has no next-turn value and cannot participate in backups.
            self.reason = "terminal"
        else:
            self.reason = reason
        self.job.finished = True
        self.queue.clear()

    def follow(self, walk, child, settled):
        root = walk.root
        if len(walk.trace) == 1 and not self.job.paired:
            self.job.results[root] = dict(row=root, value=child.value, next_turn=settled)
        if settled:
            self.leaves[root] = (walk.trace, child.value)
        elif len(walk.trace) < self.job.depth_limit:
            self.queue.append(Walk(child, [*walk.trace, child.select()]))
        else:
            self.unsupported = True

    def project(self, walk):
        frame = walk.node.frame
        row = walk.trace[-1].row
        # Scenario IDs come from the search itself, never the game's RNG.
        scenario = len(self.job.paired)
        if frame.actions[row, S.ActionCol.VERB] == S.Verb.END_TURN:
            seed = scenario
        else:
            seat = frame.table(S.Table.SEATS)[frame.gvals[S.G.ACTING_SEAT]]
            seed = (scenario << 32) + int(seat[S.SeatCol.CARDS_DRAWN_TURN])
        model = self.job.model
        board = Battle(frame, model.vocab, model.catalog, seed)
        child = board.project(row)
        if board.finished:
            self.endings[walk.root] = dict(row=walk.root, outcome=board.finished,
                                           scenario=scenario, path=[e.row for e in walk.trace])
            if len(walk.trace) == 1 and not self.job.paired:
                self.job.results[walk.root] = dict(row=walk.root, outcome=board.finished)
            return None, True
        return child, board.end

    def batch(self, limit):
        """Pause after one model batch to give new observations priority."""
        job = self.job
        pending = []
        while self.queue and len(pending) < limit:
            if job.expired():
                self.stop("budget")
                return
            walk = self.queue.pop(0)
            edge = walk.trace[-1]
            try:
                frame, settled = self.project(walk)
                if frame is None:
                    continue
                known = edge.children.get(frame.payload)
                if known is not None:
                    self.reused += 1
                    self.follow(walk, known, settled)
                    continue
                hist = walk.node.history
                if hist is not None:
                    hist = hist.fork()
                    hist.record(walk.node.frame, walk.node.sample, edge.row)
                pending.append((walk, frame, settled, hist))
            except (Unsupported, KeyError, IndexError, ValueError, OverflowError):
                # Preserve the other previews, but never promote from a subset.
                self.unsupported = True
        if pending and not job.expired():
            states = [(hist, None) for _, _, _, hist in pending] if job.history is not None else None
            _, logits, values, _, samples = job.model.forward_batch_with_trunk(
                [f for _, f, _, _ in pending], states=states, want_g=False,
                mutate_states=True, return_samples=True, strict_values=True)
            if not job.expired():
                for j, (walk, frame, settled, hist) in enumerate(pending):
                    value = float(values[j])
                    require(isfinite(value) and 0 <= value <= 1)
                    child = Node(frame, [] if settled else policy(logits[j]), hist, samples[j], value)
                    walk.trace[-1].children[frame.payload] = child
                    self.expanded += 1
                    job.report["depth"] = max(job.report["depth"], len(walk.trace))
                    self.follow(walk, child, settled)
        if job.expired():
            self.stop("budget")
        elif not self.queue:
            if self.endings or len(self.leaves) != len(self.edges):
                self.stop("terminal" if self.endings else "incomplete")
                return
            # Commit all roots together. Never back up a partial sample.
            for trace, value in self.leaves.values():
                for e in trace:
                    e.observe(value)
                    self.backups += 1
            job.paired.append({r: value for r, (_, value) in self.leaves.items()})
            if len(job.paired) >= job.trials:
                self.stop("complete")
            else:
                self.begin_sweep()

    def report(self):
        job = self.job
        original = self.edges[0].row
        result = dict(original=original, reason=self.reason, sweeps=len(job.paired),
                      nodes=self.expanded, backups=self.backups, cache_hits=self.reused)
        if self.endings:
            result["endings"] = list(self.endings.values())
        if not job.finished or self.reason not in ("complete", "budget"):
            return result
        if len(job.paired) < 2:
            result["reason"] = "insufficient"
            return result
        # Prefer the policy whenever the model cannot distinguish two lines
        # at display precision. Every matched trial must support the change.
        values = np.round([[s[e.row] for e in self.edges] for s in job.paired], 3)
        if len(np.unique(values, axis=0)) < 2:
            result["reason"] = "identical"
            return result
        best = max(self.edges, key=lambda e: e.total / e.visits)
        col = self.edges.index(best)
        if col == 0:
            result["reason"] = "policy"
        elif np.all(values[:, col] > values[:, 0]) and np.all(values[:, col] == values.max(axis=1)):
            result.update(choice=best.row, reason="consistent",
                          policy_mean=self.edges[0].total / self.edges[0].visits,
                          choice_mean=best.total / best.visits)
        else:
            result["reason"] = "mixed"
        return result
