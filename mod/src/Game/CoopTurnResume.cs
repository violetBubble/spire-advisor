using System.Collections.Generic;
using Godot;
using MegaCrit.Sts2.Core.Combat;
using MegaCrit.Sts2.Core.Entities.Players;
using MegaCrit.Sts2.Core.Entities.Potions;
using MegaCrit.Sts2.Core.Entities.Powers;
using MegaCrit.Sts2.Core.Models;
using MegaCrit.Sts2.Core.Nodes.Rooms;
using SpireHost.Driver;
using SpireHost.Driver.Combat;

namespace SpireAdvisor.Game;

/// <summary>One snapshot per F10 End Turn. Only new opportunities for that same player turn can reopen it.</summary>
internal sealed class CoopTurnResume
{
    private readonly RunContext _context;
    private readonly PlayerCombatState _state;
    private readonly int _turn, _energy, _stars, _block, _hp;
    private readonly HashSet<CardModel> _playable = new(ReferenceEqualityComparer.Instance);
    private readonly HashSet<PotionModel> _potions = new(ReferenceEqualityComparer.Instance);
    private readonly Dictionary<PowerModel, int> _powers = new(ReferenceEqualityComparer.Instance);

    public CoopTurnResume(RunContext context)
    {
        _context = context;
        Player player = context.LocalPlayer;
        _state = player.PlayerCombatState!;
        _turn = _state.TurnNumber;
        _energy = _state.Energy;
        _stars = _state.Stars;
        _block = player.Creature.Block;
        _hp = player.Creature.CurrentHp;
        foreach (CardModel card in _state.Hand.Cards)
        {
            if (card.CanPlay()) _playable.Add(card);
        }
        foreach (var potion in player.PotionSlots)
        {
            if (potion != null) _potions.Add(potion);
        }
        foreach (var power in player.Creature.Powers)
        {
            if (power.IsVisible) _powers[power] = power.Amount;
        }
    }

    private string? NewOpportunity(Player player)
    {
        foreach (var potion in player.PotionSlots)
        {
            if (potion != null && !_potions.Contains(potion) && !potion.IsQueued && !potion.HasBeenRemovedFromState
                && potion.Usage is (PotionUsage.CombatOnly or PotionUsage.AnyTime) && potion.PassesCustomUsabilityCheck)
            {
                return "new potion";
            }
        }
        bool playable = false;
        foreach (CardModel card in _state.Hand.Cards)
        {
            if (!card.CanPlay()) continue;
            if (_state.Energy > _energy || _state.Stars > _stars) return "resources gained";
            if (!_playable.Contains(card)) return "new playable card";
            playable = true;
        }
        if (!playable) return null;
        if (player.Creature.Block > _block || player.Creature.CurrentHp > _hp) return "block or healing gained";
        foreach (var power in player.Creature.Powers)
        {
            if (power.IsVisible && power.TypeForCurrentAmount == PowerType.Buff
                && (!_powers.TryGetValue(power, out int prior) || power.Amount > prior)) return "buff gained";
        }
        return null;
    }

    public bool TryResume()
    {
        Player player = _context.LocalPlayer;
        var manager = _context.RunManager;
        CombatManager cm = CombatManager.Instance;
        if (!ReferenceEquals(manager.DebugOnlyGetState(), _context.Run) || manager.IsPaused || manager.IsChangingRooms
            || RunContext.FindLocalSeat(_context.Run, isMultiplayer: true) != _context.LocalSeat
            || !ReferenceEquals(player.PlayerCombatState, _state) || _state.TurnNumber != _turn
            || CombatReadiness.Engine(cm, manager, out _) != NotReady.Ready
            || !CombatReadiness.CanUndoEndTurn(cm, player, _context.Run.Players.Count)
            || cm.AllPlayersReadyToEndTurn())
        {
            return false;
        }
        var button = NCombatRoom.Instance?.Ui?.EndTurnButton;
        if (button == null || !GodotObject.IsInstanceValid(button) || !button.IsEnabled || !button.CanTurnBeEnded
            || NewOpportunity(player) is not string reason)
        {
            return false;
        }
        // The game's button enqueues UndoEndPlayerTurnAction. Wait for the normal scanner
        // to see a playable turn again, even if the server takes several frames to acknowledge.
        button.CallReleaseLogic();
        Log.Info($"autoplay: undo co-op end turn ({reason}, energy {_energy} -> {_state.Energy})");
        return true;
    }
}
