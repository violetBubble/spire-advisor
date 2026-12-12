"""Optional co-op alternatives to passing or playing a plain block card.

Read only the acting seat's public previews. Keep the model order and probabilities
intact so the client can toggle the alternative on the same decision.
"""
from __future__ import annotations

from typing import Any

from . import schema as S
from .proto import Frame
from .vocab import Vocab


# Deliberately narrow. Attack type alone also includes HP payments, discard costs,
# exhausting the hand, random targets, and attacks that need a second decision.
_HITS = {
    "BASH", "BEAM_CELL", "BLIGHT_STRIKE", "BLUDGEON", "BOW_SMACK", "CLAW",
    "DASH", "FALLING_STAR", "GO_FOR_THE_EYES", "IRON_WAVE", "LEADING_STRIKE",
    "MAUL", "NEUTRALIZE", "POISONED_STAB", "PREDATOR", "RAMPAGE", "REAP",
    "SHIV", "SLICE", "SUCKER_PUNCH", "TWIN_STRIKE", "UPPERCUT",
}
_CHANNEL_HITS = {"BALL_LIGHTNING", "COLD_SNAP"}
_PLAYER_RISKS = {
    "BARRICADE_POWER", "BLUR_POWER", "JUGGERNAUT_POWER", "REFLECT_POWER",
    "RETAIN_HAND_POWER", "SLOW_POWER", "SURROUNDED_POWER", "TENDER_POWER",
    "THE_GAMBIT_POWER", "CHAINS_OF_BINDING_POWER", "CORRUPTION_POWER",
}
_ENEMY_RISKS = {
    "ASLEEP_POWER", "SLUMBER_POWER", "THORNS_POWER", "REFLECT_POWER", "FLAME_BARRIER_POWER",
    "EXPLOSIVE_POWER", "STEAM_ERUPTION_POWER", "REATTACH_POWER", "IMBALANCED_POWER",
    "PAPER_CUTS_POWER", "PAINFUL_STABS_POWER", "CRAB_RAGE_POWER",
}
_RELIC_RISKS = {
    "ICE_CREAM", "RUNIC_PYRAMID", "CLOAK_CLASP", "RIPPLE_BASIN", "PARRYING_SHIELD",
    "OBSIDIAN_VICE", "ORICHALCUM", "FAKE_ORICHALCUM",
}


def _unsafe_targets(frame: Frame) -> set[int]:
    """Ignore fragile forecasts, passive kills, phase changes and dangerous deaths."""
    unsafe = set()
    passive = frame.pub_foe_passive
    if passive is not None:
        for row in passive:
            if int(row[S.PubFoePassiveCol.FLAGS]) & S.PubFoePassiveFlag.DIES_BEFORE_ENEMY_ACTS_NOW:
                unsafe.add(int(row[S.PubFoePassiveCol.OWNER_ROW]))
    calc5 = frame.foe_calc5
    if calc5 is not None:
        for row in calc5:
            if int(row[S.FoeCalc5Col.FLAGS]) & (S.FoeCalc5Flag.DIRECT_KILL_DEALS_HP_LOSS
                                              | S.FoeCalc5Flag.HAS_SLIPPERY | S.FoeCalc5Flag.HAS_EXPLOSIVE):
                unsafe.add(int(row[S.FoeCalc5Col.OWNER_ROW]))
    calc6 = frame.foe_calc6
    if calc6 is not None:
        for row in calc6:
            if int(row[S.FoeCalc6Col.FLAGS]) & (S.FoeCalc6Flag.WOULD_REVIVE_OR_PHASE | S.FoeCalc6Flag.IS_INVULNERABLE
                                              | S.FoeCalc6Flag.HARDENED_SHELL_CAPPED | S.FoeCalc6Flag.PARTNER_DEATH_ENRAGES):
                unsafe.add(int(row[S.FoeCalc6Col.OWNER_ROW]))
    return unsafe


def _preview(frame: Frame, card_row: int, var_id: int, target: int = -1, default: int = 0) -> int:
    """Target overrides are sparse. An explicit zero supersedes the generic preview."""
    card = frame.table(S.Table.CARDS)[card_row]
    start, count = int(card[S.CardCol.VAR_OFF]), int(card[S.CardCol.VAR_CNT])
    if start < 0 or count <= 0:
        return default
    for var in frame.table(S.Table.VARS)[start:start + count]:
        if (var[S.VarCol.OWNER_TABLE] != S.Table.CARDS or var[S.VarCol.OWNER_ROW] != card_row
                or var[S.VarCol.VAR_ID] != var_id):
            continue
        if var[S.VarCol.TARGET_ROW] == target:
            return int(var[S.VarCol.SHOWN])
        if var[S.VarCol.TARGET_ROW] == -1:
            default = int(var[S.VarCol.SHOWN])
    return default


def suggest(frame: Frame, vocab: Vocab, ranked: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Offer at most one legal row. Never estimate a hit from whole-hand reachable damage."""
    g = frame.gvals
    seat = g[S.G.ACTING_SEAT]
    if (frame.kind != S.Kind.COMBAT or not g[S.G.IN_COMBAT] or not 2 <= frame.n_seats <= 4
            or g[S.G.VIEW_MODE] != 1 or seat != g[S.G.VIEW_SEAT] or not 0 <= seat < frame.n_seats
            or frame.flags & S.FrameFlag.OVERFLOW or len(ranked) < 2 or ranked[0]["banned"]):
        return None
    seats = frame.table(S.Table.SEATS)
    if len(seats) != frame.n_seats:
        return None
    me = seats[seat]
    owner = int(me[S.SeatCol.CREATURE_ROW])
    energy = int(me[S.SeatCol.ENERGY])
    creatures = frame.table(S.Table.CREATURES)
    if (me[S.SeatCol.SEAT] != seat or not me[S.SeatCol.ALIVE] or me[S.SeatCol.READY_TO_END_TURN]
            or not me[S.SeatCol.PRIVATE_VISIBLE] or energy < 0 or not 0 <= owner < len(creatures)
            or creatures[owner, S.CreatureCol.SEAT] != seat):
        return None
    turns, foes = frame.turn, frame.foe
    if turns is None or foes is None or not len(foes):
        return None
    turn = next((t for t in turns if t[S.TurnCol.OWNER_ROW] == owner), None)
    if turn is None or int(turn[S.TurnCol.FLAGS]) & (S.TurnFlag.UNKNOWN_INCOMING | S.TurnFlag.CAPPED
                                                     | S.TurnFlag.YAH_POWER_ARMED):
        return None
    loss = int(turn[S.TurnCol.HP_LOSS_NOW])
    hp = int(turn[S.TurnCol.HP])
    if loss < 0 or hp <= 0:
        return None

    def name(category: str, index: int) -> str:
        return vocab.name(category, index) if 1 < index < vocab.size(category) else ""

    actions = frame.table(S.Table.ACTIONS)
    cards = frame.table(S.Table.CARDS)
    first = actions[ranked[0]["row"]]
    passing = first[S.ActionCol.VERB] == S.Verb.END_TURN
    if first[S.ActionCol.SEAT] != seat or (not passing and first[S.ActionCol.VERB] != S.Verb.PLAY_CARD):
        return None

    def hand_card(action):
        row = int(action[S.ActionCol.SRC_ROW])
        if (action[S.ActionCol.SEAT] != seat or action[S.ActionCol.VERB] != S.Verb.PLAY_CARD
                or action[S.ActionCol.SRC_TABLE] != S.Table.CARDS or not 0 <= row < len(cards)):
            return None
        c = cards[row]
        cost = int(c[S.CardCol.ENERGY_COST])
        if (c[S.CardCol.ZONE] != S.Zone.HAND or c[S.CardCol.SEAT] != seat
                or not int(c[S.CardCol.HAND_FLAGS]) & S.HandFlag.CAN_PLAY or not 0 <= cost <= energy
                or c[S.CardCol.STAR_COST] > 0 or c[S.CardCol.AFFLICTION_ID] or c[S.CardCol.ENCHANT_ID]
                or int(c[S.CardCol.COST_FLAGS]) & (S.CostFlag.COSTS_X | S.CostFlag.STAR_X)
                or int(c[S.CardCol.KEYWORD_BITS]) & (1 << 4)):  # Retain
            return None
        return row, name("card", int(c[S.CardCol.CARD_ID])), cost

    def plain_block(card: str) -> bool:
        return card.startswith("DEFEND_") or card == "DEFLECT"

    top_card = hand_card(first)
    if not passing and (not top_card or not plain_block(top_card[1]) or first[S.ActionCol.TGT_ROW] != -1):
        return None
    targets = {int(f[S.FoeCol.OWNER_ROW]): f for f in foes}
    powers = {(int(p[S.PowerCol.OWNER_ROW]), name("power", int(p[S.PowerCol.POWER_ID])))
              for p in frame.table(S.Table.POWERS)}
    local = {power for who, power in powers if who == owner}
    enemy = {power for who, power in powers if who in targets}
    relics = {name("relic", int(r[S.RelicCol.RELIC_ID])) for r in frame.table(S.Table.RELICS)
              if r[S.RelicCol.SEAT] == seat and r[S.RelicCol.ZONE] == S.ItemZone.OWNED}
    if (local & _PLAYER_RISKS or enemy & _ENEMY_RISKS or relics & _RELIC_RISKS
            or "" in local | enemy | relics):
        return None

    def choice(row: int, reason: str) -> dict[str, Any]:
        return dict(row=row, reason=reason, model_row=ranked[0]["row"], energy=energy, hp_loss_now=loss)

    unsafe = _unsafe_targets(frame)
    block = attack = None
    block_cost = top_card[2] if top_card else None
    for item in ranked[1:]:
        if item["banned"]:
            continue
        row = item["row"]
        action = actions[row]
        card = hand_card(action)
        if not card:
            continue
        src, key, cost = card
        target = int(action[S.ActionCol.TGT_ROW])
        if plain_block(key) and target == -1:
            if (passing and loss > 0 and turn[S.TurnCol.HP_LOSS_MIN] < loss and "ENRAGE_POWER" not in enemy
                    and "NO_BLOCK_POWER" not in local
                    and _preview(frame, src, vocab.id("var_name", "Block")) > 0 and block is None):
                block = choice(row, "prevent_loss")
                block_cost = cost
            continue
        if target not in targets or target in unsafe or not 0 <= target < len(creatures):
            continue
        if key in _CHANNEL_HITS:
            # Do not evict a charged orb to force a hit.
            if sum(o[S.OrbCol.SEAT] == seat for o in frame.table(S.Table.ORBS)) >= me[S.SeatCol.ORB_CAPACITY]:
                continue
        elif not (key.startswith("STRIKE_") or key in _HITS):
            continue
        foe, creature = targets[target], creatures[target]
        if (creature[S.CreatureCol.KIND] != S.CreatureKind.ENEMY or not creature[S.CreatureCol.ALIVE]
                or not creature[S.CreatureCol.HITTABLE] or creature[S.CreatureCol.HP] <= creature[S.CreatureCol.POISON_NEXT_TURN]
                or foe[S.FoeCol.TO_KILL] <= 0 or int(foe[S.FoeCol.FLAGS]) & ~int(S.FoeFlag.KILL)):
            continue
        damage = _preview(frame, src, vocab.id("var_name", "Damage"), target)
        hits = _preview(frame, src, vocab.id("var_name", "HitCount"), target, default=1)
        if damage <= 0 or hits <= 0:
            continue
        damage *= hits
        if len(targets) == 1 and damage >= foe[S.FoeCol.TO_KILL] and int(foe[S.FoeCol.FLAGS]) & S.FoeFlag.KILL:
            return choice(row, "finish")
        if attack is None and damage > creature[S.CreatureCol.BLOCK]:
            attack = (row, cost, damage - int(creature[S.CreatureCol.BLOCK]))

    if attack is None or loss >= hp:
        return block
    row, cost, net = attack
    # A healthy player may trade at most two projected HP to keep a damaging
    # play against a growing foe, only if blocking would price that play out.
    scaling = g[S.G.ROOM_TYPE] == vocab.id("enum:RoomType", "Boss") or enemy & {"RITUAL_POWER", "TERRITORIAL_POWER"}
    if (scaling and 0 < loss <= 2 and hp >= 20 and hp * 2 >= me[S.SeatCol.MAX_HP]
            and not me[S.SeatCol.ATTACKS_PLAYED_TURN] and net >= 6 and block_cost is not None and cost + block_cost > energy):
        return choice(row, "pressure")
    if passing:
        return block or choice(row, "use_attack")
    if loss == 0 and not (turn[S.TurnCol.INCOMING] > 0 and int(turn[S.TurnCol.FLAGS]) & S.TurnFlag.REDUCED):
        return choice(row, "covered")
    return None
