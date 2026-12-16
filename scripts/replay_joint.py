"""Replay co-op observations and the matching dealt-hand snapshots. No lobby, seed or game process required."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

from infer import AdvisorEngine, discover_character_ckpts_by_mode
from spire.joint import Joint
from spire.lookahead import Lookahead
from spire.projection import Unsupported, public
from spire.proto import parse_frame
from spire.schema import G, Kind, SeatCol, Table


def observations(paths, ascension, floors, first):
    seen = set()
    for parent in paths:
        files = sorted(parent.rglob("*.deck")) if parent.is_dir() else [parent]
        for file in files:
            if file.suffix != ".deck":
                raise ValueError(f"expected a .deck file or directory: {file}")
            frame = parse_frame(file.with_suffix(".bin").read_bytes(), verify_hashes=True)
            deck = parse_frame(file.read_bytes(), verify_hashes=True)
            g = frame.gvals
            if not public(frame) or not public(deck) or frame.kind != Kind.COMBAT:
                raise ValueError(f"expected public observations: {file}")
            if g[G.ASCENSION] != deck.gvals[G.ASCENSION]:
                raise ValueError(f"mismatched ascension: {file}")
            if ascension is not None and g[G.ASCENSION] != ascension:
                continue
            if floors and g[G.TOTAL_FLOOR] not in floors:
                continue
            seat = int(g[G.ACTING_SEAT])
            if frame.n_actions < 2 or not any(i != seat and r[SeatCol.ALIVE] and not r[SeatCol.READY_TO_END_TURN]
                                               for i, r in enumerate(frame.table(Table.SEATS))):
                continue
            key = (file.parent.resolve(), seat, g[G.TOTAL_FLOOR], g[G.COMBAT_ROUND]) if first else file.resolve()
            if key not in seen:
                seen.add(key)
                yield file, frame, deck


def replay(engine, frame, deck, mode, coverage, hand_packet):
    # Enumerate the recorded legal actions. This is a transition coverage
    # test with the real continuation policies, never an F10 recommendation.
    rows = [dict(row=i, banned=False) for i in range(frame.n_actions)]
    models = {}
    for i, player in enumerate(frame.table(Table.SEATS)):
        role = engine.model.vocab.name("character", int(player[SeatCol.CHARACTER_ID]))
        model = engine._party_model(role, False)
        if model is None or frame.vocab_hash not in model.accepted_vocab_hashes:
            raise ValueError(f"missing compatible standard checkpoint for {role}")
        models[i] = model
    hero = models[int(frame.gvals[G.ACTING_SEAT])]
    if hero.vocab.name("enum:GameMode", int(frame.gvals[G.GAME_MODE])) != "Standard":
        raise ValueError("this replay uses standard mode checkpoints")
    try:
        job = Lookahead(hero, frame, rows, mode, search=False)
        if coverage:
            # Preserve depth, sampling and model choices. Only remove the
            # wall clock in this offline job so mechanics can be isolated.
            job.deadline = float("inf")
        joint = Joint(job, deck, models, False, hand_packet)
    except Unsupported:
        return dict(reason="ineligible", evaluated=0, groups=0, roots=frame.n_actions)
    while not joint.done:
        result = joint.step()
    return dict(reason=result["joint"]["reason"], evaluated=len(result["rows"]),
                groups=result["scenarios"], roots=frame.n_actions, elapsed_ms=result["elapsed_ms"])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("paths", nargs="+", type=Path, help="client log folders or individual .deck files")
    ap.add_argument("--models", required=True, type=Path)
    ap.add_argument("--ascension", type=int, choices=range(11))
    ap.add_argument("--floors", type=int, nargs="+")
    ap.add_argument("--first-per-turn", action="store_true")
    ap.add_argument("--mode", choices=("balanced", "deep"), default="balanced")
    ap.add_argument("--coverage", action="store_true", help="offline only, remove wall time limit")
    ap.add_argument("--details", action="store_true")
    args = ap.parse_args()
    models, _ = discover_character_ckpts_by_mode(args.models.resolve())
    if not models:
        ap.error("no standard checkpoints")
    engine = AdvisorEngine(next(iter(models.values())), vocab_dir=ROOT / "vocab",
                           device="cpu", models_dir=args.models, char_ckpts=models)
    reasons = Counter()
    roots = evaluated = 0
    for path, frame, deck in observations(args.paths, args.ascension, args.floors, args.first_per_turn):
        packet = path.with_suffix(".hands")
        if not packet.is_file():
            ap.error(f"no dealt-hand snapshot for {path} (use coop.14+ recordings)")
        result = replay(engine, frame, deck, args.mode, args.coverage, packet.read_bytes())
        reasons[result["reason"]] += 1
        roots += result["roots"]
        evaluated += result["evaluated"]
        if args.details:
            print(json.dumps(dict(file=str(path), floor=int(frame.gvals[G.TOTAL_FLOOR]), **result)), flush=True)
    if not reasons:
        ap.error("no eligible co-op observations")
    print(json.dumps(dict(mode=args.mode, coverage=args.coverage, frames=sum(reasons.values()),
                          reasons=reasons, roots=roots, roots_with_estimates=evaluated)))


if __name__ == "__main__":
    main()
