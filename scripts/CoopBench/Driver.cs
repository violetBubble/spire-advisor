using System.Diagnostics;
using System.Reflection;
using System.Text.Json;
using System.Text.Json.Nodes;
using Godot;
using HarmonyLib;
using MegaCrit.Sts2.Core.Combat;
using MegaCrit.Sts2.Core.Context;
using MegaCrit.Sts2.Core.Entities.Players;
using MegaCrit.Sts2.Core.Modding;
using MegaCrit.Sts2.Core.Models;
using MegaCrit.Sts2.Core.Models.Characters;
using MegaCrit.Sts2.Core.Multiplayer;
using MegaCrit.Sts2.Core.Multiplayer.Connection;
using MegaCrit.Sts2.Core.Nodes;
using MegaCrit.Sts2.Core.Nodes.CommonUi;
using MegaCrit.Sts2.Core.Nodes.Screens;
using MegaCrit.Sts2.Core.Nodes.Screens.CharacterSelect;
using MegaCrit.Sts2.Core.Nodes.Screens.Map;
using MegaCrit.Sts2.Core.Runs;
using MegaCrit.Sts2.Core.Saves;
using Environment = System.Environment;

// A test-only mod. Never included in the player package. The seed is supplied
// to the lobby and verified here only, never forwarded to the policy.
[ModInitializer(nameof(Init))]
public static class Driver
{
    static string? Env(string key) => Environment.GetEnvironmentVariable("SA_BENCH_" + key);
    static bool Host => Env("ROLE") == "host";
    static ushort Port => ushort.Parse(Env("PORT")!);
    static void HostPort(ref ushort __0) => __0 = Port;
    static void ClientPort(ref ushort __2) => __2 = Port;
    static void Report(object item) => File.AppendAllText(Env("LOG")!, JsonSerializer.Serialize(item) + "\n");
    static async Task Frame(SceneTree tree) => await tree.ToSignal(tree, SceneTree.SignalName.ProcessFrame);

    public static void Init()
    {
        if (Env("ROLE") is not ("host" or "guest") || Env("LOG") == null) return;
        var h = new Harmony("SpireAdvisor.IsolatedBenchmark");
        h.Patch(AccessTools.Method(typeof(NetHostGameService), nameof(NetHostGameService.StartENetHost)),
            prefix: new HarmonyMethod(typeof(Driver), nameof(HostPort)));
        h.Patch(AccessTools.Constructor(typeof(ENetClientConnectionInitializer),
            new[] { typeof(ulong), typeof(string), typeof(ushort) }),
            prefix: new HarmonyMethod(typeof(Driver), nameof(ClientPort)));
        Callable.From(Run).CallDeferred();
    }

    static async Task KeyPress(SceneTree tree, Key key)
    {
        foreach (var pressed in new[] { true, false })
        {
            Input.ParseInputEvent(new InputEventKey { Keycode = key, PhysicalKeycode = key, Pressed = pressed });
            await Frame(tree);
            await Frame(tree);
        }
    }

    static IEnumerable<Node> Children(Node parent)
    {
        foreach (var n in parent.GetChildren())
        {
            yield return n;
            foreach (var child in Children(n)) yield return child;
        }
    }

    static async void Run()
    {
        var tree = (SceneTree)Engine.GetMainLoop();
        try
        {
            var clock = Stopwatch.StartNew();
            int ascension = int.Parse(Env("ASCENSION") ?? "0");
            if (ascension is < 0 or > 10) throw new ArgumentOutOfRangeException(nameof(ascension));
            Engine.TimeScale = int.Parse(Env("SPEED") ?? "2"); // same animation speed for both arms
            var entry = AppDomain.CurrentDomain.GetAssemblies().Single(a => a.GetName().Name == "SpireAdvisor")
                .GetType("SpireAdvisor.Entry")!;
            var loopField = entry.GetField("Loop")!;
            Report(new { stage = "boot", version = entry.GetField("Version")!.GetRawConstantValue(), profile = OS.GetUserDataDir() });
            while (NRun.Instance == null && clock.Elapsed.TotalSeconds < 75)
            {
                if (NGame.Instance?.MainMenu?.SubmenuStack is { SubmenusOpen: true } stack
                    && stack.Peek() is NCharacterSelectScreen { Lobby: { } lobby })
                {
                    if (lobby.Players.Count == 2)
                    {
                        // Standard selection has no seed-edit UI callback. Both
                        // isolated clients supply the fixture before readying up.
                        lobby.Seed = Env("SEED")!;
                        SaveManager.Instance.SetFtuesEnabled(false);
                        NModalContainer.Instance?.Clear();
                        if (!Host) lobby.SetLocalCharacter(ModelDb.Character<Silent>(), false);
                        if (Host && lobby.Ascension != ascension)
                            lobby.SyncAscensionChange(ascension);
                        while (lobby.Ascension != ascension && clock.Elapsed.TotalSeconds < 75)
                            await Frame(tree);
                        if (lobby.Ascension != ascension || lobby.MaxAscension < ascension)
                            throw new Exception($"expected A{ascension}, lobby A{lobby.Ascension}, max A{lobby.MaxAscension}");
                        lobby.SetReady(true);
                        Report(new { stage = "ready", seed = lobby.Seed, ascension = lobby.Ascension });
                        break;
                    }
                }
                await Frame(tree);
            }
            while ((NRun.Instance == null || loopField.GetValue(null) == null
                    || NMapScreen.Instance is not { IsOpen: true, IsTravelEnabled: true })
                   && clock.Elapsed.TotalSeconds < 95) await Frame(tree);
            var rm = RunManager.Instance;
            var state = rm.DebugOnlyGetState() ?? throw new Exception("no active run");
            var player = LocalContext.GetMe((IPlayerCollection)state)!;
            var seat = state.GetPlayerSlotIndex(player);
            var team = state.Players.Select(p => p.Character.Id.Entry).ToArray();
            if (state.Rng.StringSeed != Env("SEED") || state.AscensionLevel != ascension ||
                seat != (Host ? 0 : 1) || !team.SequenceEqual(new[] {"IRONCLAD", "SILENT"}))
                throw new Exception($"unexpected lobby A{state.AscensionLevel} {state.Rng.StringSeed} {seat} {string.Join(",", team)}");
            var loop = loopField.GetValue(null)!;
            var auto = AccessTools.Field(loop.GetType(), "_autoPlay").GetValue(loop)!;
            bool Enabled() => (bool)auto.GetType().GetProperty("Enabled")!.GetValue(auto)!;
            if (Enabled()) throw new Exception("unexpected autoplay at boot");
            bool check = Env("CHECK") == "1";
            if (check)
            {
                await KeyPress(tree, Key.F11);
                var settings = AccessTools.Field(loop.GetType(), "_settings").GetValue(loop)!;
                var panel = (Node)AccessTools.Field(settings.GetType(), "_panel").GetValue(settings)!;
                Button Toggle(string label) => Children(panel).OfType<Button>().Single(b => b.Text.StartsWith(label));
                var advice = Toggle("纯建议");
                var joint = Toggle("联机联合推演");
                if (!joint.Text.Contains("● 开")) throw new Exception("joint setting not active");
                Toggle("自动爬塔 (").EmitSignal(Button.SignalName.Pressed);
                if (!Enabled()) throw new Exception("settings failed to start autoplay");
                advice.EmitSignal(Button.SignalName.Pressed);
                if (Enabled()) throw new Exception("advice lock failed to stop active F10");
                Toggle("自动爬塔 (").EmitSignal(Button.SignalName.Pressed);
                if (Enabled()) throw new Exception("autoplay bypassed settings lock");
                await KeyPress(tree, Key.F11);
                await KeyPress(tree, Key.F10);
                if (Enabled()) throw new Exception("F10 bypassed advice lock");
                await KeyPress(tree, Key.F11);
                advice.EmitSignal(Button.SignalName.Pressed);
                if (Enabled()) throw new Exception("unexpected restart on unlock");
                await KeyPress(tree, Key.F11);
                Report(new { stage = "input_lock", ok = true });
            }
            await KeyPress(tree, Key.F10);
            if (!Enabled()) throw new Exception("F10 did not engage");
            Report(new { stage = "start", seat, team, seed = state.Rng.StringSeed, ascension = state.AscensionLevel });
            double next = 0;
            string? lastReport = null;
            double resume = 0;
            var analysis = AccessTools.Field(loop.GetType(), "_analysis");
            while (rm.IsInProgress && !rm.HasRunEnded)
            {
                // Give both clients a stable opening observation for the
                // smoke check. Full benchmark games never stop or pause F10.
                if (check && resume == 0 && CombatManager.Instance.DebugOnlyGetState()?.RoundNumber >= 1)
                {
                    resume = clock.Elapsed.TotalSeconds + 8;
                    await KeyPress(tree, Key.F10);
                    if (Enabled()) throw new Exception("could not pause for the opening observation");
                }
                if (resume > 0 && clock.Elapsed.TotalSeconds >= resume)
                {
                    resume = -1;
                    await KeyPress(tree, Key.F10);
                    if (!Enabled()) throw new Exception("could not resume after the opening observation");
                }
                if (check && analysis.GetValue(loop) is JsonObject report && report["joint"] is JsonObject plan
                    && (bool?)report["more"] == false && report["id"]?.ToString() != lastReport)
                {
                    lastReport = report["id"]?.ToString();
                    Report(new { stage = "joint", floor = state.TotalFloor, sample = plan, time = report["elapsed_ms"] });
                }
                if (clock.Elapsed.TotalSeconds >= next)
                {
                    var round = CombatManager.Instance.DebugOnlyGetState()?.RoundNumber;
                    Report(new { stage = "sample", floor = state.TotalFloor, room = state.CurrentRoom?.GetType().Name,
                        hp = state.Players.Select(p => p.Creature.CurrentHp).ToArray(), round, enabled = Enabled() });
                    next = clock.Elapsed.TotalSeconds + 3;
                }
                await Frame(tree);
            }
            string status = !rm.HasRunEnded || rm.IsAbandoned ? "aborted" :
                rm.WinTime > 0 ? "win" : state.IsGameOver ? "loss" : "unknown";
            Report(new { stage = "end", status, floor = state.TotalFloor, seconds = clock.Elapsed.TotalSeconds });
            // The runner closes both processes after BOTH reports are durable.
        }
        catch (Exception ex) { Report(new { stage = "error", message = ex.ToString() }); }
    }
}
