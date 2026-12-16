"""Run paired, fixed-seed STS2 games using isolated Windows clients and real F10 actions."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time
from contextlib import ExitStack
from datetime import datetime
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "mod/obj/CoopBench"
ROLES = ("host", "guest")
VALID = ("win", "loss")


def data(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def records(path):
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def prepare(game, role, udp):
    peer = WORK / str(udp) / role
    peer.mkdir(parents=True, exist_ok=True)
    # Never run inside the Steam installation, link saves, or load its other mods.
    for source in [*game.glob("*.dll"), game / "SlayTheSpire2.exe", game / "SlayTheSpire2.pck",
                   game / "release_info.json", *game.glob("steam_appid.txt"),
                   *(game / "data_sts2_windows_x86_64").rglob("*")]:
        if not source.is_file():
            continue
        dst = peer / source.relative_to(game)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.exists() or (source.stat().st_size, source.stat().st_mtime_ns) != (
                dst.stat().st_size, dst.stat().st_mtime_ns):
            shutil.copy2(source, dst)
    (peer / "override.cfg").write_text('[application]\nconfig/use_custom_user_dir=true\n'
                                       f'config/custom_user_dir_name="CoopBench-{role}"\n')
    driver = peer / "mods/CoopBench"
    driver.mkdir(exist_ok=True, parents=True)
    data(driver / "CoopBench.json", dict(id="CoopBench", name="CoopBench", version="1.0.0",
                                         has_dll=True, affects_gameplay=False))
    shutil.copy2(ROOT / "scripts/CoopBench/bin/Release/net9.0/CoopBench.dll", driver)
    mod = peer / "mods/SpireAdvisor"
    mod.mkdir(exist_ok=True)
    shutil.copy2(ROOT / "mod/bin/Release/net9.0/SpireAdvisor.dll", mod)
    shutil.copy2(ROOT / "mod/SpireAdvisor.json", mod)
    shutil.copytree(ROOT / "vocab", mod / "vocab", dirs_exist_ok=True)
    return peer


def start(stack, args, cwd, log, env):
    proc = subprocess.Popen(args, cwd=cwd, env=env, stdout=stack.enter_context(log.open("wb")),
                            stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
    def close():
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=15)
    stack.callback(close)
    return proc


def launch(stack, args, path, seed, arm, role):
    peer = WORK / str(args.udp) / role
    out = path / role
    profile = out / f"CoopBench-{role}/default/1"
    profile.mkdir(parents=True)
    data(profile / "settings.save", dict(schema_version=8, mod_settings={"mods_enabled": True},
                                          skip_intro_logo=True, fps_limit=60))
    if args.ascension:
        # Only the per-trial modded profile. Leave the player's unlocks untouched.
        saves = profile / "modded/profile1/saves"
        saves.mkdir(parents=True)
        data(saves / "progress.save", dict(schema_version=27,
             max_multiplayer_ascension=args.ascension, preferred_multiplayer_ascension=args.ascension))
    search = arm == "search" or args.baseline == "solo"
    config = dict(server_host="127.0.0.1", server_port=args.port, auto_manage_server=False, scan_interval_ms=80,
                  log_decisions=True, dump_frames=args.frames, language="zh", autoplay_enabled=False,
                  combat_search=search, lookahead=args.mode if search else "off",
                  joint_combat=arm == "search", autoplay_hover_clear_ms=0,
                  autoplay_double_click_guard_ms=1250, autoplay_delay_shop_open_ms=650)
    for k in ("combat_card", "combat_end_turn", "macro", "card_select", "map", "auto_proceed"):
        config["autoplay_delay_" + k + "_ms"] = 160
    data(peer / "mods/SpireAdvisor/SpireAdvisor.config.json", config)
    data(out / "settings.json", config)
    env = dict(os.environ, APPDATA=str(out), SPIRE_ADVISOR_LOG_DIR=str(out / "advisor"),
               SA_BENCH_ASCENSION=str(args.ascension), SA_BENCH_SPEED=str(args.speed), SA_BENCH_CHECK=str(int(args.check)), SA_BENCH_ROLE=role, SA_BENCH_SEED=seed, SA_BENCH_PORT=str(args.udp),
               SA_BENCH_LOG=str(out / "run.jsonl"))
    mode = "host_standard" if role == "host" else "join"
    return start(stack, [peer / "SlayTheSpire2.exe", "--headless", "--max-fps", "60",
                         "--log-file", out / "game.log", "--force-steam=off", "--fastmp=" + mode],
                 peer, out / "stdout.log", env)


def run(args, folder, seed, arm):
    path = folder / seed / arm
    print(seed, arm, path, flush=True)
    begin = time.monotonic()
    status = "timeout"
    with ExitStack() as stack:
        host = launch(stack, args, path, seed, arm, "host")
        # Wait for the host lobby before asking the guest to connect.
        while time.monotonic() - begin < 65:
            log = path / "host/game.log"
            if host.poll() is not None or (log.exists() and "StartRunLobby" in log.read_text(errors="replace")):
                break
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                try:
                    probe.bind(("0.0.0.0", args.udp))
                except OSError:
                    break
            time.sleep(.2)
        guest = launch(stack, args, path, seed, arm, "guest")
        while True:
            logs = [list(records(path / r / "run.jsonl")) for r in ROLES]
            if any(e["stage"] == "error" for events in logs for e in events):
                status = "driver_error"
                break
            if args.check and all(any(e["stage"] == "input_lock" for e in lines) for lines in logs):
                if (all(any(e["stage"] == "joint" and e["sample"].get("hand_source") == "dealt" for e in lines) for lines in logs)
                        and any(e["stage"] == "joint" and e["sample"].get("hand_source") == "dealt"
                                and e["sample"]["reason"] == "complete"
                                for lines in logs for e in lines)):
                    status = "verified"
                    break
            if all(events and events[-1]["stage"] == "end" for events in logs):
                left, right = [events[-1] for events in logs]
                status = left["status"] if (left["status"], left["floor"]) == (
                    right["status"], right["floor"]) else "disagree"
                break
            if host.poll() is not None or guest.poll() is not None:
                status = "client_exit"
                break
            if time.monotonic() - begin > args.timeout:
                break
            time.sleep(.5)
    result = outcome(path, seed, arm, logs, status, time.monotonic() - begin, args.ascension)
    data(path / "result.json", result)
    print(result, flush=True)
    return result


def outcome(path, seed, arm, logs, status, elapsed, ascension=0):
    starts = [e for events in logs for e in events if e["stage"] == "start"]
    if (len(logs) != 2 or any(sum(e["stage"] == "start" for e in events) != 1 for events in logs)
            or any(e.get("seed") != seed or e.get("seat") != i or e.get("ascension") != ascension
                   or e.get("team") != ["IRONCLAD", "SILENT"] for i, e in enumerate(starts))):
        status = "setup_error"
    actions = []
    for role in ROLES:
        played = [e for f in (path / role / "advisor").glob("decisions*.jsonl")
                  for e in records(f) if e.get("chosen", -1) >= 0 and e.get("kind") == "Combat"]
        if not played and status in VALID:
            status = "no_actions"
        actions.extend(played)
    reports = [e["lookahead"] for e in actions if e.get("lookahead")]
    joint = [r for r in reports if "joint" in r]
    # A visible joint preview without a search object cannot affect F10.
    # Preserve the last reason at click time, even if the preview keeps running.
    searches = [r for r in joint if isinstance(r.get("search"), dict)]
    reasons = Counter(r["search"].get("reason") or "unknown" for r in searches)
    changed = [e for e in actions if e.get("agrees") is False and
               ((e.get("lookahead") or {}).get("search") or {}).get("choice") == e["chosen"]]
    result = dict(seed=seed, ascension=ascension, arm=arm, status=status, seconds=round(elapsed, 1),
                  floor=max((e.get("floor", 0) for events in logs for e in events), default=0),
                  reports=len(reports), joint_reports=len(joint), confirmed_search_changes=len(changed),
                  joint_responses=sum(bool(r["joint"].get("responses")) for r in joint),
                  joint_preview_only=len(joint) - len(searches),
                  joint_search_reasons=dict(reasons),
                  joint_search_complete=sum(r["joint"]["reason"] == "complete" for r in searches),
                  joint_changes=sum("joint" in e["lookahead"] for e in changed),
                  joint_complete=sum(r["joint"]["reason"] == "complete" for r in joint),
                  combat_actions=len(actions), deviations=sum(e.get("agrees") is False for e in actions))
    return result


def summary(results):
    paired = {}
    for row in results:
        paired.setdefault((row["seed"], row.get("ascension", 0)), {})[row["arm"]] = row
    complete = [p for p in paired.values() if all(p.get(k, {}).get("status") in VALID for k in ("base", "search"))]
    report = dict(pairs=len(complete), excluded=len(paired) - len(complete), results=results)
    if complete:
        for k in ("base", "search"):
            report[k] = dict(win_rate=mean(p[k]["status"] == "win" for p in complete),
                             avg_floor=mean(p[k]["floor"] for p in complete),
                             avg_seconds=mean(p[k]["seconds"] for p in complete))
        report["win_delta_pp"] = 100 * (report["search"]["win_rate"] - report["base"]["win_rate"])
        report["search_only_wins"] = sum(p["search"]["status"] == "win" != p["base"]["status"] for p in complete)
        report["base_only_wins"] = sum(p["base"]["status"] == "win" != p["search"]["status"] for p in complete)
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--game", required=True, type=Path)
    ap.add_argument("--models", required=True, type=Path)
    ap.add_argument("--ascension", type=int, choices=range(11), default=0)
    ap.add_argument("--seeds", nargs="+", default=["C00PTEST1234"])
    ap.add_argument("--port", default=47931, type=int)
    ap.add_argument("--udp", default=33791, type=int)
    ap.add_argument("--timeout", default=5400, type=int)
    ap.add_argument("--speed", type=int, choices=range(1, 9), default=2,
                    help="Godot time scale in both isolated games (default 2)")
    ap.add_argument("--parallel", action="store_true", help="four clients, two servers, uses adjacent ports")
    ap.add_argument("--frames", action="store_true")
    ap.add_argument("--check", action="store_true", help="only test input locks and live co-op projections")
    ap.add_argument("--baseline", choices=("off", "solo"), default="off",
                    help="off disables all lookahead, solo keeps single-seat search in the control game")
    ap.add_argument("--mode", choices=("balanced", "deep"), default="balanced")
    args = ap.parse_args()
    if sys.platform != "win32" or not all(re.fullmatch("[A-Z0-9]{1,12}", s)
                                          and not re.fullmatch("NUL|CON|PRN|AUX|(?:COM|LPT)[1-9]", s)
                                          for s in args.seeds):
        ap.error("requires Windows and 1-12 uppercase letters or digits per seed")
    args.seeds = [s.replace("O", "0") for s in args.seeds]
    if len(set(args.seeds)) != len(args.seeds):
        ap.error("duplicate seeds")
    args.models = args.models.resolve()
    if not all(1024 <= port <= 65535 for port in (args.port, args.udp)):
        ap.error("use TCP and UDP ports from 1024 to 65535")
    if args.timeout <= 0:
        ap.error("positive timeout required")
    if args.check and len(args.seeds) != 1:
        ap.error("--check accepts one seed")
    if args.check and args.parallel:
        ap.error("--check runs a single pair of clients")
    if args.parallel and max(args.port, args.udp) == 65535:
        ap.error("parallel comparison also requires the next ports")
    folder = WORK / str(args.udp) / datetime.now().strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True)
    print(folder, flush=True)
    lanes = [args]
    if args.parallel:
        lanes.append(argparse.Namespace(**dict(vars(args), port=args.port + 1, udp=args.udp + 1)))
    for lane in lanes:
        for port, kind in [(lane.port, socket.SOCK_STREAM), (lane.udp, socket.SOCK_DGRAM)]:
            with socket.socket(socket.AF_INET, kind) as probe:
                probe.bind(("0.0.0.0", port))
        for role in ROLES:
            prepare(args.game.resolve(), role, lane.udp)

    def digest(p):
        return hashlib.sha256(p.read_bytes()).hexdigest()

    files = [Path(__file__).resolve(), ROOT / "mod/SpireAdvisor.json",
             *sorted((ROOT / "vocab").rglob("*.json")), ROOT / "mod/bin/Release/net9.0/SpireAdvisor.dll",
             ROOT / "scripts/CoopBench/bin/Release/net9.0/CoopBench.dll",
             *sorted((ROOT / "server").glob("*.py")), *sorted((ROOT / "server/spire").glob("*.py"))]
    data(folder / "manifest.json", dict(game=json.loads((args.game / "release_info.json").read_text()),
         code={p.relative_to(ROOT).as_posix(): digest(p) for p in files},
         weights={p.name:digest(p) for p in args.models.glob("*.pt")}, seeds=args.seeds, ascension=args.ascension,
         speed=args.speed, parallel=args.parallel, baseline=args.baseline, check=args.check, mode=args.mode, timeout=args.timeout))
    with ExitStack() as stack:
        for i, lane in enumerate(lanes):
            start_server(stack, lane, folder, str(i))
        if args.check:
            trial = run(args, folder, args.seeds[0], "search")
            sys.exit(0 if trial["status"] == "verified" else 2)
        results = []
        with ThreadPoolExecutor(max_workers=len(lanes)) as pool:
            for i, seed in enumerate(args.seeds):
                order = ("base", "search") if i % 2 == 0 else ("search", "base")
                pending = [pool.submit(run, lanes[k % len(lanes)], folder, seed, arm)
                           for k, arm in enumerate(order)]
                for future in as_completed(pending):
                    results.append(future.result())
                    data(folder / "summary.json", summary(results))
                if any(r["status"] == "setup_error" for r in results):
                    raise RuntimeError("client setup failed, see run.jsonl and game.log")
        if summary(results)["excluded"]:
            sys.exit(2)


def start_server(stack, args, folder, tag):
    log = folder / f"server-{tag}.log"
    server = start(stack, [sys.executable, "-B", "server/advisor_server.py", "--device", "cpu",
                            "--models-dir", args.models, "--port", str(args.port), "--log", log],
                   ROOT, folder / f"server-{tag}-out.log", dict(os.environ, OMP_NUM_THREADS="2", MKL_NUM_THREADS="2"))
    for _ in range(180):
        if server.poll() is not None:
            raise RuntimeError("server failed, see " + str(log))
        if log.exists() and "READY listening" in log.read_text(errors="replace"):
            return
        time.sleep(.5)
    raise TimeoutError("inference service did not start")


if __name__ == "__main__":
    main()
