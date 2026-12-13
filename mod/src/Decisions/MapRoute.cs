using System.Collections.Generic;
using System.Linq;
using MegaCrit.Sts2.Core.Map;
using MegaCrit.Sts2.Core.Runs;

namespace SpireAdvisor.Decisions;

internal static class MapRoute
{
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

    // Draw only the actual recommendation, then contiguous edges proposed
    // by the same model on public map projections. Never break a fork locally.
    public static IReadOnlyList<MapPoint> Preview(RunState run, MapPoint? first, System.Text.Json.Nodes.JsonArray? path)
    {
        var result = new List<MapPoint>();
        if (first == null || !NextPoints(run).Contains(first)) return result;
        if (run.CurrentMapCoord is { } current && current != first.coord && run.Map.GetPoint(current) is { } origin)
            result.Add(origin);
        result.Add(first);
        if (path == null) return result;
        foreach (var item in path)
        {
            if (item is not System.Text.Json.Nodes.JsonArray { Count: 2 } pos) break;
            int row = (int)pos[0]!, col = (int)pos[1]!;
            var point = result[^1].Children.FirstOrDefault(x => x.coord.row == row && x.coord.col == col);
            if (point == null || result.Contains(point)) break;
            result.Add(point);
        }
        return result;
    }
}
