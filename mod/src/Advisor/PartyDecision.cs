using System;
using System.IO;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json.Nodes;
using SpireAdvisor.Net;
using SpireHost.Driver;

namespace SpireAdvisor.Advisor;

/// <summary>Build the same public, vote-free decision for each seat on either client.</summary>
internal static class PartyDecision
{
    public static void Attach(Request request, FrameSource frames, Decision local)
    {
        if (local.Episode is not { IsMultiplayer: true } run || run.Run.Players.Count is < 2 or > 4)
            return;
        object context;
        if (local.Context is MapContext map)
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
            var d = new Decision(local.Kind, null, seat, subKind: local.SubKind, context: context) { Episode = run };
            foreach (var a in local.Actions)
            {
                if (a.Verb == Verb.Travel || a.Source.Kind == RefKind.TreasureRelic)
                    d.Add(a.Verb, seat, a.Source);
            }
            if (d.Actions.Count == 0) return;
            d.Seal(allowAbandon: false);
            byte[] frame = frames.Encode(d, 0, 0, 0);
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

    public static string Detail(JsonObject party, IReadOnlyList<string> labels, bool zh)
    {
        string note = zh ? "首项为团队建议，列表百分比为本机模型偏好。" : "Team pick first. Percentages show local policy.";
        if (party["assignments"] is JsonArray rows)
            return (zh ? "列表和高亮为个人偏好。F10 自动分配如下。\n"
                       : "The list and highlights show your preferences. F10 allocation\n")
                + string.Join("\n", rows.Select((r, i) =>
                (int?)r is int idx && idx >= 0 && idx < labels.Count ? $"P{i + 1}  {labels[idx]}" : ""));
        if (party["support"] is JsonArray support)
            return note + "\n" + string.Join("  ", support.Select((p, i) => $"P{i + 1}  {(double)p!:P1}"));
        return note;
    }

    public static string Summary(JsonObject party, bool zh)
    {
        if (party["mean"] is JsonValue score)
            return zh ? $"团队路线 · {party["covered"]} 席平均偏好 {score.GetValue<double>():P1}"
                : $"Team route · {party["covered"]} seats · mean preference {score.GetValue<double>():P1}";
        if (party["slots"] is JsonArray slots)
            return (zh ? "F10 自动分配 · " : "F10 allocation · ") + string.Join("  ", slots.Select((s, i) => $"P{i + 1} → #{(int)s! + 1}"));
        return "";
    }
}
