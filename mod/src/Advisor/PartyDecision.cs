using System;
using System.IO;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json.Nodes;
using MegaCrit.Sts2.Core.Entities.RestSite;
using SpireAdvisor.Decisions;
using SpireAdvisor.Net;
using SpireHost.Driver;

namespace SpireAdvisor.Advisor;

/// <summary>Build the same public, vote-free decision for each seat on either client.</summary>
internal static class PartyDecision
{
    public static MapContext Overview(RunContext run)
    {
        var map = new MapContext { Map = run.Run.Map, PartyOverview = true };
        map.Travelable.AddRange(MapRoute.NextPoints(run.Run));
        map.Travelable.Sort(static (a, b) => a.coord.row != b.coord.row
            ? a.coord.row.CompareTo(b.coord.row) : a.coord.col.CompareTo(b.coord.col));
        return map;
    }

    public static byte[] EncodeOverview(FrameSource frames, RunContext run, MapContext map, int seat)
    {
        var d = new Decision(DecisionKind.Map, null, seat, context: map) { Episode = run };
        foreach (var point in map.Travelable) d.Add(Verb.Travel, seat, GameRef.OfMapPoint(point));
        if (d.Actions.Count == 0) d.Add(Verb.Proceed, seat);
        d.Seal(allowAbandon: false);
        return frames.Encode(d, 0, 0, 0);
    }

    // Only successful actions are recorded here. Hovering, targeting, cancelling
    // or opening a Smith selection does not settle a player's choice.
    public static int RestReady(Decision d)
    {
        if (d.Kind != DecisionKind.Rest || d.Episode is not { IsMultiplayer: true } run
            || !d.Actions.Exists(a => a.Source.Object is MendRestSiteOption)) return 0;
        var entry = run.Run.CurrentMapPointHistoryEntry;
        int mask = 0;
        for (int i = 0; i < run.Run.Players.Count; i++)
            if (entry?.GetEntry(run.Run.Players[i].NetId).RestSiteChoices.Count > 0) mask |= 1 << i;
        return mask;
    }

    public static ulong StateHash(Decision d, byte[] frame, byte[]? hands = null) =>
        FrameSource.ContentHash(frame) ^ (hands == null ? 0UL : FrameSource.ContentHash(hands, observation: false))
        ^ unchecked((ulong)RestReady(d) * 0x9E3779B97F4A7C15UL);

    public static bool CanMend(Decision d, int row, JsonObject? reply)
    {
        var a = d.Actions[row];
        if (a.Source.Object is not MendRestSiteOption) return true;
        int ready = RestReady(d);
        return a.Aux >= 0 && a.Aux < d.Episode.Run.Players.Count && a.Aux != d.ActingSeat
            && (ready & (1 << a.Aux)) != 0 && ReferenceEquals(a.Payload, d.Episode.Run.Players[a.Aux])
            && reply?["party"] is JsonObject party && (string?)party["kind"] == "rest"
            && (int?)party["ready"] == ready && (int?)party["row"] == row
            && (int?)party["covered"] == d.Episode.Run.Players.Count && party["waiting"] == null
            && party["estimates"] is JsonArray scores && scores.Any(v => (int?)v?["row"] == row);
    }

    public static void Attach(Request request, FrameSource frames, Decision local)
    {
        if (local.Episode is not { IsMultiplayer: true } run || run.Run.Players.Count is < 2 or > 4)
            return;
        object context;
        if (local.Kind == DecisionKind.Rest)
        {
            if (!local.Actions.Exists(a => a.Source.Object is MendRestSiteOption)) return;
            var amounts = new JsonArray();
            foreach (var player in run.Run.Players)
                amounts.Add((int)MendRestSiteOption.GetHealAmount(player));
            request.Header["mend_heals"] = amounts;
            request.Header["rest_ready"] = RestReady(local);
            context = Overview(run);
        }
        else if (local.Context is MapContext map)
        {
            var shared = new MapContext { Map = map.Map, PartyOverview = true };
            shared.Travelable.AddRange(map.Travelable);
            context = shared;
        }
        else if (local.Context is TreasureContext chest && chest.Relics.Count >= run.Run.Players.Count)
        {
            context = new TreasureContext { Room = chest.Room, Relics = chest.Relics, PartyOverview = true };
        }
        else return;

        using var payload = new MemoryStream();
        var sizes = new JsonArray();
        payload.Write(request.Frame);
        for (int seat = 0; seat < run.Run.Players.Count; seat++)
        {
            byte[] frame;
            if (local.Kind == DecisionKind.Rest)
            {
                frame = EncodeOverview(frames, run, (MapContext)context, seat);
            }
            else
            {
                var d = new Decision(local.Kind, null, seat, subKind: local.SubKind, context: context) { Episode = run };
                foreach (var a in local.Actions)
                {
                    if (a.Verb == Verb.Travel || a.Source.Kind == RefKind.TreasureRelic)
                        d.Add(a.Verb, seat, a.Source);
                }
                if (d.Actions.Count == 0) return;
                d.Seal(allowAbandon: false);
                frame = frames.Encode(d, 0, 0, 0);
            }
            payload.Write(frame);
            sizes.Add(frame.Length);
        }
        request.Header["party_sizes"] = sizes;
        request.Header["local_size"] = request.Frame.Length;
        request.Frame = payload.ToArray();
    }

    public static int Row(JsonObject reply, int original)
    {
        if (reply["party"] is JsonObject party && (int?)party["original"] == original
            && (int?)party["row"] is int row && reply["actions"] is JsonArray actions
            && actions.Any(a => (int?)a?["row"] == row && (bool?)a?["banned"] == false))
            return row;
        return original;
    }

    public static string Detail(JsonObject party, IReadOnlyList<string> labels, bool zh, int localSeat)
    {
        string note = zh ? "首项为团队建议，列表百分比为本机模型偏好。" : "Team pick first. Percentages show local policy.";
        if (party["recipient_values"] is JsonArray values)
            return (zh ? "各席位假设接受疗愈后的团队估值，仅用于决定先后顺序。\n"
                       : "Estimated team value if each player received Mend, for turn order only.\n")
                + string.Join("  ", values.Select((p, i) => $"P{i + 1}  {(double)p!:P2}"));
        if (party["estimates"] is JsonArray estimates)
        {
            string title = zh ? "火堆结算后的团队通关估值" : "Team win estimates after camp";
            if ((int?)party["smith_variants"] > 0)
                title += zh ? $"（锻造取 {party["smith_variants"]} 种可推演升级中的最高均值）"
                            : $" (best mean of {party["smith_variants"]} projected upgrades)";
            return title + "\n" + string.Join("\n", estimates.Select(e =>
                (int?)e?["row"] is int i && i >= 0 && i < labels.Count
                    ? $"{labels[i]}  {(double)e!["value"]!:P2}" : ""));
        }
        if (party["assignments"] is JsonArray rows)
        {
            var lines = new List<string>();
            if (party["team_value"] is JsonValue v && party["preference_value"] is JsonValue original)
            {
                lines.Add(zh ? $"比较 {party["plans"]} 种分配 · 按偏好 {original.GetValue<double>():P2} → 按估值 {v.GetValue<double>():P2}"
                             : $"{party["plans"]} allocations · policy {original.GetValue<double>():P2} → value {v.GetValue<double>():P2}");
                lines.Add(zh ? "同层库存估值，未结算额外触发" : "Same-floor inventory estimate, excludes extra triggers");
            }
            else lines.Add(zh ? "无法完整估值，按全队偏好分配" : "Incomplete estimates · using policy preferences");
            var locked = party["locked"] as JsonArray;
            for (int i = 0; i < rows.Count; i++)
            {
                if ((int?)rows[i] is not int idx || idx < 0 || idx >= labels.Count) continue;
                string who = i == localSeat ? (zh ? "（你）" : " (you)") : "";
                string voted = locked != null && i < locked.Count && (bool?)locked[i] == true
                    ? (zh ? " · 已投票" : " · voted") : "";
                lines.Add($"P{i + 1}{who}  {labels[idx]}{voted}");
            }
            return string.Join("\n", lines);
        }
        if (party["support"] is JsonArray support)
            return note + "\n" + string.Join("  ", support.Select((p, i) => $"P{i + 1}  {(double)p!:P1}"));
        return note;
    }

    public static string Summary(JsonObject party, bool zh)
    {
        if ((int?)party["waiting"] is int target)
            return zh ? $"等待 P{target + 1} 完成火堆操作，再判断是否疗愈" : $"Waiting for P{target + 1} before reviewing Mend";
        if ((int?)party["first"] is int first)
            return zh ? $"火堆顺序 · P{first + 1} 先做个人操作" : $"Camp order · P{first + 1} acts first";
        if (party["estimates"] is JsonArray)
            return zh ? $"疗愈复核 · {party["covered"]} 席共同估值" : $"Mend review · {party["covered"]} seats";
        if (party["mean"] is JsonValue score)
            return zh ? $"团队路线 · {party["covered"]} 席平均偏好 {score.GetValue<double>():P1}"
                : $"Team route · {party["covered"]} seats · mean preference {score.GetValue<double>():P1}";
        if (party["team_value"] is JsonValue team)
            return zh ? $"分配后团队估值 {team.GetValue<double>():P2} · 列表为个人选择率"
                      : $"Team estimate {team.GetValue<double>():P2} · list shows personal picks";
        if (party["assignments"] is JsonArray)
            return zh ? "列表百分比为个人选择率 · 分配已考虑队友投票" : "Personal probabilities · Allocation respects votes";
        return "";
    }
}
