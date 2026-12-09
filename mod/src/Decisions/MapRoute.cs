using System;
using System.Collections.Generic;
using System.Linq;
using MegaCrit.Sts2.Core.Map;
using MegaCrit.Sts2.Core.Runs;

namespace SpireAdvisor.Decisions;

internal sealed class MapRoute
{
    private const double FloorDiscount = 0.72;

    private readonly RunState _run;
    private readonly PartyStatus _party;
    private readonly Dictionary<MapPoint, (double Score, MapPoint? Next)> _best = new();

    public MapRoute(RunState run, PartyStatus party)
    {
        _run = run;
        _party = party;
    }

    public readonly record struct PartyStatus(double RecoveryNeed, double PotionSupply, double ShopBudget)
    {
        public static PartyStatus Read(RunState run)
        {
            double lowestHealth = 1, totalHealth = 0, potions = 0, budgets = 0;
            foreach (var player in run.Players)
            {
                double health = Math.Clamp((double)player.Creature.CurrentHp / Math.Max(1, player.Creature.MaxHp), 0, 1);
                lowestHealth = Math.Min(lowestHealth, health);
                totalHealth += health;
                if (player.Creature.IsAlive)
                {
                    int availablePotions = player.PotionSlots.Count(p => p != null && !p.IsQueued && !p.HasBeenRemovedFromState);
                    potions += Math.Min(availablePotions, 2) / 2.0;
                    budgets += Math.Clamp((player.Gold - 50) / 100.0, 0, 1);
                }
            }
            int seats = Math.Max(1, run.Players.Count);
            // The lowest HP player carries the most risk, with the rest of the party still contributing.
            double recoveryNeed = 0.7 * (1 - lowestHealth) + 0.3 * (1 - totalHealth / seats);
            return new PartyStatus(recoveryNeed, potions / seats, budgets / seats);
        }
    }

    public static IEnumerable<MapPoint> NextPoints(RunState run)
    {
        ActMap map = run.Map;
        if (run.CurrentMapCoord is not { } current)
        {
            return new[] { map.StartingMapPoint };
        }
        if (map.SecondBossMapPoint is { } secondBoss && current == map.BossMapPoint.coord)
        {
            return new[] { secondBoss };
        }
        if (current.row == map.GetRowCount() - 1)
        {
            return new[] { map.BossMapPoint };
        }
        return map.GetPoint(current) is { } point
            ? MapTravel.GetTravelablePointsFrom(run, point)
            : new[] { map.StartingMapPoint };
    }

    public double Score(MapPoint point)
    {
        if (_best.TryGetValue(point, out var known))
        {
            return known.Score;
        }
        if (point == _run.Map.BossMapPoint || point == _run.Map.SecondBossMapPoint)
        {
            _best.Add(point, (0, null));
            return 0;
        }

        double continuation = double.NegativeInfinity;
        MapPoint? next = null;
        foreach (MapPoint child in point.Children)
        {
            if (child.coord.row <= point.coord.row)
            {
                continue;
            }
            double candidate = Score(child);
            if (double.IsFinite(candidate)
                && (next == null || candidate > continuation || (candidate == continuation && child.coord.col < next.coord.col)))
            {
                continuation = candidate;
                next = child;
            }
        }

        double risk = Math.Max(0, _party.RecoveryNeed - 0.14 * _party.PotionSupply);
        double room = point.PointType switch
        {
            MapPointType.RestSite => 0.5 + 3.0 * _party.RecoveryNeed,
            MapPointType.Elite => 1.4 - 5.0 * risk,
            MapPointType.Monster => 0.35 - 0.8 * risk,
            MapPointType.Shop => 1.65 * _party.ShopBudget,
            MapPointType.Treasure => 1.25,
            _ => 0,
        };
        double score = room + FloorDiscount * continuation;
        _best.Add(point, (score, next));
        return score;
    }

    /// <summary>Follow the recommendation through the visible map to the act boss.</summary>
    public IReadOnlyList<MapPoint> ToActBoss(MapPoint? first)
    {
        first ??= NextPoints(_run)
            .Where(point => double.IsFinite(Score(point)))
            .OrderByDescending(Score)
            .ThenBy(point => point.coord.col)
            .FirstOrDefault();
        if (first == null || !double.IsFinite(Score(first)))
        {
            return Array.Empty<MapPoint>();
        }
        var route = new List<MapPoint>();
        if (_run.CurrentMapCoord is { } current && current != first.coord && _run.Map.GetPoint(current) is { } currentPoint)
        {
            route.Add(currentPoint);
        }
        for (MapPoint? point = first; point != null; point = _best[point].Next)
        {
            route.Add(point);
        }
        if (route[^1] == _run.Map.BossMapPoint && _run.Map.SecondBossMapPoint is { } secondBoss)
        {
            route.Add(secondBoss);
        }
        return route;
    }
}
