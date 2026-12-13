"""Evaluate independent public combat snapshots, without connecting to a game.

Point --checkpoint at a trusted local model and pass one or more frame folders
for that character. Each observation starts with empty history. A changed row is
a search candidate, not an executed click or a measured change in win rate.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
from infer import AdvisorEngine
from spire.projection import public
from spire.proto import parse_frame
from spire.schema import Kind


def compare(engine, frame, mode):
    req = dict(op="infer", id=1, game="offline", peek=True)
    base = engine.handle_request(req, frame.payload)
    if not base.get("ok") or base.get("character_mismatch"):
        raise ValueError(base.get("error") or "wrong checkpoint for frame")
    reply = engine.handle_request(dict(req, id=2, lookahead=mode, combat_search=True), frame.payload)
    start = time.monotonic()
    while True:
        result = engine.handle_request(dict(op="lookahead", id=2), b"")
        if not result["more"]:
            break
    elapsed = round((time.monotonic() - start) * 1000, 1)
    if any(reply[key] != base[key] for key in ("actions", "pwin", "value", "status")):
        raise RuntimeError("original policy or value changed")
    search = result.get("search", {})
    row = base["actions"][0]["row"]
    reason = search.get("reason", "ineligible" if result.get("ok") else "unavailable")
    return dict(original=row, candidate=search.get("choice", row), reason=reason,
                sweeps=search.get("sweeps", 0), elapsed_ms=elapsed,
                endings=search.get("endings", []))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--mode", choices=["balanced", "deep"], default="balanced")
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--details", action="store_true")
    parser.add_argument("folders", type=Path, nargs="+")
    args = parser.parse_args()
    engine = AdvisorEngine(args.checkpoint, vocab_dir=ROOT / "vocab", device=args.device)
    counts, times = Counter(), []
    changed = 0
    for folder in args.folders:
        if not folder.is_dir():
            parser.error(f"missing folder {folder}")
        for path in sorted(folder.rglob("*.bin")):
            frame = parse_frame(path.read_bytes())
            if frame.kind != Kind.COMBAT or frame.n_actions < 2 or not public(frame):
                continue
            data = compare(engine, frame, args.mode)
            counts[data["reason"]] += 1
            times.append(data["elapsed_ms"])
            changed += data["candidate"] != data["original"]
            if args.details:
                print(json.dumps(dict(file=str(path), **data)), flush=True)
    if not times:
        parser.error("no eligible public combat snapshots")
    times.sort()
    print(json.dumps(dict(checkpoint=args.checkpoint.name, mode=args.mode, frames=len(times),
                          changed=changed, reasons=counts, p50_ms=times[(len(times) - 1) // 2],
                          p95_ms=times[(95 * len(times) - 1) // 100])))


if __name__ == "__main__":
    main()
