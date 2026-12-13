"""Small bounded combat transitions on *copies* of the public model input.

These are conditional estimates, not an engine clone. Unsupported effects stop
a path. Multi-seat paths condition on no further help from other seats.
"""
from __future__ import annotations

import random
from collections import defaultdict

import numpy as np

from . import schema as S
from .projection import Board, Unsupported, action, at, name, require
from .schema import (ActionCol as A, CardCol as C, CreatureCol as R, ForecastCol as F,
                     G, IntentCol as I, PowerCol as W, SeatCol as P, Table as T,
                     TurnCol as U, VarCol as V, Verb, Zone)


def forecast(frame, vocab, ahead):
    """Group by monster and candidate. Multi-intent moves have ONE probability."""
    groups = defaultdict(lambda: defaultdict(list))
    if frame.forecast is not None:
        for r in frame.forecast:
            if r[F.AHEAD] == ahead:
                groups[int(r[F.OWNER_ROW])][int(r[F.CAND])].append(r)
    result = {}
    for owner, candidates in groups.items():
        moves = list(candidates.values())
        if any(r[F.CLASS] == S.ForecastClass.UNKNOWN or r[F.N_CAND] != len(moves)
               or r[F.FLAGS] & S.ForecastFlag.NO_INTENTS or r[F.PROB] < 0
               or r[F.INTENT_TYPE] in (0, 1, vocab.id("enum:IntentType", "Hidden"),
                                       vocab.id("enum:IntentType", "Unknown"))
               for move in moves for r in move):
            continue
        if abs(sum(int(move[0][F.PROB]) for move in moves) - S.FORECAST_PROB_ONE) <= len(moves):
            result[owner] = moves
    return result


def public_hazards(frame):
    """Expose upstream phase warnings, without a score or a new policy mask."""
    alerts = set()
    for row in (() if frame.foe_calc6 is None else frame.foe_calc6):
        flags = int(row[S.FoeCalc6Col.FLAGS])
        for bit, tag in ((S.FoeCalc6Flag.WOULD_REVIVE_OR_PHASE, "phase"),
                         (S.FoeCalc6Flag.HAS_STUN_THRESHOLD, "stun"),
                         (S.FoeCalc6Flag.IS_INVULNERABLE, "immune"),
                         (S.FoeCalc6Flag.PARTNER_DEATH_ENRAGES, "enrage"),
                         (S.FoeCalc6Flag.NEMESIS_NEXT_TURN_INTANGIBLE, "intangible")):
            if flags & bit:
                alerts.add(tag)
    for row in (() if frame.foe_calc5 is None else frame.foe_calc5):
        flags = int(row[S.FoeCalc5Col.FLAGS])
        if flags & (S.FoeCalc5Flag.HAS_EXPLOSIVE | S.FoeCalc5Flag.HAS_STEAM_ERUPTION):
            alerts.add("explosive")
        if flags & S.FoeCalc5Flag.IS_DEATH_BLOW_INTENT:
            alerts.add("deathblow")
    return sorted(alerts)


def outlook(frame, vocab):
    """Ranges are for the local seat before block, evaluated with current modifiers."""
    seat = frame.gvals[G.ACTING_SEAT]
    foes = [i for i, c in enumerate(frame.table(T.CREATURES))
            if c[R.KIND] == S.CreatureKind.ENEMY and c[R.ALIVE]]
    out = []
    for ahead in (0, 1, 2):
        groups = forecast(frame, vocab, ahead) if ahead else {}
        low = high = 0
        effects = set()
        conditional = False
        known = bool(foes)
        for owner in foes:
            moves = groups.get(owner, []) if ahead else [
                [r for r in frame.table(T.INTENTS) if r[I.OWNER_ROW] == owner]]
            if not moves or not all(moves):
                known = False
                break
            totals = []
            for move in moves:
                total = 0
                for r in move:
                    intent = vocab.name("enum:IntentType", int(r[I.INTENT_TYPE]))
                    if intent in ("Hidden", "Unknown", "<UNK>", "<PAD>"):
                        known = False
                    if r[I.HITS] > 0:
                        damage = int(r[I.DMG_SEAT0 + seat])
                        if damage < 0:
                            known = False
                        total += damage * int(r[I.HITS])
                    if intent != "Attack":
                        effects.add(intent)
                    if ahead and r[F.CLASS] != S.ForecastClass.FIXED:
                        conditional = True
                totals.append(total)
            low += min(totals)
            high += max(totals)
        out.append(dict(low=low, high=high, effects=sorted(effects), conditional=conditional) if known else None)
    return out


# Mechanics only. Card names select transitions, never action weights.
_SIMPLE = frozenset("""
BASH BEAM_CELL BLUDGEON DASH DEFLECT FALLING_STAR IRON_WAVE NEUTRALIZE
POISONED_STAB REAP SHIV SLICE SUCKER_PUNCH TWIN_STRIKE UPPERCUT THUNDERCLAP
DAGGER_SPRAY CLEAVE WHIRLWIND SKEWER BACKFLIP POMMEL_STRIKE SHRUG_IT_OFF
INFLAME FOOTWORK DEADLY_POISON BLOODLETTING
PUMMEL SWORD_BOOMERANG LEG_SWEEP INTIMIDATE GOOD_INSTINCTS SWIFT_STRIKE
FINESSE FLASH_OF_STEEL DRAMATIC_ENTRANCE VENERATE UNLEASH
SURVIVOR DAGGER_THROW ACROBATICS ZAP DUALCAST BALL_LIGHTNING COLD_SNAP COOLHEADED GLACIER
""".split())
_EFFECTS = {"VulnerablePower": "VULNERABLE_POWER", "WeakPower": "WEAK_POWER",
            "PoisonPower": "POISON_POWER", "StrengthPower": "STRENGTH_POWER",
            "DexterityPower": "DEXTERITY_POWER"}


class Battle(Board):
    def __init__(self, frame, vocab, catalog, seed):
        super().__init__(frame, vocab)
        require(self.g[G.IN_COMBAT] and catalog is not None)
        require(frame.kind == S.Kind.COMBAT or
                (frame.kind == S.Kind.CARD_SELECT and frame.kind_sub == S.CardSelectSub.HAND_DISCARD
                 and self.g[G.SEL_MAX] == 1 and self.g[G.SEL_COUNT] == 0))
        self.catalog = catalog
        self.owner = int(self.me[P.CREATURE_ROW])
        self.units = self.tables[T.CREATURES]
        self.hero = at(self.units, self.owner)
        require(self.hero[R.SEAT] == self.seat and self.me[P.PRIVATE_VISIBLE])
        self.powers = self.tables[T.POWERS]
        self.enemies = [i for i, x in enumerate(self.units) if x[R.KIND] == S.CreatureKind.ENEMY and x[R.ALIVE]]
        require(self.enemies)
        self.seed = seed
        self.end = False
        self.stopped = set()
        self.touched = set()
        self.finished = None
        self.pending_discard = None
        self.draw_rng = random.Random(seed)
        self.hit_rng = random.Random(seed ^ 0xBB11)
        self.turn = next((r for r in self.ext(S.TURN_TABLE) if r[U.OWNER_ROW] == self.owner), None)
        self.old_incoming = self.incoming()
        self.starting_loss = int(self.turn[U.HP_LOSS_NOW]) if self.turn is not None else None
        self.relics = {name(vocab, "relic", r[S.RelicCol.RELIC_ID]) for r in self.tables[T.RELICS]
                       if r[0] == self.seat and r[1] == S.ItemZone.OWNED}
        self.root_actions = list(self.actions)
        self.root_cards = tuple(self.cards)

    def power(self, who, key):
        idx = self.v.id("power", key)
        return next((r for r in self.powers if r[W.OWNER_ROW] == who and r[W.POWER_ID] == idx and idx > 1), None)

    def amount(self, who, key):
        p = self.power(who, key)
        return int(p[W.AMOUNT]) if p is not None else 0

    def grant(self, who, key, amount):
        if not amount or not self.units[who][R.ALIVE]:
            return
        is_buff = key in ("STRENGTH_POWER", "DEXTERITY_POWER")
        artifact = self.power(who, "ARTIFACT_POWER")
        if not is_buff and artifact is not None and artifact[W.AMOUNT] > 0:
            artifact[W.AMOUNT] -= 1
            return
        p = self.power(who, key)
        if p is None:
            idx = self.v.id("power", key)
            require(idx > 1)
            p = np.array([who, idx, 0, self.v.id("enum:PowerStackType", "Counter"),
                          self.v.id("enum:PowerType", "Buff" if is_buff else "Debuff"),
                          self.owner, 1 << self.seat, -1, 0, 0], dtype='<i4')
            self.powers.append(p)
        if key == "WEAK_POWER" and not p[W.AMOUNT]:
            for r in self.tables[T.INTENTS]:
                if r[I.OWNER_ROW] == who and r[I.HITS] > 0 and r[I.DMG_SEAT0 + self.seat] >= 0:
                    r[I.DMG_SEAT0 + self.seat] = r[I.DMG_SEAT0 + self.seat] * 3 // 4
        p[W.AMOUNT] += amount
        if key == "POISON_POWER":
            self.units[who][R.POISON_NEXT_TURN] += amount
        self.touched.add(key)

    def incoming(self, source=None):
        column = I.DMG_SEAT0 + self.seat
        total = 0
        for r in self.tables[T.INTENTS]:
            who = int(r[I.OWNER_ROW])
            if (source is not None and who != source) or not at(self.units, who)[R.ALIVE] or who in self.stopped:
                continue
            if r[I.HITS] > 0:
                if r[column] < 0:
                    return None
                total += int(r[I.HITS]) * int(r[column])
        return total

    def hit(self, who, damage, hits=1):
        target = at(self.units, who)
        require(not any(r[S.FoeCol.OWNER_ROW] == who and r[S.FoeCol.FLAGS] &
                        (S.FoeFlag.HP_HIDDEN | S.FoeFlag.CAPPED | S.FoeFlag.UNHITTABLE)
                        for r in self.ext(S.FOE_TABLE)))
        require(not any(r[0] == who and r[-1] & S.FoeCalc6r6Flag.HAS_FLUTTER
                        for r in self.ext(S.FOE_CALC6R6_TABLE)))
        require(who in self.enemies and target[R.HITTABLE] and target[R.HP] > 0 and 0 < hits <= 64)
        flags = next((int(r[-1]) for r in self.ext(S.FOE_CALC5_TABLE) if r[0] == who), 0)
        spec = next((r for r in self.ext(S.FOE_CALC6_TABLE) if r[0] == who), None)
        phase = int(spec[-1]) if spec is not None else 0
        require(not phase & (S.FoeCalc6Flag.IS_INVULNERABLE | S.FoeCalc6Flag.HARDENED_SHELL_CAPPED))
        require(not flags & S.FoeCalc5Flag.HAS_SLIPPERY)
        require(not any(self.amount(who, x) for x in ("THORNS_POWER", "REFLECT_POWER", "ASLEEP_POWER",
                                                       "SLUMBER_POWER", "INTANGIBLE_POWER")))
        hp = int(target[R.HP])
        total = max(0, damage) * hits
        target[R.HP] = max(0, hp - max(0, total - int(target[R.BLOCK])))
        target[R.BLOCK] = max(0, int(target[R.BLOCK]) - total)
        if (phase & S.FoeCalc6Flag.HAS_STUN_THRESHOLD
                and target[R.HP] <= spec[S.FoeCalc6Col.STUN_THRESHOLD_HP] < hp):
            self.stopped.add(who)
        if not target[R.HP]:
            require(not phase & (S.FoeCalc6Flag.WOULD_REVIVE_OR_PHASE | S.FoeCalc6Flag.PARTNER_DEATH_ENRAGES))
            require(not flags & (S.FoeCalc5Flag.HAS_EXPLOSIVE | S.FoeCalc5Flag.DIRECT_KILL_DEALS_HP_LOSS))
            target[R.ALIVE] = target[R.HITTABLE] = 0
            self.stopped.add(who)
            if not any(self.units[x][R.ALIVE] for x in self.enemies):
                self.finished = "clear"

    def draw(self, count):
        require(0 <= count <= 20)
        if self.amount(self.owner, "NO_DRAW_POWER") and not self.end:
            return
        for _ in range(count):
            if self.me[P.HAND_COUNT] >= 10:
                break
            pile = [r for r in self.cards if r[C.SEAT] == self.seat and r[C.ZONE] == Zone.DRAW and r[C.COUNT]]
            if not pile:
                pile = [r for r in self.cards if r[C.SEAT] == self.seat and r[C.ZONE] == Zone.DISCARD and r[C.COUNT]]
                for r in pile:
                    r[C.ZONE] = Zone.DRAW
                    r[C.POS] = -1
                if not pile:
                    break
            # Known positions are public. All other instances are a multiset.
            card = next((r for r in pile if r[C.POS] == 0), None)
            if card is None:
                unknown = [r for r in pile if r[C.POS] < 0]
                require(unknown)
                card = self.draw_rng.choices(unknown, [int(r[C.COUNT]) for r in unknown])[0]
            drawn = self.copy(card)
            card[C.COUNT] -= 1
            for r in pile:
                if r[C.POS] > 0:
                    r[C.POS] -= 1
            drawn[C.ZONE], drawn[C.POS], drawn[C.COUNT] = Zone.HAND, self.me[P.HAND_COUNT], 1
            self.cards.append(drawn)
            self.me[P.HAND_COUNT] += 1
            self.me[P.CARDS_DRAWN_TURN] += 1

    def info(self, card):
        data = self.catalog.entry("card", int(card[C.CARD_ID]), int(card[C.UPGRADE_LEVEL]))
        require(data is not None)
        return data

    def orb(self, key):
        # A channel copies a visible orb of the same kind including current
        # Focus. Do not manufacture an unseen passive or evocation value.
        orbs = self.tables[T.ORBS]
        owned = [r for r in orbs if r[0] == self.seat]
        require(self.me[P.ORB_CAPACITY] > 0)
        if key != "DUALCAST":
            orb_type = "LIGHTNING_ORB" if key in ("ZAP", "BALL_LIGHTNING") else "FROST_ORB"
            example = next((r for r in owned if name(self.v, "orb", r[2]) == orb_type), None)
            require(example is not None)
            for _ in range(2 if key == "GLACIER" else 1):
                if len(owned) == self.me[P.ORB_CAPACITY]:
                    self.evoke(owned.pop(0), 1)
                owned.append(example.copy())
        else:
            require(owned)
            self.evoke(owned.pop(0), 2)
        for i, orb in enumerate(owned):
            orb[1] = i
        orbs[:] = [r for r in orbs if r[0] != self.seat] + owned
        self.clear(S.PUB_FOE_PASSIVE_TABLE)

    def evoke(self, orb, times):
        kind = name(self.v, "orb", orb[S.OrbCol.ORB_ID])
        value = int(orb[S.OrbCol.EVOKE])
        require(value >= 0)
        for _ in range(times):
            if kind == "LIGHTNING_ORB":
                targets = [i for i in self.enemies if self.units[i][R.ALIVE] and self.units[i][R.HITTABLE]]
                if not targets:
                    break
                require(not self.amount(self.owner, "ELECTRODYNAMICS_POWER"))
                self.hit(self.hit_rng.choice(targets), value)
            elif kind == "FROST_ORB":
                self.hero[R.BLOCK] += value
            elif kind == "PLASMA_ORB":
                self.me[P.ENERGY] += value
            else:
                raise Unsupported()

    def discard_prompt(self):
        self.g[G.KIND], self.g[G.KIND_SUB] = S.Kind.CARD_SELECT, S.CardSelectSub.HAND_DISCARD
        self.g[G.SEAT_SCREEN0 + self.seat] = S.Kind.CARD_SELECT
        self.g[G.PROMPT_KEY] = self.v.id("prompt_key", "card_selection/TO_DISCARD")
        self.g[G.PROMPT_SOURCE_CAT] = S.RefCategory.CARD
        self.g[G.PROMPT_SOURCE_ID] = self.pending_discard
        self.g[G.SEL_MIN] = self.g[G.SEL_MAX] = 1
        self.actions.clear()
        for i, r in enumerate(list(self.cards)):
            if r[C.ZONE] == Zone.HAND and r[C.SEAT] == self.seat and r[C.COUNT]:
                choice = self.copy(r)
                choice[C.ZONE], choice[C.LINK_ROW] = Zone.CHOICE, i
                choice[C.AUX] = self.v.id("enum:PileType", "Hand")
                choice[C.HAND_FLAGS] = choice[C.UNPLAYABLE_REASON] = 0
                self.actions.append(action(Verb.SELECT_CARD, self.seat, T.CARDS, len(self.cards)))
                self.cards.append(choice)

    def discard(self, a):
        require(self.src.kind_sub == S.CardSelectSub.HAND_DISCARD and a[A.SRC_TABLE] == T.CARDS)
        require(self.g[G.PROMPT_SOURCE_CAT] == S.RefCategory.CARD
                and name(self.v, "card", self.g[G.PROMPT_SOURCE_ID]) in ("ACROBATICS", "SURVIVOR", "DAGGER_THROW"))
        choice = at(self.cards, a[A.SRC_ROW])
        require(choice[C.ZONE] == Zone.CHOICE)
        target = at(self.cards, choice[C.LINK_ROW])
        require(target[C.ZONE] == Zone.HAND and target[C.SEAT] == self.seat and not target[C.KEYWORD_BITS] & (1 << 5))
        for r in list(self.cards):
            if r[C.SEAT] != self.seat:
                continue
            if r is target or r[C.ZONE] == Zone.PLAY:
                self.merge(r, Zone.DISCARD)
                r[C.COUNT] = 0
            elif r[C.ZONE] == Zone.CHOICE:
                r[C.COUNT] = 0
        self.g[G.KIND], self.g[G.KIND_SUB] = S.Kind.COMBAT, 0
        self.g[G.SEAT_SCREEN0 + self.seat] = S.Kind.COMBAT
        self.g[G.PROMPT_KEY:G.SEL_FLAGS + 1] = 0

    def play(self, a):
        require(a[A.SRC_TABLE] == T.CARDS)
        card = at(self.cards, a[A.SRC_ROW])
        require(card[C.SEAT] == self.seat and card[C.ZONE] == Zone.HAND
                and card[C.HAND_FLAGS] & S.HandFlag.CAN_PLAY
                and not (card[C.AFFLICTION_ID] or card[C.ENCHANT_ID] or card[C.REPLAY_COUNT]))
        key = name(self.v, "card", card[C.CARD_ID])
        meta = self.info(card)
        require(key.startswith(("STRIKE_", "DEFEND_")) or key in _SIMPLE)
        target = int(a[A.TGT_ROW])
        energy = int(self.me[P.ENERGY])
        x_cost = bool(card[C.COST_FLAGS] & S.CostFlag.COSTS_X)
        cost = energy if x_cost else int(card[C.ENERGY_COST])
        stars = max(0, int(card[C.STAR_COST]))
        require(0 <= cost <= energy and stars <= self.me[P.STARS] and not card[C.COST_FLAGS] & S.CostFlag.STAR_X)
        self.me[P.ENERGY] -= cost
        self.me[P.STARS] -= stars
        self.me[P.ENERGY_SPENT_TURN] += cost
        self.me[P.CARDS_PLAYED_TURN] += 1
        self.me[{"Attack": P.ATTACKS_PLAYED_TURN, "Skill": P.SKILLS_PLAYED_TURN,
                 "Power": P.POWERS_PLAYED_TURN}[meta["type"]]] += 1
        card[C.COUNT] = 0
        self.me[P.HAND_COUNT] -= 1
        values = self.values(card, target)
        if "Block" in values:
            require(not self.amount(self.owner, "NO_BLOCK_POWER"))
            self.hero[R.BLOCK] += values["Block"]
        if key == "BLOODLETTING":
            self.hero[R.HP] -= values["HpLoss"]
            require(self.hero[R.HP] > 0)
            self.me[P.HP_LOSS_EVENTS_COMBAT] += 1
            self.me[P.ENERGY] += values["Energy"]
        count = values.get("HitCount", 1)
        if x_cost:
            count = next((int(r[S.CardXCalcCol.EFFECTIVE_X]) for r in self.ext(S.CARD_X_CALC_TABLE)
                          if r[0] == a[A.SRC_ROW]), energy)
        targets = [target] if target >= 0 else [self.owner]
        if meta["target_type"] == "AllEnemies":
            targets = [i for i in self.enemies if self.units[i][R.ALIVE]]
        if meta["target_type"] == "RandomEnemy":
            for _ in range(count):
                alive = [i for i in self.enemies if self.units[i][R.ALIVE] and self.units[i][R.HITTABLE]]
                if not alive:
                    break
                who = self.hit_rng.choice(alive)
                self.hit(who, self.values(card, who)["Damage"])
            targets = []
        for who in targets:
            shown = self.values(card, who)
            if meta["type"] == "Attack" and count:
                self.hit(who, shown["CalculatedDamage" if key == "UNLEASH" else "Damage"], count)
            if key == "UPPERCUT":
                self.grant(who, "WEAK_POWER", shown["Power"])
                self.grant(who, "VULNERABLE_POWER", shown["Power"])
            for var, effect in _EFFECTS.items():
                if var in shown:
                    self.grant(who, effect, shown[var])
        if key == "VENERATE":
            self.me[P.STARS] += values["Stars"]
            self.me[P.STARS_GAINED_TURN] += values["Stars"]
        if key in ("DUALCAST", "ZAP", "BALL_LIGHTNING", "COLD_SNAP", "COOLHEADED", "GLACIER"):
            self.orb(key)
        if key in ("BACKFLIP", "POMMEL_STRIKE", "SHRUG_IT_OFF", "FINESSE", "FLASH_OF_STEEL",
                   "ACROBATICS", "DAGGER_THROW", "COOLHEADED"):
            self.draw(values.get("Cards", 2 if key == "BACKFLIP" else 1))
        if key in ("SURVIVOR", "DAGGER_THROW", "ACROBATICS") and self.me[P.HAND_COUNT] > 0:
            card[C.ZONE], card[C.POS], card[C.COUNT] = Zone.PLAY, 0, 1
            card[C.HAND_FLAGS] = 0
            self.pending_discard = card[C.CARD_ID]
        elif meta["type"] != "Power":
            self.merge(card, Zone.EXHAUST if card[C.KEYWORD_BITS] & 1 else Zone.DISCARD)

    def potion(self, a):
        require(a[A.SRC_TABLE] == T.POTIONS)
        p = at(self.tables[T.POTIONS], a[A.SRC_ROW])
        require(p[0] == self.seat and p[1] == S.ItemZone.OWNED)
        if a[A.VERB] == Verb.USE_POTION:
            k = S.PotCalcCol
            row = next((x for x in self.ext(S.POT_CALC_TABLE) if x[0] == a[A.SRC_ROW]), None)
            require(row is not None and row[k.FLAGS] & S.PotCalcFlag.DETERMINISTIC_EXACT)
            require(not row[k.FLAGS] & (S.PotCalcFlag.SELF_DAMAGING | S.PotCalcFlag.HAS_RANDOM_OR_CHOICE
                                        | S.PotCalcFlag.GRANTS_EXTRA_TURN | S.PotCalcFlag.GRANTS_UTILITY_BUFF
                                        | S.PotCalcFlag.GRANTS_INTANGIBLE | S.PotCalcFlag.GRANTS_BUFFER))
            target = int(a[A.TGT_ROW])
            require(target in (-1, self.owner, *self.enemies) and not row[k.AUX_AMT])
            require(np.any(row[k.DMG_SINGLE:k.AUX_AMT] > 0))
            if row[k.DMG_SINGLE] > 0:
                self.hit(target, int(row[k.DMG_SINGLE]))
            if row[k.DMG_AOE] > 0:
                for who in self.enemies:
                    self.hit(who, int(row[k.DMG_AOE]))
            self.hero[R.BLOCK] += max(0, row[k.BLOCK_GAIN])
            self.hero[R.HP] = min(self.hero[R.MAX_HP], self.hero[R.HP] + max(0, row[k.HEAL_GAIN]))
            self.me[P.ENERGY] += max(0, row[k.ENERGY_GAIN])
            self.draw(max(0, int(row[k.DRAW_GAIN])))
            for col, power in ((k.STR_GAIN, "STRENGTH_POWER"), (k.DEX_GAIN, "DEXTERITY_POWER"),
                               (k.POISON_AMT, "POISON_POWER"), (k.WEAK_AMT, "WEAK_POWER"),
                               (k.VULN_AMT, "VULNERABLE_POWER")):
                if row[col] > 0:
                    who = self.owner if col in (k.STR_GAIN, k.DEX_GAIN) else target
                    require(who >= 0)
                    self.grant(who, power, int(row[col]))
        self.tables[T.POTIONS].pop(int(a[A.SRC_ROW]))

    def loss(self):
        if self.turn is None or self.turn[U.FLAGS] & (S.TurnFlag.UNKNOWN_INCOMING | S.TurnFlag.CAPPED):
            return None
        now = self.incoming()
        if self.old_incoming is None or now is None:
            return None
        original = self.src.turn
        before = next(x for x in original if x[0] == self.owner)
        if now == self.old_incoming and before[U.BLOCK] == self.hero[R.BLOCK]:
            return self.starting_loss
        # Non-linear damage reducers and redirects require engine resolution.
        if before[U.FLAGS] & S.TurnFlag.REDUCED:
            return None
        raw = max(0, int(before[U.INCOMING]) + now - self.old_incoming)
        return max(0, raw + int(before[U.END_DMG]) - int(before[U.END_BLOCK])
                   - int(self.hero[R.BLOCK])) + int(before[U.END_LOSS])

    def enemy_move(self, who, selected):
        """Apply known effects of the current public move before the next draw.

        Damage to the player was already counted by loss(). The forecast's
        damage preview uses current powers, before the monster acts.
        """
        enemy = self.units[who]
        enemy[R.BLOCK] = 0
        shown = [r for r in self.tables[T.INTENTS] if r[I.OWNER_ROW] == who]
        intents = tuple(name(self.v, "enum:IntentType", r[I.INTENT_TYPE]) for r in shown)
        require(intents)
        if all(i in ("Attack", "Stun") for i in intents):
            return

        # Nibbit (v0.115.0). Require both the visible icons and the public
        # move IDs. Never apply these amounts to generic Defend/Buff icons.
        require(name(self.v, "monster", enemy[R.MODEL_ID]) == "NIBBIT"
                and name(self.v, "enum:GameMode", self.g[G.GAME_MODE]) == "Standard"
                and len(selected) == 1)
        nxt = selected[0]
        require(nxt[F.CLASS] == S.ForecastClass.FIXED and nxt[F.PROB] == S.FORECAST_PROB_ONE)
        move = int(nxt[F.SHOWN_ORD]), int(nxt[F.MOVE_ORD])
        next_type = name(self.v, "enum:IntentType", nxt[F.INTENT_TYPE])
        asc = int(self.g[G.ASCENSION])
        require(0 <= asc <= 10)
        if intents == ("Attack", "Defend") and move == (2, 3) and next_type == "Buff":
            # Slice. The recorded solo and two-player multipliers are 1 and 2.
            require(self.src.n_seats in (1, 2) and shown[0][I.HITS] == 1 and nxt[F.HITS] == 0)
            enemy[R.BLOCK] = (6 if asc >= 8 else 5) * self.src.n_seats
            return

        # Hiss precedes Butt. Validate the unbuffed preview before changing
        # it, including when an existing Weak stack expires on this turn.
        require(intents == ("Buff",) and move == (3, 1) and next_type == "Attack" and nxt[F.HITS] == 1)
        weak = self.amount(who, "WEAK_POWER")
        before = (13 if asc >= 9 else 12) + self.amount(who, "STRENGTH_POWER")
        gain = 3 if asc >= 9 else 2
        require(before > 0)
        for seat in range(self.src.n_seats):
            col = F.DMG_SEAT0 + seat
            if nxt[col] < 0:
                continue
            require(nxt[col] == before or (weak > 0 and nxt[col] == before * 3 // 4))
            nxt[col] = (before + gain) * 3 // 4 if weak > 1 else before + gain
        self.grant(who, "STRENGTH_POWER", gain)
        self.power(who, "STRENGTH_POWER")[W.APPLIER_ROW] = who

    def advance(self):
        # Stop after the following player draw. No joint path is inferred
        # from the two *marginal* forecast tables.
        self.end = True
        loss = self.loss()
        require(loss is not None and 0 <= loss and not self.g[G.ACT_DOMINION])
        if loss >= self.hero[R.HP]:
            self.finished = "down"
            return
        require(not self.tables[T.ORBS] and not self.tables[T.ARROWS])
        require(not (self.relics & {"RUNIC_PYRAMID", "ICE_CREAM", "SNECKO_EYE"}))
        require(not any(self.amount(self.owner, x) for x in
                        ("BARRICADE_POWER", "BLUR_POWER", "RETAIN_HAND_POWER", "CORRUPTION_POWER")))
        require(not self.power_unknown())
        groups = forecast(self.src, self.v, 1)
        rng = random.Random(self.seed ^ 0xAAC0)
        next_intents = []
        for who in self.enemies:
            moves = groups.get(who)
            require(moves and who not in self.stopped)
            selected = rng.choices(moves, weights=[int(m[0][F.PROB]) for m in moves])[0]
            enemy = self.units[who]
            # Never edit the source frame or another branch's forecast.
            selected = [r.copy() for r in selected]
            self.enemy_move(who, selected)
            if enemy[R.POISON_NEXT_TURN] > 0:
                enemy[R.HP] -= enemy[R.POISON_NEXT_TURN]
                require(enemy[R.HP] > 0)
                enemy[R.POISON_NEXT_TURN] -= 1
            for r in selected:
                new = r[:len(I)].copy()
                new[I.FLAGS] &= int(S.IntentFlag.HAS_TIP)
                if new[I.HITS] > 0:
                    require(new[I.DMG_SEAT0 + self.seat] >= 0)
                    if self.amount(who, "WEAK_POWER") > 1 and "WEAK_POWER" in self.touched:
                        new[I.DMG_SEAT0 + self.seat] = new[I.DMG_SEAT0 + self.seat] * 3 // 4
                next_intents.append(new)
        self.tables[T.INTENTS] = next_intents
        self.clear(S.FORECAST_TABLE, S.PUB_FOE_PASSIVE_TABLE, S.FOE_CALC5_TABLE, S.FOE_CALC6_TABLE,
                   S.TURN_CALC6_TABLE, S.FOE_CALC6R6_TABLE)
        for p in self.powers:
            if p[W.OWNER_ROW] in self.enemies and name(self.v, "power", p[W.POWER_ID]) in (
                    "VULNERABLE_POWER", "WEAK_POWER", "POISON_POWER"):
                p[W.AMOUNT] -= 1
        self.hero[R.HP] -= loss
        self.hero[R.BLOCK] = 0
        self.g[G.COMBAT_ROUND] += 1
        self.me[P.TURN_NUMBER] += 1
        self.me[P.CARDS_PLAYED_TURN:P.HP_LOSS_EVENTS_COMBAT] = 0
        self.me[P.HP_LOSS_EVENTS_COMBAT] += int(loss > 0)
        self.me[P.ENERGY] = self.me[P.MAX_ENERGY]
        for r in list(self.cards):
            if r[C.SEAT] == self.seat and r[C.ZONE] == Zone.HAND:
                require(not self.info(r)["has_turn_end_in_hand_effect"])
                if r[C.KEYWORD_BITS] & (1 << 4):
                    continue
                r[C.COUNT] = 0
                self.me[P.HAND_COUNT] -= 1
                self.merge(r, Zone.EXHAUST if r[C.KEYWORD_BITS] & 2 else Zone.DISCARD)
        self.draw(5)

    def power_unknown(self):
        simple = {"STRENGTH_POWER", "DEXTERITY_POWER", "ARTIFACT_POWER", "VULNERABLE_POWER",
                  "WEAK_POWER", "POISON_POWER"}
        for p in self.powers:
            key = name(self.v, "power", p[W.POWER_ID])
            if key not in simple or (key in ("WEAK_POWER", "VULNERABLE_POWER", "POISON_POWER")
                                      and p[W.OWNER_ROW] == self.owner):
                return True
        return False

    def rebuild(self):
        self.me[P.HP], self.me[P.BLOCK] = self.hero[R.HP], self.hero[R.BLOCK]
        self.powers[:] = sorted((r for r in self.powers if r[W.AMOUNT]), key=lambda r: r[W.OWNER_ROW])
        for i, unit in enumerate(self.units):
            for t, off, count in ((T.POWERS, R.POWER_OFF, R.POWER_CNT), (T.INTENTS, R.INTENT_OFF, R.INTENT_CNT)):
                rows = [j for j, r in enumerate(self.tables[t]) if r[0] == i]
                unit[off], unit[count] = (rows[0], len(rows)) if rows else (-1, 0)
                if t == T.POWERS and self.end:
                    for order, idx in enumerate(rows):
                        self.powers[idx][W.ORDER] = order
        for zone, column in ((Zone.HAND, P.HAND_COUNT), (Zone.DRAW, P.DRAW_COUNT),
                             (Zone.DISCARD, P.DISCARD_COUNT), (Zone.EXHAUST, P.EXHAUST_COUNT)):
            self.me[column] = sum(int(r[C.COUNT]) for r in self.cards
                                  if r[C.SEAT] == self.seat and r[C.ZONE] == zone)
        self.actions[:] = [action(Verb.END_TURN, self.seat)]
        pos = 0
        live = [i for i in self.enemies if self.units[i][R.ALIVE] and self.units[i][R.HITTABLE]]
        for i, r in enumerate(self.cards):
            if r[C.SEAT] != self.seat or r[C.ZONE] != Zone.HAND or not r[C.COUNT]:
                continue
            meta = self.info(r)
            r[C.POS] = pos
            pos += 1
            cost = int(r[C.ENERGY_COST])
            affordable = (cost <= self.me[P.ENERGY] or r[C.COST_FLAGS] & S.CostFlag.COSTS_X)
            can = (affordable and r[C.STAR_COST] <= self.me[P.STARS] and not r[C.KEYWORD_BITS] & (1 << 3)
                   and not r[C.UNPLAYABLE_REASON] & ~int(16 | 32))
            r[C.HAND_FLAGS] = int(bool(can))
            r[C.ENERGY_COST_COLOR] = self.v.id("enum:CardCostColor",
                                                "Unmodified" if affordable else "InsufficientResources")
            r[C.STAR_COST_COLOR] = self.v.id("enum:CardCostColor", "Unmodified")
            r[C.UNPLAYABLE_REASON] = 0 if can else (16 if not affordable else r[C.UNPLAYABLE_REASON])
            if not can:
                continue
            original = [x for x in self.root_actions if x[A.VERB] == Verb.PLAY_CARD and x[A.SRC_ROW] == i
                        and i < len(self.root_cards) and self.root_cards[i] is r]
            if original and not self.end:
                self.actions.extend(x.copy() for x in original if x[A.TGT_ROW] < 0
                                    or at(self.units, x[A.TGT_ROW])[R.ALIVE])
            elif meta["target_type"] in ("AnyEnemy", "Self", "None", "AllEnemies", "RandomEnemy"):
                targets = live if meta["target_type"] == "AnyEnemy" else [-1]
                self.actions.extend(action(Verb.PLAY_CARD, self.seat, T.CARDS, i, who) for who in targets)
            else:
                raise Unsupported()
            if self.end or self.touched & {"VULNERABLE_POWER", "STRENGTH_POWER", "DEXTERITY_POWER"}:
                self.refresh_previews(r, live)
        for a in self.root_actions:
            if a[A.SRC_TABLE] != T.POTIONS or a[A.VERB] not in (Verb.USE_POTION, Verb.DISCARD_POTION):
                continue
            old = at(self.src.table(T.POTIONS), a[A.SRC_ROW])
            for i, potion in enumerate(self.tables[T.POTIONS]):
                if np.array_equal(old[:4], potion[:4]) and (a[A.TGT_ROW] < 0 or at(self.units, a[A.TGT_ROW])[R.ALIVE]):
                    x = a.copy()
                    x[A.SRC_ROW] = i
                    self.actions.append(x)
        self.recalculate()

    def refresh_previews(self, card, live):
        values = [r for r in self.vars.get(id(card), ()) if r[V.TARGET_ROW] == -1]
        self.vars[id(card)] = values
        for r in list(values):
            key = name(self.v, "var_name", r[V.VAR_ID])
            if key == "Damage":
                r[V.SHOWN] = max(0, int(r[V.ENCHANTED]) + self.amount(self.owner, "STRENGTH_POWER"))
                for target in live:
                    if self.amount(target, "VULNERABLE_POWER") > 0:
                        x = r.copy()
                        x[V.TARGET_ROW], x[V.SHOWN] = target, r[V.SHOWN] * 3 // 2
                        values.append(x)
            elif key == "Block":
                r[V.SHOWN] = max(0, int(r[V.ENCHANTED]) + self.amount(self.owner, "DEXTERITY_POWER"))

    def recalculate(self):
        # Refresh the derived combat tables instead of importing the parent
        # hand's lethal / block reachability bits into a smaller hand.
        # Retain environmental constraints, but never carry a claim that
        # this smaller hand already reaches a kill or a stun.
        self.clear(S.TURN_CALC6_TABLE)
        for calc in self.ext(S.FOE_CALC5_TABLE):
            calc[2:4] = 0
            calc[-1] &= ~int(S.FoeCalc5Flag.CAN_STRIP_ALL_SLIPPERY)
        for calc in self.ext(S.FOE_CALC6R6_TABLE):
            calc[2:6] = 0
            calc[-1] &= int(S.FoeCalc6r6Flag.HAS_FLUTTER | S.FoeCalc6r6Flag.HAS_TENDER)
        if self.stopped:
            self.tables[T.INTENTS] = [r for r in self.tables[T.INTENTS] if r[0] not in self.stopped]
            self.clear(S.FORECAST_TABLE)
            for who in sorted(self.stopped):
                if self.units[who][R.ALIVE]:
                    self.tables[T.INTENTS].append(np.asarray([
                        who, 0, self.v.id("enum:IntentType", "Stun"), 0, 0, -1, -1, -1, -1, 0], dtype='<i4'))
            self.tables[T.INTENTS].sort(key=lambda r: r[I.OWNER_ROW])
            for i, unit in enumerate(self.units):
                indexes = [j for j, r in enumerate(self.tables[T.INTENTS]) if r[0] == i]
                unit[R.INTENT_OFF], unit[R.INTENT_CNT] = (indexes[0], len(indexes)) if indexes else (-1, 0)
        def reachable(variable, who):
            budget = min(100, int(self.me[P.ENERGY]))
            best = [0] * (budget + 1)
            for card in self.cards:
                if (card[C.SEAT] != self.seat or card[C.ZONE] != Zone.HAND or not card[C.COUNT]
                        or not card[C.HAND_FLAGS] & S.HandFlag.CAN_PLAY):
                    continue
                cost = int(card[C.ENERGY_COST])
                if cost < 0:
                    continue
                shown = self.values(card, who)
                amount = shown.get(variable, 0) * (shown.get("HitCount", 1) if variable == "Damage" else 1)
                for b in range(budget, cost - 1, -1):
                    best[b] = max(best[b], best[b - cost] + amount)
            return best[-1]
        for foe in self.ext(S.FOE_TABLE):
            who = int(foe[0])
            target = self.units[who]
            damage = reachable("Damage", who)
            hp = int(target[R.HP] + target[R.BLOCK])
            foe[1:4] = hp, damage, self.incoming(who) or 0
            foe[4] &= ~int(S.FoeFlag.KILL)
            if damage >= hp > 0:
                foe[4] |= S.FoeFlag.KILL
            for row in self.ext(S.FOE_CALC6_TABLE):
                if row[0] == who:
                    row[1:3] = damage, max(0, hp - damage)
                    row[-1] &= ~int(S.FoeCalc6Flag.CAN_KNOCKOUT_PHASE | S.FoeCalc6Flag.CAN_TRIGGER_STUN_THIS_TURN
                                    | S.FoeCalc6Flag.DOOM_LETHAL_WITH_HAND | S.FoeCalc6Flag.DOOM_LETHAL_BEFORE_ACT_WITH_HAND)
                    if row[-1] & S.FoeCalc6Flag.HAS_STUN_THRESHOLD:
                        gap = max(0, int(target[R.HP]) - row[S.FoeCalc6Col.STUN_THRESHOLD_HP])
                        row[4:6] = gap, max(0, gap + target[R.BLOCK] - damage)
        if self.turn is not None:
            loss = self.loss()
            now = self.incoming()
            if self.end:
                self.turn[U.END_BLOCK:U.FLAGS + 1] = 0
                loss = now
            if now is not None and self.old_incoming is not None:
                self.turn[U.INCOMING] = now if self.end else max(0, self.turn[U.INCOMING] + now - self.old_incoming)
            self.turn[U.HP], self.turn[U.BLOCK] = self.me[P.HP], self.me[P.BLOCK]
            if loss is not None:
                block = reachable("Block", -1)
                self.turn[U.HP_LOSS_NOW:U.FLAGS] = loss, block, max(0, loss - block)
                self.turn[U.FLAGS] &= ~int(S.TurnFlag.LETHAL_NOW | S.TurnFlag.LETHAL_UNAVOIDABLE)
                if loss >= self.me[P.HP]:
                    self.turn[U.FLAGS] |= S.TurnFlag.LETHAL_NOW
                if loss - block >= self.me[P.HP]:
                    self.turn[U.FLAGS] |= S.TurnFlag.LETHAL_UNAVOIDABLE

    def project(self, row):
        a = at(self.actions, row)
        require(a[A.SEAT] == self.seat)
        if a[A.VERB] == Verb.END_TURN:
            self.advance()
        elif a[A.VERB] == Verb.SELECT_CARD:
            self.discard(a)
        elif a[A.VERB] == Verb.PLAY_CARD:
            self.play(a)
        elif a[A.VERB] in (Verb.USE_POTION, Verb.DISCARD_POTION):
            self.potion(a)
        else:
            raise Unsupported()
        if self.finished:
            return None
        self.rebuild()
        if self.pending_discard is not None:
            self.discard_prompt()
        return self.finish()
