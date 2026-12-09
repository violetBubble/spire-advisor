using MegaCrit.Sts2.Core.Combat;
using MegaCrit.Sts2.Core.Context;
using MegaCrit.Sts2.Core.Entities.Actions;
using MegaCrit.Sts2.Core.Entities.Creatures;
using MegaCrit.Sts2.Core.Entities.Multiplayer;
using MegaCrit.Sts2.Core.Entities.Players;
using MegaCrit.Sts2.Core.GameActions;
using MegaCrit.Sts2.Core.Models;
using MegaCrit.Sts2.Core.Multiplayer.Game;
using MegaCrit.Sts2.Core.Rooms;
using MegaCrit.Sts2.Core.Runs;

namespace SpireHost.Driver;

// The members of the host's RunContext / EpisodeCounters that the encoder (HostSrc, unmodified) reads, implemented for
// the real client. Multiplayer status comes from the same synchronized state the game displays.

/// <summary>Public win history (obs O3, GLOBAL 44-48): the host counts CombatManager.CombatWon; see SpireAdvisor.Game.WinHistory.</summary>
public sealed class EpisodeCounters
{
    public long CombatsWon;
    public int ElitesWon;
    public int BossesWon;
    public int LastWonRoomType = -1;
    public int LastWonTotalFloor = -1;
}

public sealed class RunContext
{
    public RunContext(RunState run, EpisodeCounters counters, int localSeat, bool isMultiplayer)
    {
        Run = run;
        Counters = counters;
        LocalSeat = localSeat;
        LocalPlayer = run.Players[localSeat];
        IsMultiplayer = isMultiplayer;
    }

    public RunState Run { get; }

    public RunManager RunManager => RunManager.Instance;

    public EpisodeCounters Counters { get; }

    public int LocalSeat { get; }
    public Player LocalPlayer { get; }
    public bool IsMultiplayer { get; }

    public static bool IsMultiplayerSession => RunManager.Instance is { } manager &&
        (manager.NetService?.Type.IsMultiplayer() == true || manager.DebugOnlyGetState()?.Players.Count > 1);

    public static int FindLocalSeat(RunState run, bool isMultiplayer)
    {
        if (!isMultiplayer && run.Players.Count == 1)
        {
            return 0;
        }
        for (int seat = 0; seat < run.Players.Count; seat++)
        {
            if (LocalContext.IsMe(run.Players[seat]))
            {
                return seat;
            }
        }
        return -1;
    }

    /// <summary>Whether only teammates have work in the action executor and queues.</summary>
    public bool HasTeammateActionsOnly(bool choicesOnly = false)
    {
        ActionExecutor executor = RunManager.ActionExecutor;
        if (!IsMultiplayer || executor.IsPaused)
        {
            return false;
        }
        GameAction? running = executor.CurrentlyRunningAction;
        if (running != null && !IsTeammateAction(running, choicesOnly))
        {
            return false;
        }
        bool hasActions = running != null;
        foreach (var queue in RunManager.ActionQueueSet._actionQueues)
        {
            if (queue.actions.Count == 0)
            {
                continue;
            }
            if (queue.ownerId == LocalPlayer.NetId || !IsTeammateAction(queue.actions[0], choicesOnly))
            {
                return false;
            }
            hasActions = true;
        }
        return hasActions;
    }

    private bool IsTeammateAction(GameAction action, bool choicesOnly)
    {
        if (action.OwnerId == LocalPlayer.NetId || (choicesOnly && action.State != GameActionState.GatheringPlayerChoice))
        {
            return false;
        }
        foreach (Player player in Run.Players)
        {
            if (player.NetId == action.OwnerId)
            {
                return true;
            }
        }
        return false;
    }

    public bool HasCurrentMapVote()
    {
        MapSelectionSynchronizer map = RunManager.MapSelectionSynchronizer;
        return map.GetVote(LocalPlayer)?.mapGenerationCount == map.MapGenerationCount;
    }

    /// <summary>Public draw-pile position knowledge maintained by read-only Harmony hooks (DrawKnowledgeTracker).</summary>
    public DrawPileKnowledge DrawKnowledge { get; } = new DrawPileKnowledge();

    public bool IntentPerformed(Creature enemy) => SpireAdvisor.Game.IntentTracker.IntentPerformed(enemy);

    public bool IsPotionQueued(PotionModel potion) => potion.IsQueued;

    public DecisionKind SeatScreen(int seat)
    {
        return RunManager.InputSynchronizer.GetScreenType(Run.Players[seat].NetId) switch
        {
            NetScreenType.Map => DecisionKind.Map,
            NetScreenType.CardSelection => DecisionKind.CardSelect,
            NetScreenType.Rewards => DecisionKind.Reward,
            NetScreenType.SharedRelicPicking => DecisionKind.Treasure,
            NetScreenType.Room when CombatManager.Instance.IsInProgress => DecisionKind.Combat,
            NetScreenType.Room => Run.CurrentRoom switch
            {
                MerchantRoom => DecisionKind.Shop,
                EventRoom => DecisionKind.Event,
                RestSiteRoom => DecisionKind.Rest,
                TreasureRoom => DecisionKind.Treasure,
                _ => DecisionKind.None,
            },
            _ => DecisionKind.None,
        };
    }

    public int SeatStatusBits(int seat)
    {
        Player player = Run.Players[seat];
        SeatStatus status = SeatStatus.None;
        MapSelectionSynchronizer map = RunManager.MapSelectionSynchronizer;
        if (map.GetVote(player)?.mapGenerationCount == map.MapGenerationCount)
        {
            status |= SeatStatus.Proceeded | SeatStatus.VotedMap;
        }
        if (Run.CurrentRoom is EventRoom && RunManager.EventSynchronizer.IsShared && RunManager.EventSynchronizer.GetPlayerVote(player).HasValue)
        {
            status |= SeatStatus.VotedSharedPage;
        }
        var ready = RunManager.ActChangeSynchronizer._readyPlayers;
        if (seat < ready.Count && ready[seat])
        {
            status |= SeatStatus.ActReady;
        }
        return (int)status;
    }
}
