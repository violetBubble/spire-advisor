using System;
using System.Collections.Generic;
using MegaCrit.Sts2.Core.Entities.Players;
using SpireAdvisor.Decisions;
using SpireHost.Driver;

namespace SpireAdvisor.Advisor;

internal readonly record struct WinRateOption(string Caption, string Detail, double? Probability);

/// <summary>Estimates each seat against the same model baseline using publicly visible resources.</summary>
internal sealed class CoopWinRate
{
    private RunContext? _context;
    private double _observedStrength;
    private double? _baseline;

    public IReadOnlyList<WinRateOption>? Options { get; private set; }
    public int Selected { get; private set; }

    public void Select(int index)
    {
        if (Options != null && index >= 0 && index < Options.Count)
        {
            Selected = index;
        }
    }

    public void Refresh(RunContext? context)
    {
        if (context?.IsMultiplayer != true)
        {
            context = null;
        }
        if (!ReferenceEquals(context, _context))
        {
            _context = context;
            _baseline = null;
            _observedStrength = 0;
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
        double totalStrength = 0;
        for (int seat = 0; seat < players.Count; seat++)
        {
            Player player = players[seat];
            double strength = Strength(player);
            totalStrength += strength;
            bool own = seat == context.LocalSeat;
            string caption = zh
                ? (own ? "个人胜率" : $"{seat + 1}号位胜率")
                : (own ? "Your win" : $"Seat {seat + 1} win");
            string name = player.Creature.Name.Replace('\r', ' ').Replace('\n', ' ');
            string detail = zh
                ? $"{seat + 1}号位 · {name}{(own ? "（自己）" : "")}"
                : $"Seat {seat + 1} · {name}{(own ? " (you)" : "")}";
            options[seat + 1] = new WinRateOption(caption, detail, Estimate(strength));
        }

        // These estimates describe a shared outcome. Pool every member's log odds with equal weight.
        string team = zh ? "团队胜率" : "Team win";
        options[0] = new WinRateOption(team, team, Estimate(totalStrength / Math.Max(1, players.Count)));
        Options = options;
        if (Selected >= options.Length)
        {
            Selected = 0;
        }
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
        double p = Math.Clamp(probability, 0.000001, 0.999999);
        _baseline = Math.Log(p / (1 - p)) - _observedStrength;
        Refresh(_context);
    }

    public void ClearEstimate()
    {
        _baseline = null;
        Refresh(_context);
    }

    private double? Estimate(double strength) => _baseline is double baseline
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
