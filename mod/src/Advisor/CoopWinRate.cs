using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json.Nodes;
using MegaCrit.Sts2.Core.Entities.Players;
using SpireAdvisor.Decisions;
using SpireAdvisor.Net;
using SpireHost.Driver;

namespace SpireAdvisor.Advisor;

internal readonly record struct WinRateOption(string Caption, string Detail, double? Value, bool IsImpact = false)
{
    // Values are fractions throughout. Only a probability gets a percent sign.
    public string Formatted => Value is not double value ? "—" : IsImpact
        ? (value * 100).ToString("+0.0;-0.0;0.0") + " pp"
        : (value * 100).ToString("0.0") + "%";
}

/// <summary>One shared win estimate and the sensitivity of that estimate to each seat's public resources.</summary>
internal sealed class CoopWinRate
{
    private RunContext? _context;
    private double _observedStrength;
    private double? _localBaseline, _teamBaseline;
    private double _meanStrength, _requestedStrength;
    private int _covered, _requestedFloor;
    private long _pending;
    private double _nextCheck, _nextRetry;
    private ulong _lastOverview;
    private bool _expectTeam;

    public IReadOnlyList<WinRateOption>? Options { get; private set; }
    public int Selected { get; private set; }
    public bool HasOverview => _teamBaseline.HasValue || _pending != 0;

    public void Select(int index)
    {
        if (Options != null && index >= 0 && index < Options.Count)
        {
            Selected = index;
        }
    }

    public void Refresh(RunContext? context)
    {
        if (context?.IsMultiplayer != true || context.Run.Players.Count < 2)
        {
            context = null;
        }
        if (!ReferenceEquals(context, _context))
        {
            _context = context;
            ResetEstimate();
            Selected = 0;
        }
        if (context == null)
        {
            Options = null;
            return;
        }

        bool zh = Labels.Chinese;
        IReadOnlyList<Player> players = context.Run.Players;
        var options = new WinRateOption[players.Count + 1];
        Span<double> strengths = stackalloc double[players.Count];
        double totalStrength = 0;
        for (int seat = 0; seat < players.Count; seat++)
        {
            strengths[seat] = Strength(players[seat]);
            totalStrength += strengths[seat];
        }

        _meanStrength = totalStrength / players.Count;
        bool localOnly = !_expectTeam && _teamBaseline == null && _localBaseline != null;
        string team = localOnly ? (zh ? "本机估算" : "Local estimate") : (zh ? "团队胜率" : "Team win");
        string detail = _covered > 0
            ? team + (zh ? $"（已评估 {_covered}/{players.Count} 席）" : $" ({_covered}/{players.Count} seats evaluated)")
            : team;
        double? teamWin = Estimate(_meanStrength);
        options[0] = new WinRateOption(team, detail, teamWin);
        for (int seat = 0; seat < players.Count; seat++)
        {
            Player player = players[seat];
            bool own = seat == context.LocalSeat;
            string caption = zh
                ? (own ? "我的资源影响" : $"{seat + 1}号位资源影响")
                : (own ? "Your resource impact" : $"Seat {seat + 1} resource impact");
            string name = player.Creature.Name.Replace('\r', ' ').Replace('\n', ' ');
            string seatDetail = zh
                ? $"{seat + 1}号位 · {name}{(own ? "（自己）" : "")} · 资源影响"
                : $"Seat {seat + 1} · {name}{(own ? " (you)" : "")} · Resource impact";
            // Replacing just this seat's score with the other seats' mean makes that the new team mean.
            // Keep the original model baseline fixed, including for the local player.
            double others = (totalStrength - strengths[seat]) / (players.Count - 1);
            options[seat + 1] = new WinRateOption(caption, seatDetail, teamWin - Estimate(others), IsImpact: true);
        }

        Options = options;
        if (Selected >= options.Length)
        {
            Selected = 0;
        }
    }

    /// <summary>Value each seat's public map view. These frames never enter the policy or auto-play path.</summary>
    public void RequestOverview(AdvisorClient client, FrameSource frames, double now, ref long serial)
    {
        if (_context is not { } context || !client.Connected || client.Hello?["team_win"]?.GetValue<bool>() != true
            || context.Run.Players.Count > 4 || now < _nextCheck || context.RunManager.IsChangingRooms
            || context.Run.Map == null || (_pending != 0 && now < _nextRetry))
        {
            return;
        }
        _nextCheck = now + 750;
        try
        {
            var map = new MapContext { Map = context.Run.Map, PartyOverview = true };
            map.Travelable.AddRange(MapRoute.NextPoints(context.Run));
            map.Travelable.Sort(static (a, b) => a.coord.row != b.coord.row
                ? a.coord.row.CompareTo(b.coord.row) : a.coord.col.CompareTo(b.coord.col));
            var sizes = new JsonArray();
            using var payload = new MemoryStream();
            ulong hash = 0;
            for (int seat = 0; seat < context.Run.Players.Count; seat++)
            {
                var d = new Decision(DecisionKind.Map, null, seat, context: map) { Episode = context };
                foreach (var point in map.Travelable) d.Add(Verb.Travel, seat, GameRef.OfMapPoint(point));
                // At the end of an act there may be no outgoing edge. The value head still requires one action.
                if (d.Actions.Count == 0) d.Add(Verb.Proceed, seat);
                d.Seal(allowAbandon: false);
                byte[] frame = frames.Encode(d, 0, 0, 0);
                hash = unchecked(hash * 1099511628211UL + FrameSource.ContentHash(frame));
                sizes.Add(frame.Length);
                payload.Write(frame);
            }
            if (_lastOverview == hash && now < _nextRetry) return;
            _lastOverview = hash;
            _requestedStrength = _meanStrength;
            _requestedFloor = context.Run.TotalFloor;
            _nextRetry = now + 15000;
            // Once a fallback is shown, keep it until a usable overview actually arrives.
            if (_localBaseline == null) _expectTeam = true;
            _pending = ++serial;
            client.PostControl(new Request
            {
                Serial = _pending, Frame = payload.ToArray(),
                Header = new JsonObject { ["op"] = "team_win", ["id"] = _pending, ["sizes"] = sizes,
                    ["game_mode"] = context.Run.GameMode.ToString() },
            });
        }
        catch (Exception error)
        {
            if (_teamBaseline == null) _expectTeam = false;
            _nextCheck = now + 5000;
            Log.Warn($"party overview unavailable: {error.Message}");
        }
    }

    public bool HandleOverview(long serial, JsonObject reply)
    {
        if (_pending == 0 || serial != _pending)
        {
            return (string?)reply["op"] == "team_win";
        }
        _pending = 0;
        if (_context == null || _context.Run.TotalFloor != _requestedFloor)
        {
            _nextCheck = _nextRetry = 0;
            return true;
        }
        if (reply["ok"]?.GetValue<bool>() == true && reply["pwin"] is JsonValue result
            && result.TryGetValue(out double probability) && double.IsFinite(probability)
            && reply["covered"]?.GetValue<int>() is int covered && covered > 0)
        {
            _expectTeam = true;
            _teamBaseline = Logit(probability) - _requestedStrength;
            _covered = covered;
        }
        else
        {
            _expectTeam = false;
            _covered = 0;
            _teamBaseline = null;
            Log.Warn("party overview unavailable: " + ((string?)reply["error"] ?? "no compatible character models"));
        }
        Refresh(_context);
        return true;
    }

    public void RecordObservation()
    {
        if (_context is { } context)
        {
            _observedStrength = Strength(context.LocalPlayer);
        }
    }

    public void ApplyModelEstimate(double probability)
    {
        if (_context == null || !double.IsFinite(probability))
        {
            return;
        }
        _localBaseline = Logit(probability) - _observedStrength;
        Refresh(_context);
    }

    public void ClearEstimate()
    {
        ResetEstimate();
        Refresh(_context);
    }

    private void ResetEstimate()
    {
        _localBaseline = _teamBaseline = null;
        _covered = 0;
        _pending = 0;
        _expectTeam = false;
        _lastOverview = 0;
        _observedStrength = _nextCheck = _nextRetry = 0;
    }

    private static double Logit(double probability)
    {
        double p = Math.Clamp(probability, 0.000001, 0.999999);
        return Math.Log(p / (1 - p));
    }

    private double? Estimate(double strength) => (_expectTeam ? _teamBaseline : _localBaseline) is double baseline
        ? 1 / (1 + Math.Exp(-(baseline + strength)))
        : null;

    private static double Strength(Player player)
    {
        if (!player.Creature.IsAlive)
        {
            return -0.8;
        }
        double hp = Math.Clamp((double)player.Creature.CurrentHp / Math.Max(1, player.Creature.MaxHp), 0, 1);
        int potions = 0;
        foreach (var potion in player.PotionSlots)
        {
            if (potion != null && !potion.IsQueued && !potion.HasBeenRemovedFromState)
            {
                potions++;
            }
        }
        return 2 * hp + 0.15 * Math.Min(2, potions) + 0.25 * Math.Clamp(player.Gold / 150.0, 0, 1);
    }
}
