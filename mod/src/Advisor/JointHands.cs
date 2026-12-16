using System;
using System.IO;
using MegaCrit.Sts2.Core.Entities.Cards;
using MegaCrit.Sts2.Core.Models;
using SpireHost.Driver;
using SpireHost.Obs.Schema;

namespace SpireHost.Obs.Encoding;

// A separate, mod-only snapshot. Never include these rows in EncodeDecision,
// the policy input, or the public inventory used for a room-clear estimate.
public sealed partial class ObsEncoder
{
    internal byte[] EncodeDealtHands(Decision decision)
    {
        Begin(decision.Episode, decision);
        bool targets = Options.TargetPreviews;
        try
        {
            if (!_inCombat || decision.Kind != DecisionKind.Combat || _nSeats is < 2 or > 4)
                throw new InvalidOperationException("no active multiplayer combat");
            // The legal targets on the local decision belong to the local player.
            // The projection builds the ally's own target rows from the board.
            Options.TargetPreviews = false;
            _handKnown = null;
            for (int seat = 0; seat < _nSeats; seat++)
            {
                if (seat == decision.ActingSeat) continue;
                var hand = _run.Players[seat].PlayerCombatState?.Hand.Cards
                    ?? throw new InvalidOperationException("missing teammate hand");
                for (int pos = 0; pos < hand.Count; pos++)
                    EncodeCardRow(hand[pos], Zone.Hand, seat, pos, 1, CardPreviewMode.Normal,
                        unpowered: false, linkRow: -1, aux: -1, selCount: 0);
            }
            if (_w.Overflowed) throw new InvalidDataException("hand snapshot overflow");
            using var stream = new MemoryStream();
            using var writer = new BinaryWriter(stream);
            writer.Write("HND1"u8);
            writer.Write(_w.Count(T.Cards));
            writer.Write(_w.PendingVarCount);
            for (int i = 0; i < _w.Count(T.Cards); i++)
                foreach (int value in _w.Row(T.Cards, i)) writer.Write(value);
            for (int i = 0; i < _w.PendingVarCount; i++)
                foreach (int value in _w.StagedVar(i)) writer.Write(value);
            return stream.ToArray();
        }
        finally
        {
            Options.TargetPreviews = targets;
            _hooks.End();
            _ctx = null!;
            _run = null!;
            _d = null;
            _cs = null;
        }
    }
}
