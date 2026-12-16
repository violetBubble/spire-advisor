using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json.Nodes;
using MegaCrit.Sts2.Core.Models;
using SpireAdvisor.Decisions;

namespace SpireAdvisor.Advisor;

/// <summary>Show the independent projection and any candidate for autoplay.</summary>
internal static class LookaheadText
{
    private static string Effect(string key, bool zh) => !zh ? key : key switch
    {
        "Buff" => "强化", "Defend" => "格挡", "Debuff" or "DebuffStrong" => "减益",
        "Heal" => "治疗", "Stun" => "眩晕", "Sleep" => "睡眠", "Summon" => "召唤",
        "Escape" => "逃跑", "DeathBlow" => "致命", "StatusCard" or "CardDebuff" => "塞牌",
        _ => key,
    };

    private static string Hazard(string key, bool zh) => key switch
    {
        "phase" => zh ? "复活或阶段转换" : "Revival or phase change",
        "stun" => zh ? "眩晕阈值" : "Stun threshold",
        "immune" => zh ? "无敌" : "Invulnerable",
        "enrage" => zh ? "同伴死亡激怒" : "Partner enrage",
        "intangible" => zh ? "下回合无实体" : "Intangible next turn",
        "explosive" => zh ? "爆炸或蒸汽喷发" : "Explosion or steam eruption",
        "sandpit" => zh ? "流沙即将致命" : "Lethal sandpit",
        "deathblow" => zh ? "致命意图" : "Death blow",
        _ => key,
    };

    private static string Intent(JsonNode? item, bool zh)
    {
        if (item is not JsonObject obj) return "?";
        int low = (int)obj["low"]!, high = (int)obj["high"]!;
        var parts = new List<string>();
        if (high > 0) parts.Add(low == high ? high.ToString() : $"{low}–{high}");
        if (obj["effects"] is JsonArray effects)
            foreach (var effect in effects) parts.Add(Effect((string)effect!, zh));
        return (obj["conditional"]?.GetValue<bool>() == true ? "~" : "")
            + (parts.Count == 0 ? "0" : string.Join("+", parts.Distinct()));
    }

    private static string SearchReason(string? reason, bool zh) => reason switch
    {
        "budget" => zh ? "已到时间上限 · 保留原推荐" : "Time limit · Keep policy",
        "terminal" => zh ? "分支提前结束 · 保留原推荐" : "Early outcome · Keep policy",
        "incomplete" => zh ? "分支未能全部推到下回合" : "Incomplete projections",
        "insufficient" => zh ? "完整比较不足两组" : "Fewer than two comparisons",
        "identical" => zh ? "各组估值重复" : "Identical comparisons",
        "mixed" => zh ? "各组结论不一致" : "Mixed outcomes",
        "policy" => zh ? "原推荐均值最高" : "Policy leads on average",
        _ => zh ? "保留原推荐" : "Keep policy",
    };

    private static string Percent(JsonNode value) => ((double)value * 100).ToString("0.0") + "%";

    private static string JointStep(JsonObject step, IReadOnlyList<string> cards, bool zh)
    {
        string actor = $"P{(int)step["seat"]! + 1} ";
        if ((int?)step["card"] is int id && id >= 2 && id < cards.Count)
        {
            string entry = cards[id];
            var card = ModelDb.GetByIdOrNull<CardModel>(new ModelId("CARD", entry));
            return actor + (card == null ? entry : Labels.Card(card));
        }
        return actor + ((string?)step["verb"] switch
        {
            "END_TURN" => zh ? "结束" : "pass",
            "SELECT_CARD" => zh ? "选牌" : "select",
            "DISCARD_POTION" => zh ? "弃药" : "discard potion",
            _ => zh ? "药水" : "potion",
        });
    }

    public static (string, string) Format(JsonObject report, IReadOnlyList<string> labels, bool zh,
                                          IReadOnlyList<string> cards)
    {
        var rows = (JsonArray)report["rows"]!;
        int legal = (int)report["legal"]!;
        bool combat = (string?)report["kind"] == "combat";
        bool route = (string?)report["kind"] == "route";
        string summary = zh ? $"推演 {rows.Count}/{legal}" : $"Projected {rows.Count}/{legal}";
        var joint = report["joint"] as JsonObject;
        if (joint != null)
            summary = zh ? $"联合推演 {rows.Count}/{legal} · {report["scenarios"]}/{joint["samples"]} 组"
                         : $"Co-op {rows.Count}/{legal} · {report["scenarios"]}/{joint["samples"]} samples";
        if (combat && report["intents"] is JsonArray intents)
        {
            string next = string.Join(" → ", intents.Select(item => Intent(item, zh)));
            summary += (zh ? " · 敌方 " : " · Enemy ") + next;
            if (report["sandpit"] is JsonValue timer)
                summary += zh ? $" · 本人流沙剩余 {timer} 回合" : $" · Your sandpit timer {timer}";
            if (report["pass_loss"] is JsonValue loss &&
                (report["hazards"] as JsonArray)?.Any(w => (string?)w == "sandpit") != true)
                summary += zh ? $" · 结束掉血 {loss}" : $" · Pass −{loss} HP";
        }
        else if (rows.Count > 0)
        {
            summary += zh ? (route ? " · 仅比较路径" : " · 同层库存估值") :
                (route ? " · Route only" : " · Inventory only");
        }
        if (report["hazards"] is JsonArray { Count: > 0 } warnings)
            summary += " · " + string.Join(" / ", warnings.Select(w => Hazard((string)w!, zh)));
        if (rows.Count == 0 && !combat) return ("", "");
        if (report["more"]?.GetValue<bool>() == true) summary += " …";
        var lines = new List<string>();
        string basis = zh ? "仅供参考" : "Display only";
        if (report["search"] is JsonObject search)
        {
            basis = zh ? $"树搜索 · {search["sweeps"]} 组" : $"MCTS · {search["sweeps"]} sweeps";
            if (search["choice"] is JsonValue choice && choice.TryGetValue(out int row) && row >= 0 && row < labels.Count)
                basis += (zh ? " · 搜索候选 → " : " · Search candidate → ") + labels[row];
            else if (report["more"]?.GetValue<bool>() == false)
                basis += " · " + SearchReason((string?)search["reason"], zh);
        }
        if (joint != null)
        {
            basis = basis.Replace(zh ? "树搜索" : "MCTS", zh ? "联合搜索" : "Co-op search");
            basis += zh ? " · 队友公开牌组抽样" : " · Sampled public decks";
        }
        else if (combat && (bool)report["coop"]!) basis += zh ? " · 假设队友不再行动" : " · Allies hold";
        lines.Add($"{basis} · {report["elapsed_ms"]} ms");
        if (joint?["example"] is JsonArray { Count: > 0 } example)
        {
            var steps = example.OfType<JsonObject>().Take(5).Select(s => JointStep(s, cards, zh));
            lines.Add((zh ? "假设顺序 " : "Example ") + string.Join(" → ", steps) + (example.Count > 5 ? " …" : ""));
        }
        if (joint?["responses"] is JsonArray replies && rows.Count < legal)
        {
            foreach (var reply in replies.OfType<JsonObject>().Take(3))
            {
                if ((int?)reply["row"] is not int idx || idx < 0 || idx >= labels.Count
                    || reply["steps"] is not JsonArray steps) continue;
                var predicted = steps.OfType<JsonObject>().Select(step => JointStep(step, cards, zh));
                lines.Add((zh ? "假设 " : "If ") + labels[idx] + " → " + string.Join(" → ", predicted));
            }
        }
        if (report["compared"] is JsonValue compared)
            lines.Add(zh ? $"相同假设下比较 {compared} 项，平局不计领先" : $"Comparing {compared} options, ties excluded");
        var seen = new HashSet<string>();
        var endings = report["search"]?["endings"] as JsonArray;
        foreach (JsonObject item in rows.OfType<JsonObject>())
        {
            int idx = (int)item["row"]!;
            if (idx < 0 || idx >= labels.Count) continue;
            string value;
            if (item["outcome"] is JsonValue outcome)
                value = outcome.GetValue<string>() == "clear" ? (zh ? "清场" : "Clear") : (zh ? "倒下风险" : "Down risk");
            else if (item["minimum"] is JsonValue low && item["maximum"] is JsonValue high)
                value = Percent(low) + "–" + Percent(high) + (zh ? $"（{item["count"]} 种）" : $" ({item["count"]} options)");
            else if (item["value"] is JsonValue estimate)
            {
                value = combat ? ((bool)item["next_turn"]! ? (zh ? "下回合 " : "Next ") : (zh ? "一步 " : "One step ")) : "";
                if (joint != null)
                    value = zh ? $"团队（{item["samples"]} 组）" : $"Team ({item["samples"]} samples) ";
                value += Percent(estimate);
                if (joint != null && (int?)item["clears"] > 0)
                    value += zh ? $" · 清场 {item["clears"]}/{item["samples"]}" : $" · Clear {item["clears"]}/{item["samples"]}";
                if (item["next_mean"] is JsonValue mean && (!(bool)item["next_turn"]! || (int)report["scenarios"]! > 1))
                    value += (zh ? " · 下回合均值 " : " · Next avg ") + Percent(mean);
                if (item["first"] is JsonValue first)
                    value += zh ? $" · 领先 {first}/{report["scenarios"]}" : $" · First {first}/{report["scenarios"]}";
            }
            else continue;
            if (endings?.FirstOrDefault(e => (int?)e?["row"] == idx) is JsonObject end
                && end["path"] is JsonArray { Count: > 1 } path)
            {
                bool clear = (string?)end["outcome"] == "clear";
                value += zh ? $" · 推演第{path.Count}步{(clear ? "清场" : "倒下")}"
                    : $" · Step {path.Count} {(clear ? "clear" : "down")}";
            }
            string line = labels[idx] + "  " + value;
            if (seen.Add(line)) lines.Add(line);
        }
        if (lines.Count > 7)
        {
            int more = lines.Count - 7;
            lines.RemoveRange(7, more);
            lines.Add(zh ? $"另有 {more} 项" : $"{more} more");
        }
        if (rows.Count < legal) lines.Add(zh ? "部分分支缺少可靠预览或超出预算" : "Some paths unavailable or over budget");
        return (summary, string.Join("\n", lines));
    }
}
