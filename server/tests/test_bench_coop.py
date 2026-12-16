"""Guard the win-rate denominator and distinguish live choices from previews."""
from argparse import Namespace
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

SPEC = spec_from_file_location("bench_coop", Path(__file__).resolve().parents[2] / "scripts/bench_coop.py")
bench = module_from_spec(SPEC)
SPEC.loader.exec_module(bench)


class BenchTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.logs = [[dict(stage="start", seat=i, seed="TEST", team=["IRONCLAD", "SILENT"],
                           ascension=0), dict(stage="end", status="win", floor=45)] for i in range(2)]

    def save(self, role, *rows):
        folder = self.root / role / "advisor"
        folder.mkdir(parents=True)
        (folder / "decisions.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows) + "{")

    def result(self):
        return bench.outcome(self.root, "TEST", "search", self.logs, "win", 800.05)

    def test_live_actions_and_validated_start(self):
        report = dict(joint=dict(reason="complete", responses=[dict(row=1)]), search=dict(choice=1))
        change = dict(kind="Combat", chosen=1, agrees=False, lookahead=report)
        self.save("host", change, dict(change, chosen=-1), dict(change, kind="Map"))
        self.assertEqual(self.result()["status"], "no_actions")
        self.save("guest", dict(change, chosen=0, agrees=True))
        r = self.result()
        self.assertEqual(r["status"], "win")
        self.assertEqual(r["combat_actions"], 2)
        self.assertEqual(r["joint_complete"], 2)
        self.assertEqual(r["joint_responses"], 2)
        self.assertEqual(r["confirmed_search_changes"], 1)
        self.assertEqual(r["joint_changes"], 1)
        self.logs[1][0]["seed"] = "WRONG"
        self.assertEqual(self.result()["status"], "setup_error")
        self.logs = [self.logs[0] + [dict(self.logs[0][0], seat=1)], []]
        self.assertEqual(self.result()["status"], "setup_error")

    def test_preview_and_pending_search_do_not_count_as_finished_searches(self):
        def played(state, reason=None):
            report = dict(joint=dict(reason=state))
            if reason:
                report["search"] = dict(reason=reason)
            return dict(kind="Combat", chosen=0, agrees=True, lookahead=report)
        self.save("host", played("running"), played("complete"), played("running", "incomplete"))
        self.save("guest", played("complete", "policy"), played("running", "running"))
        r = self.result()
        self.assertEqual((r["joint_reports"], r["joint_preview_only"]), (5, 2))
        self.assertEqual((r["joint_complete"], r["joint_search_complete"]), (2, 1))
        self.assertEqual(r["joint_search_reasons"], dict(policy=1, running=1, incomplete=1))
        self.assertEqual(r["joint_changes"], 0)

    def test_only_paired_terminal_results_enter_statistics(self):
        def group(seed, *outcomes):
            return [dict(seed=seed, arm=arm, status=outcome, seconds=10, floor=12)
                    for arm, outcome in zip(("base", "search"), outcomes)]
        rows = group("A", "win", "timeout") + group("B", "loss") + group("C", "client_exit", "win")
        self.assertNotIn("win_delta_pp", bench.summary(rows))
        rows += group("D", "loss", "win") + group("E", "loss", "loss")
        r = bench.summary(rows)
        self.assertEqual((r["pairs"], r["excluded"]), (2, 3))
        self.assertEqual(r["win_delta_pp"], 50)
        self.assertEqual((r["base_only_wins"], r["search_only_wins"]), (0, 1))

    def test_ascension_on_both_peers_and_pair_key(self):
        for role, events in zip(bench.ROLES, self.logs):
            self.save(role, dict(kind="Combat", chosen=1))
            events[0]["ascension"] = 10
        self.assertEqual(self.result()["status"], "setup_error")
        def trial():
            return bench.outcome(self.root, "TEST", "search", self.logs, "win", 2, 10)
        row = trial()
        self.assertEqual((row["ascension"], row["status"]), (10, "win"))
        self.logs[1][0]["ascension"] = 0
        self.assertEqual(trial()["status"], "setup_error")
        self.assertEqual(bench.summary([row, dict(row, ascension=0, arm="base")])["pairs"], 0)
        self.assertEqual(bench.summary([row, dict(row, arm="base")])["pairs"], 1)

    def test_solo_control_only_toggles_joint(self):
        args = Namespace(port=44100, udp=44500, speed=1, mode="deep", check=False,
                         baseline="solo", frames=False, ascension=0)
        (self.root / str(args.udp) / "host/mods/SpireAdvisor").mkdir(parents=True)
        def settings(arm):
            folder = self.root / arm
            with patch.object(bench, "WORK", self.root), patch.object(bench, "start"):
                bench.launch(None, args, folder, "TEST", arm, "host")
            return json.loads((folder / "host/settings.json").read_text())
        base, search = settings("base"), settings("search")
        self.assertTrue(base["combat_search"])
        self.assertEqual(base["lookahead"], "deep")
        self.assertFalse(base["joint_combat"])
        self.assertEqual(dict(base, joint_combat=True), search)
        args.ascension = 10
        settings("a10")
        save = self.root / "a10/host/CoopBench-host/default/1/modded/profile1/saves/progress.save"
        self.assertEqual(json.loads(save.read_text())["preferred_multiplayer_ascension"], 10)
        self.assertFalse((self.root / "base/host/CoopBench-host/default/1/modded").exists())
        args.baseline = "off"
        self.assertEqual(settings("control")["lookahead"], "off")
