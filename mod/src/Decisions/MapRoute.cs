using System;
using System.Collections.Generic;
using System.Linq;
using MegaCrit.Sts2.Core.Map;
using MegaCrit.Sts2.Core.Runs;

namespace SpireAdvisor.Decisions;

internal static class MapRoute
{
    /// <summary>Continue the model's chosen next room through the visible map to the end of the act.</summary>
    public static IReadOnlyList<MapPoint> ToActBoss(RunState run, MapPoint first)
    {
        ActMap map = run.Map;
        MapPoint boss = map.BossMapPoint;
        MapPoint? secondBoss = map.SecondBossMapPoint;
        double health = run.Players.Min(player =>
            Math.Clamp((double)player.Creature.CurrentHp / Math.Max(1, player.Creature.MaxHp), 0, 1));
        bool affordableShop = run.Players.Any(player => player.Gold >= 75);
        var best = new Dictionary<MapPoint, (double Score, MapPoint? Next)>();

        double Score(MapPoint point)
        {
            if (best.TryGetValue(point, out var known))
            {
                return known.Score;
            }
            if (point == boss || point == secondBoss)
            {
                best.Add(point, (0, null));
                return 0;
            }

            double score = double.NegativeInfinity;
            MapPoint? next = null;
            foreach (MapPoint child in point.Children)
            {
                if (child.coord.row <= point.coord.row)
                {
                    continue;
                }
                double candidate = Score(child);
                if (double.IsFinite(candidate)
                    && (next == null || candidate > score || (candidate == score && child.coord.col < next.coord.col)))
                {
                    score = candidate;
                    next = child;
                }
            }
            score += point.PointType switch
            {
                MapPointType.RestSite => 0.6 + 2 * (1 - health),
                MapPointType.Elite => health >= 0.8 ? 1.3 : -2.0,
                MapPointType.Monster => health >= 0.6 ? 0.35 : -0.5,
                MapPointType.Shop => affordableShop ? 1.2 : 0,
                MapPointType.Treasure => 1.5,
                _ => 0,
            };
            best.Add(point, (score, next));
            return score;
        }

        if (!double.IsFinite(Score(first)))
        {
            return Array.Empty<MapPoint>();
        }
        var route = new List<MapPoint>();
        if (run.CurrentMapCoord is { } current && current != first.coord && map.GetPoint(current) is { } currentPoint)
        {
            route.Add(currentPoint);
        }
        for (MapPoint? point = first; point != null; point = best[point].Next)
        {
            route.Add(point);
        }
        if (route[^1] == boss && secondBoss != null)
        {
            route.Add(secondBoss);
        }
        return route;
    }
}
