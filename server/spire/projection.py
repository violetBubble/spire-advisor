"""Public observation projections for the optional, read-only value display.

Every branch starts from an OBS. No engine handles, save state, draw-order
trailer, or observations from the future are inputs to this module.
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np

from . import schema as S
from .proto import Frame, fnv1a32, parse_frame
from .schema import (ActionCol as A, CardCol as C, G, H, ItemZone, Kind,
                     MapNodeCol as N, MapNodeState, OptionCol as O, OptionKind,
                     SeatCol as P, Table as T, VarCol as V, Verb, Zone)


# Public projections share most of their tables. Keep only small byte
# strings, with a strict upper bound independent of the number of sessions.
@lru_cache(maxsize=384)
def _small_hash(data):
    return fnv1a32(data)


def _table_hash(data):
    return _small_hash(data) if len(data) <= 2048 else fnv1a32(data)


class Unsupported(ValueError):
    """A public fact needed for the transition isn't available."""


def require(test):
    if not test:
        raise Unsupported()


def at(rows, index):
    require(0 <= index < len(rows))
    return rows[index]


def name(vocab, cat, idx):
    require(1 < idx < vocab.size(cat))
    return vocab.name(cat, int(idx))


def public(frame):
    g = frame.gvals
    seat = g[G.ACTING_SEAT]
    return (frame.is_obs and not frame.elided and frame.hd_entry < 0
            and not frame.flags & S.FrameFlag.OVERFLOW and 0 <= seat < frame.n_seats <= 4
            and len(frame.table(T.SEATS)) == frame.n_seats
            and (frame.n_seats == 1 or (g[G.VIEW_MODE] == S.ViewMode.SEAT and g[G.VIEW_SEAT] == seat))
            and frame.table(T.SEATS)[seat, P.ALIVE] == 1)


class Board:
    """Copy-on-construction tables. Variable pointers follow their entity, including duplicates."""

    def __init__(self, frame: Frame, vocab):
        require(public(frame))
        self.src = frame
        self.v = vocab
        self.g = frame.glob.copy()
        self.seat = int(self.g[G.ACTING_SEAT])
        self.tables = {t: [r.copy() for r in frame.table(t)] for t in T}
        self.me = self.tables[T.SEATS][self.seat]
        self.vars = {}
        for x in self.tables[T.VARS]:
            owner = at(self.tables[T(int(x[V.OWNER_TABLE]))], int(x[V.OWNER_ROW]))
            self.vars.setdefault(id(owner), []).append(x)
        self.extra = {}
        off = int(frame.directory[-1, 3]) // 4 + frame.actions.size
        while off < len(frame.words):
            tid, count, width, pos, _ = map(int, frame.words[off:off + 5])
            require(pos == (off + 5) * 4 and count >= 0 and width > 0)
            off += 5
            self.extra[tid] = frame.words[off:off + count * width].reshape(count, width).copy()
            off += count * width
        self.cards = self.tables[T.CARDS]
        self.actions = self.tables[T.ACTIONS]

    def ext(self, table):
        return self.extra.get(table, ())

    def clear(self, *extensions):
        for t in extensions:
            if t in self.extra:
                self.extra[t] = self.extra[t][:0]

    def values(self, entity, target=-1):
        out = {}
        for dest in (-1, target) if target >= 0 else (-1,):
            for x in self.vars.get(id(entity), ()):
                if x[V.TARGET_ROW] == dest:
                    out[name(self.v, "var_name", x[V.VAR_ID])] = int(x[V.SHOWN])
        return out

    def copy(self, entity):
        new = entity.copy()
        self.vars[id(new)] = [r.copy() for r in self.vars.get(id(entity), ())]
        return new

    def merge(self, entity, zone, *, owner=None):
        owner = self.seat if owner is None else owner
        r = self.copy(entity)
        r[C.SEAT], r[C.ZONE], r[C.COUNT], r[C.POS] = owner, zone, 1, -1
        r[C.LINK_ROW], r[C.AUX], r[C.SEL_COUNT] = -1, -1, 0
        r[C.HAND_FLAGS] = r[C.UNPLAYABLE_REASON] = 0
        r[C.ENERGY_COST_COLOR] = r[C.STAR_COST_COLOR] = 0
        r[C.COST_FLAGS] &= ~int(S.CostFlag.COST_JUST_UPGRADED | S.CostFlag.STAR_JUST_UPGRADED)
        self.vars[id(r)] = [x for x in self.vars[id(r)] if x[V.TARGET_ROW] == -1]
        for other in self.cards:
            if (other[C.ZONE] == zone and other[C.SEAT] == owner and other[C.POS] == -1
                    and np.array_equal(other[C.CARD_ID:C.VAR_OFF], r[C.CARD_ID:C.VAR_OFF])
                    and self.values(other) == self.values(r)):
                other[C.COUNT] += 1
                return
        self.cards.append(r)

    def finish(self):
        # Sort and relocate card pointers before rebuilding the directory. Do not
        # retain speculative menu links or transient derived rows from the parent.
        old = self.cards.copy()
        self.cards[:] = sorted((r for r in old if r[C.COUNT] > 0),
                                key=lambda r: (r[C.SEAT], r[C.ZONE], r[C.POS], r[C.CARD_ID], r[C.UPGRADE_LEVEL]))
        remap = {id(card): i for i, card in enumerate(self.cards)}
        for card in self.cards:
            if card[C.LINK_ROW] >= 0:
                card[C.LINK_ROW] = remap[id(at(old, card[C.LINK_ROW]))]
        for action in self.actions:
            if action[A.SRC_TABLE] == T.CARDS:
                action[A.SRC_ROW] = remap[id(at(old, action[A.SRC_ROW]))]
        variables = []
        for table, cols in ((T.CARDS, C), (T.POWERS, S.PowerCol), (T.RELICS, S.RelicCol),
                            (T.POTIONS, S.PotionCol), (T.OPTIONS, O)):
            for i, r in enumerate(self.tables[table]):
                vs = self.vars.get(id(r), ())
                r[cols.VAR_OFF] = len(variables) if vs else -1
                r[cols.VAR_CNT] = len(vs)
                for x in vs:
                    x[V.OWNER_ROW], x[V.OWNER_TABLE] = i, table
                    variables.append(x)
        self.tables[T.VARS] = variables
        self.clear(S.PUB_PARENT_MENU_TABLE, S.STRUCT_REF_TABLE, S.PUB_CARD_ROW_EXTRA_TABLE,
                   S.PUB_CARD_META_TABLE, S.POT_CALC_TABLE, S.CARD_X_CALC_TABLE)
        require(len(self.actions) > 0)
        header = self.src.header.copy()
        header[H.STEP_ID] += 1
        header[H.N_ACTIONS] = len(self.actions)
        header[H.AUTO_STEPS] = header[H.HOST_US] = 0
        directory = self.src.directory.copy()
        buf = bytearray(header.tobytes() + self.g.tobytes() + directory.tobytes())
        for t, rows in self.tables.items():
            data = np.asarray(rows, dtype='<i4').tobytes()
            require(len(data) == len(rows) * S.N_COLS[t] * 4)
            directory[t, 1] = len(rows)
            directory[t, 3] = len(buf)
            directory[t, 4] = np.uint32(_table_hash(data)).view(np.int32)
            buf.extend(data)
        for t, rows in self.extra.items():
            data = rows.astype('<i4', copy=False).tobytes()
            buf.extend(np.asarray([t, *rows.shape, len(buf) + 20, _table_hash(data)], dtype='<u4').tobytes())
            buf.extend(data)
        start = header.nbytes + self.g.nbytes
        buf[start:start + directory.nbytes] = directory.tobytes()
        np.frombuffer(buf, dtype='<i4')[H.FRAME_BYTES] = len(buf)
        return parse_frame(bytes(buf))


def action(verb, seat, table=-1, row=-1, target=-1):
    return np.array([verb, seat, table, row, target, 0, 0], dtype='<i4')


class Macro(Board):
    """Compare public inventories on the same map, with no imagined future rewards."""

    def acquire(self, table, index, *, owner=None):
        owner = self.seat if owner is None else owner
        require(owner == self.seat or (table == T.RELICS and 0 <= owner < self.src.n_seats))
        item = at(self.tables[table], index)
        if table == T.CARDS:
            require(item[C.ZONE] in (Zone.OFFER, Zone.PREVIEW, Zone.CHOICE))
            require(item[C.CARD_ID] > 1)
            self.merge(item, Zone.DECK)
            self.me[P.DECK_COUNT] += 1
            return
        require(table in (T.RELICS, T.POTIONS) and item[1] == ItemZone.OFFER and item[3] > 1)
        taken = {x[2] for x in self.tables[table] if x[0] == owner and x[1] == ItemZone.OWNED}
        slot = next(i for i in range(len(taken) + 1) if i not in taken)
        if table == T.POTIONS:
            require(slot < self.me[P.POTION_SLOTS])
            item[S.PotionCol.FLAGS] = S.PotionFlag.DISCARDABLE
        item[:3] = owner, ItemZone.OWNED, slot

    def choose(self, choice):
        require(choice[C.ZONE] == Zone.CHOICE and choice[C.SEAT] == self.seat)
        linked = int(choice[C.LINK_ROW])
        deck = at(self.cards, linked)
        require(deck[C.ZONE] == Zone.DECK and deck[C.SEAT] == self.seat and deck[C.COUNT] > 0)
        deck[C.COUNT] -= 1
        self.me[P.DECK_COUNT] -= 1
        if self.src.kind_sub == S.CardSelectSub.DECK_REMOVAL:
            return
        require(self.src.kind_sub in (S.CardSelectSub.DECK_UPGRADE, S.CardSelectSub.DECK_ENCHANT,
                                      S.CardSelectSub.DECK_TRANSFORM))
        for i, r in enumerate(self.cards):
            if r[C.ZONE] == Zone.PREVIEW and r[C.LINK_ROW] >= 0 and at(self.cards, r[C.LINK_ROW]) is choice:
                self.acquire(T.CARDS, i)
                return
        raise Unsupported()

    def deck_menu(self, row):
        """Expand an option only when the OBS identifies its next public choice."""
        a = at(self.actions, row)
        if a[A.VERB] != Verb.CHOOSE_OPTION or a[A.SRC_TABLE] != T.OPTIONS:
            return None
        opt = at(self.tables[T.OPTIONS], a[A.SRC_ROW])
        cat = {OptionKind.REST_OPTION: "rest_option", OptionKind.SHOP_ENTRY: "shop_section",
               OptionKind.REWARD_ITEM: "enum:RewardType"}.get(opt[O.KIND])
        if cat is None:
            return None
        key = name(self.v, cat, opt[O.KEY_ID])
        if key in ("SMITH", "UpgradeCard"):
            return "upgrade"
        if key in ("CARD_REMOVAL", "RemoveCard"):
            return "remove"
        return None

    def edit_deck(self, idx, operation, catalog, *, owner=None):
        # A public map overview can evaluate another seat's Smith from this perspective.
        require(owner is None or operation == "upgrade")
        owner = self.seat if owner is None else owner
        card = at(self.cards, idx)
        require(card[C.ZONE] == Zone.DECK and card[C.SEAT] == owner and catalog is not None)
        level = int(card[C.UPGRADE_LEVEL])
        cid = int(card[C.CARD_ID])
        old = catalog.entry("card", cid, level)
        require(old and card[C.COUNT] > 0)
        if operation == "remove":
            require("Eternal" not in old["keywords"] and old["type"] != "Quest")
            card[C.COUNT] -= 1
            self.me[P.DECK_COUNT] -= 1
            if self.src.kind == Kind.SHOP:
                for row in self.ext(S.PUB_RUN_TABLE):
                    row[S.PubRunCol.REMOVALS_USED] += 1
            return
        require(operation == "upgrade" and level < old["max_upgrade_level"]
                and not card[C.ENCHANT_ID] and not card[C.AFFLICTION_ID])
        meta = catalog.entry("card", cid, level + 1)
        require(meta and meta["level"] == level + 1 and card[C.ENERGY_COST] == old["energy_cost"])
        new = self.copy(card)
        new[C.UPGRADE_LEVEL] += 1
        new[C.ENERGY_COST], new[C.STAR_COST] = meta["energy_cost"], meta["star_cost"]
        new[C.KEYWORD_BITS] = sum(1 << i for i, key in enumerate(
            ("Exhaust", "Ethereal", "Innate", "Unplayable", "Retain", "Sly", "Eternal")) if key in meta["keywords"])
        vals = []
        for key, var in meta["vars"].items():
            if var["printed"]:
                var_id = self.v.id("var_name", key)
                require(var_id > 1)
                base = int(var["base"])
                vals.append(np.array([T.CARDS, 0, -1, var_id, base, base, base, 0], dtype='<i4'))
        self.vars[id(new)] = sorted(vals, key=lambda x: x[V.VAR_ID])
        card[C.COUNT] -= 1
        self.merge(new, Zone.DECK, owner=owner)

    def option(self, opt):
        require(not opt[O.FLAGS] & (S.OptionFlag.LOCKED | S.OptionFlag.LETHAL))
        if opt[O.FLAGS] & S.OptionFlag.IS_PROCEED:
            return
        kind = opt[O.KIND]
        if kind == OptionKind.CARD_REWARD_ALT:
            require(name(self.v, "card_reward_alt", opt[O.KEY_ID]) == "SKIP")
        elif kind == OptionKind.BUNDLE:
            group = [i for i, r in enumerate(self.cards)
                     if r[C.ZONE] == Zone.OFFER and r[C.AUX] == opt[O.GROUP]]
            require(group)
            for idx in group:
                self.acquire(T.CARDS, idx)
        elif kind == OptionKind.REST_OPTION:
            require(name(self.v, "rest_option", opt[O.KEY_ID]) == "HEAL")
            amount = self.values(opt).get("Heal", 0)
            require(amount > 0)
            self.me[P.HP] = min(self.me[P.MAX_HP], self.me[P.HP] + amount)
        elif kind == OptionKind.EVENT_OPTION:
            # An ancient's displayed relic can be compared as inventory only.
            # A text reference, a price or an unresolved event page is not a reward.
            require(self.g[G.EVENT_FLAGS] & S.EventFlag.ANCIENT
                    and opt[O.REF_TABLE] == T.RELICS and opt[O.PRICE] <= 0 and opt[O.VAR_CNT] == 0)
            self.acquire(T.RELICS, opt[O.REF_ROW])
        elif kind in (OptionKind.SHOP_ENTRY, OptionKind.REWARD_ITEM, OptionKind.TREASURE_RELIC):
            if kind == OptionKind.SHOP_ENTRY:
                require(0 <= opt[O.PRICE] <= self.me[P.GOLD])
                self.me[P.GOLD] -= opt[O.PRICE]
            if opt[O.REF_TABLE] >= 0:
                self.acquire(T(int(opt[O.REF_TABLE])), opt[O.REF_ROW])
            else:
                require(kind == OptionKind.REWARD_ITEM and opt[O.AMOUNT] > 0
                        and name(self.v, "enum:RewardType", opt[O.KEY_ID]) == "Gold")
                self.me[P.GOLD] += opt[O.AMOUNT]
        else:
            raise Unsupported()

    def travel(self, index):
        # Topology only. Hold resources constant across this layer, even on an
        # unknown room. No future encounter, item or event is synthesized.
        nodes = self.tables[T.MAP_NODES]
        point = at(nodes, index)
        require(point[N.STATE] == MapNodeState.REACHABLE)
        children = {int(b) for a, b in self.tables[T.MAP_EDGES] if a == index}
        require(children)
        for i, x in enumerate(nodes):
            if x[N.STATE] == MapNodeState.CURRENT:
                x[N.STATE] = MapNodeState.VISITED
            if x[N.STATE] == MapNodeState.REACHABLE:
                x[N.STATE] = MapNodeState.NORMAL
            if i in children:
                x[N.STATE] = MapNodeState.REACHABLE
            x[N.FLAGS] &= 15
        point[N.STATE] = MapNodeState.CURRENT
        self.g[G.CUR_ROW], self.g[G.CUR_COL] = point[N.ROW], point[N.COL]
        self.g[G.TOTAL_FLOOR] += 1
        self.g[G.ACT_FLOOR] += 1
        self.g[G.ROOM_TYPE] = 0
        self.clear(S.ROUTE_TABLE, S.PUB_MAP_NODE_ODDS_TABLE)

    def project(self, row, deck_index=None, catalog=None, *, mend_heals=None):
        require(not self.g[G.IN_COMBAT])
        a = at(self.actions, row)
        verb, seat, table, src = map(int, a[:4])
        require(seat == self.seat)
        if verb == Verb.PICK_OFFER_CARD and self.src.kind == Kind.CARD_REWARD and table == T.CARDS:
            self.acquire(T.CARDS, src)
        elif verb == Verb.SELECT_CARD and self.src.kind == Kind.CARD_SELECT and table == T.CARDS:
            self.choose(at(self.cards, src))
        elif verb == Verb.CHOOSE_OPTION and table == T.OPTIONS:
            opt = at(self.tables[T.OPTIONS], src)
            if deck_index is not None:
                require(not opt[O.FLAGS] & (S.OptionFlag.LOCKED | S.OptionFlag.LETHAL))
                if self.src.kind == Kind.SHOP:
                    require(0 <= opt[O.PRICE] <= self.me[P.GOLD])
                    self.me[P.GOLD] -= opt[O.PRICE]
                self.edit_deck(deck_index, self.deck_menu(row), catalog)
            elif (self.src.kind == Kind.REST and opt[O.KIND] == OptionKind.REST_OPTION
                  and name(self.v, "rest_option", opt[O.KEY_ID]) == "MEND"):
                target = int(a[A.AUX])
                require(not opt[O.FLAGS] & S.OptionFlag.LOCKED and self.src.n_seats > 1
                        and target != seat and 0 <= target < self.src.n_seats
                        and isinstance(mend_heals, list) and len(mend_heals) == self.src.n_seats)
                ally = self.tables[T.SEATS][target]
                heal = mend_heals[target]
                require(ally[P.ALIVE] and type(heal) is int and heal > 0)
                ally[P.HP] = min(int(ally[P.MAX_HP]), int(ally[P.HP]) + heal)
            else:
                self.option(opt)
        elif verb == Verb.TRAVEL and table == T.MAP_NODES:
            self.travel(src)
        elif verb == Verb.DISCARD_POTION and table == T.POTIONS:
            p = at(self.tables[T.POTIONS], src)
            require(p[0] == seat and p[1] == ItemZone.OWNED)
            p[1] = ItemZone.OFFER
        else:
            require(verb in (Verb.SKIP, Verb.PROCEED, Verb.CANCEL))
        return self.inventory()

    def inventory(self):
        seat = self.seat
        self.cards[:] = [x for x in self.cards if x[C.ZONE] == Zone.DECK]
        for table in (T.RELICS, T.POTIONS):
            self.tables[table] = sorted((r for r in self.tables[table] if r[1] == ItemZone.OWNED),
                                        key=lambda r: (r[0], r[2]))
        for table in (T.OPTIONS, T.REFS, T.CELLS):
            self.tables[table].clear()
        self.g[G.KIND], self.g[G.KIND_SUB] = Kind.MAP, 0
        self.g[G.PROMPT_KEY:G.PLAYERS_ALIVE] = 0
        self.g[G.SEL_ENCHANT_ID:G.SEL_ENCHANT_AMOUNT + 1] = 0
        self.g[G.SEAT_SCREEN0 + seat] = Kind.MAP
        self.actions[:] = [action(Verb.TRAVEL, seat, T.MAP_NODES, i)
                           for i, r in enumerate(self.tables[T.MAP_NODES]) if r[N.STATE] == MapNodeState.REACHABLE]
        if not self.actions:
            self.actions.append(action(Verb.PROCEED, seat))
        return self.finish()
