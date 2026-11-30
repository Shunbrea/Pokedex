"""寶可夢盒整理:家族總表、帳號狀態、處理策略、清理搜尋碼產生(與 UI 分離)。

- 家族 = 共用糖果的單位(data/box.json,由 scripts/build_box_data.py 產出)
- 帳號狀態與設定存在 user_data/box_state.json(納入版控;亦可匯出/匯入)
- 搜尋碼:Pokémon GO 的搜尋為「& 分隔的 AND 子句,子句內 , 為 OR」(合取範式),
  因此「不同家族套不同 IV 規則」無法塞進同一串,改為「每種策略一串」。
"""

import copy
import json
import os

from . import loader

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 可用環境變數 POKEGODEX_BOX_STATE 指定其他路徑(測試/多帳號用)
STATE_PATH = os.environ.get("POKEGODEX_BOX_STATE") or os.path.join(ROOT, "user_data", "box_state.json")

LEAGUES = {"great": "超級", "ultra": "高級", "master": "大師"}

TAG_ZH = {
    "legendary": "傳說", "mythical": "幻", "ultrabeast": "究極異獸",
    "starter": "御三家", "regional": "地區限定", "untradeable": "不可交換",
}
PROTECTED_TAGS = ("legendary", "mythical", "ultrabeast")

# 世代/地區:(key, 名稱, 圖鑑編號起, 迄)。洗翠為劍盾後的 899–905
REGIONS = [
    ("kanto", "關都", 1, 151), ("johto", "城都", 152, 251), ("hoenn", "豐緣", 252, 386),
    ("sinnoh", "神奧", 387, 493), ("unova", "合眾", 494, 649), ("kalos", "卡洛斯", 650, 721),
    ("alola", "阿羅拉", 722, 809), ("galar", "伽勒爾", 810, 898), ("hisui", "洗翠", 899, 905),
    ("paldea", "帕底亞", 906, 1025),
]
REGION_ZH = {k: zh for k, zh, _, _ in REGIONS}
# 地區形態(form 片段)→ 地區;例:洗翠風速狗讓卡蒂狗家族也屬於「洗翠」
REGIONAL_FORMS = {"ALOLA": "alola", "GALARIAN": "galar", "HISUIAN": "hisui", "PALDEA": "paldea"}


def region_of_dex(dex):
    for k, _, lo, hi in REGIONS:
        if lo <= dex <= hi:
            return k
    return None

# ---------------------------------------------------------------- 策略
STRATEGIES = {
    "auto": "自動(依排名)",
    "keep_all": "全部保留",
    "clear": "全部清除(僅留保護項)",
    "min3": "保留 3★ 以上",
    "pve": "保留 PvE IV",
    "pvp": "保留 PvP IV",
    "pve_pvp": "保留 PvE + PvP IV",
    "custom": "保留自訂 IV",
}
# 策略 → 要保留的 IV 樣板(每個樣板會轉成一個「不符合此樣板」的子句)
STRATEGY_PATTERNS = {
    "clear": [], "min3": ["min3"], "pve": ["pve"], "pvp": ["pvp"],
    "pve_pvp": ["pve", "pvp"], "custom": ["custom"],
}

# ---------------------------------------------------------------- 搜尋關鍵字
# 繁中取自 PokeMiners 官方繁中文字檔 filter_key_*;英文同檔英文版
SEARCH_KW = {
    "zh": {
        "attack": "攻擊", "defense": "防禦", "hp": "HP",
        "shiny": "異色", "lucky": "亮晶晶", "legendary": "傳說的寶可夢", "mythical": "幻",
        "ultrabeast": "究極異獸", "costume": "特殊", "shadow": "暗影", "purified": "淨化",
        "background": "背卡", "dynamax": "極巨化", "gigantamax": "超極巨化",
        "xxl": "XXL", "xxs": "XXS", "hypertrained": "極限特訓", "traded": "交換",
        "evolvenew": "未登錄", "age": "日數",
    },
    "en": {
        "attack": "attack", "defense": "defense", "hp": "hp",
        "shiny": "shiny", "lucky": "lucky", "legendary": "legendary", "mythical": "mythical",
        "ultrabeast": "ultrabeast", "costume": "costume", "shadow": "shadow", "purified": "purified",
        "background": "background", "dynamax": "dynamax", "gigantamax": "gigantamax",
        "xxl": "xxl", "xxs": "xxs", "hypertrained": "hypertraining", "traded": "traded",
        "evolvenew": "evolvenew", "age": "age",
    },
}

# 保護項(清除碼中以 ! 排除):key → 介面說明
PROTECT_OPTIONS = {
    "shiny": "異色", "lucky": "亮晶晶", "legendary": "傳說", "mythical": "幻",
    "ultrabeast": "究極異獸", "hundo": "4★(百分)", "costume": "特殊(服裝/帽子)",
    "shadow": "暗影", "purified": "淨化", "background": "背卡", "dynamax": "極巨化",
    "gigantamax": "超極巨化", "xxl": "XXL", "xxs": "XXS", "hypertrained": "極限特訓",
    "traded": "交換來的", "evolvenew": "可進化出未登錄", "today": "今天抓的(日數0)",
}

DEFAULT_SETTINGS = {
    "lang": "zh",
    "pve_top": 10,          # 任一屬性榜名次 ≤ 此值 → PvE 主力
    "pvp_top": 50,          # 任一聯盟名次 ≤ 此值 → PvP 主力
    "pvp_leagues": ["great", "ultra", "master"],
    "pve_ignore_shadow": False,  # PvE 只有暗影版上榜時不算主力
    "pvp_ignore_shadow": False,  # PvP 只有暗影版上榜時不算主力(暗影本就受保護)
    "auto_protect_legend": True,  # 傳說/幻/究極異獸 自動 → 全部保留
    "auto_fallback": "clear",     # 非主力家族的自動策略
    "skip_unregistered": False,   # 未勾「開圖」的家族不出現在清除碼
    "patterns": {
        "pve": {"atk": [3, 4], "def": [3, 4], "hp": [3, 4]},
        "pvp": {"atk": [0, 1], "def": [3, 4], "hp": [3, 4]},
        "custom": {"atk": [4, 4], "def": [3, 4], "hp": [3, 4]},
    },
    "profiles": {
        "normal": {
            "name": "普通清除",
            "protect": ["shiny", "lucky", "legendary", "mythical", "ultrabeast", "hundo",
                        "costume", "shadow", "purified", "background", "dynamax",
                        "gigantamax", "xxl", "xxs", "hypertrained", "evolvenew", "today"],
        },
        "double": {
            "name": "糖果加倍清除",
            "protect": ["shiny", "lucky", "legendary", "mythical", "ultrabeast", "hundo",
                        "costume", "background", "gigantamax", "hypertrained"],
        },
    },
}

FAMILY_FIELDS = {  # 帳號狀態欄位 → 預設值
    "registered": False, "shiny": False, "lucky": False, "hundo": False,
    "mega": False, "strategy": "auto", "note": "",
}


# ---------------------------------------------------------------- 靜態資料
def _box_data():
    return loader._load("box.json")


def data_available():
    try:
        _box_data()
        return True
    except FileNotFoundError:
        return False


def families():
    """家族靜態資料(不含排名):名稱、屬性、標籤、實裝、異色、Mega 狀態。"""
    if "box_families" in loader._cache:
        return loader._cache["box_families"]
    bd = _box_data()
    sp = bd["species"]
    shiny_ov = loader.overrides()["shiny"]

    # 實裝:以本地 pokemon.json(含 overrides)為準,查不到才用 pvpoke
    rel, megas, form_regions = {}, {}, {}
    for m in loader.pokemon():
        if m["is_shadow"]:
            continue
        for seg in (m["form"] or "").split("_"):
            if seg in REGIONAL_FORMS:
                form_regions.setdefault(m["dex"], set()).add(REGIONAL_FORMS[seg])
        if m["is_mega"]:
            megas.setdefault(m["dex"], []).append(m)
        else:
            rel[m["dex"]] = rel.get(m["dex"], False) or bool(m["released"])

    out = []
    for f in bd["families"]:
        dexes = f["dex"]
        mem = [sp[str(d)] for d in dexes]
        types = []
        for s in mem:
            for t in s["types"]:
                if t not in types:
                    types.append(t)
        tags = sorted({t for s in mem for t in s["tags"]}, key=list(TAG_ZH).index)
        released = [rel.get(d, s["released"]) for d, s in zip(dexes, mem)]
        shiny = [bool(shiny_ov.get(str(d), s["shiny"])) for d, s in zip(dexes, mem)]
        fam_megas = [m for d in dexes for m in megas.get(d, [])]
        regs = {region_of_dex(d) for d in dexes} | {r for d in dexes for r in form_regions.get(d, ())}
        regions = [k for k, *_ in REGIONS if k in regs]  # 原生世代 + 地區形態
        if not fam_megas:
            mega = ""
        elif any(m["released"] for m in fam_megas):
            mega = "open"
        else:
            mega = "unreleased"
        out.append({
            "id": f["id"], "dex": dexes, "base_dex": dexes[0],
            "names": [s["zh"] for s in mem], "name_en": mem[0]["en"],
            "types": types, "tags": tags, "regions": regions,
            "released": "all" if all(released) else ("partial" if any(released) else "none"),
            "shiny": "all" if all(shiny) else ("partial" if any(shiny) else "none"),
            "mega": mega,
            "mega_names": [loader.zh_pokemon(m) + ("" if m["released"] else "(未開放)")
                           for m in fam_megas],
            "sprite": _sprite(dexes[-1]),
        })
    loader._cache["box_families"] = out
    return out


def _sprite(dex):
    m = next((m for m in loader.pokemon() if m["dex"] == dex and not m["form"]), None)
    if m is None:
        m = next((m for m in loader.pokemon() if m["dex"] == dex), None)
    return loader.sprite_url(m) if m else loader.sprite_url({"dex": dex})


def dex_to_family():
    return {d: f["id"] for f in families() for d in f["dex"]}


# ---------------------------------------------------------------- 排名
def pve_ranks(tables, ignore_shadow=False):
    """tables: {屬性: 排名 DataFrame}(rankings.build_ranking 結果)。

    回傳 {family_id: {屬性: (名次, 代表寶可夢名)}},每個屬性取家族內最佳名次。
    ignore_shadow:跳過暗影條目(名次仍為原榜名次,不重新編號)。
    """
    d2f = dex_to_family()
    out = {}
    for t, df in tables.items():
        if df is None or df.empty:
            continue
        for rank, dex, name, uid in zip(df["rank"], df["dex"], df["name"], df["uid"]):
            if ignore_shadow and uid.endswith("_SHADOW"):
                continue
            fid = d2f.get(int(dex))
            if fid is None:
                continue
            cur = out.setdefault(fid, {}).get(t)
            if cur is None or rank < cur[0]:
                out[fid][t] = (int(rank), name)
    return out


def pvp_ranks(ignore_shadow=False):
    """{family_id: {league: (名次, 代表寶可夢名)}}。"""
    d2f = dex_to_family()
    out = {}
    for league, rows in _box_data()["pvp"].items():
        for i, (dex, label, is_shadow) in enumerate(rows, start=1):
            if ignore_shadow and is_shadow:
                continue
            fid = d2f.get(dex)
            if fid is None:
                continue
            fam = out.setdefault(fid, {})
            if league not in fam:
                fam[league] = (i, label)
    return out


# ---------------------------------------------------------------- 狀態檔
def load_state():
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        data = {}
    return normalize_state(data)


def normalize_state(data):
    """補齊預設值;未知 key 忽略。匯入外部 JSON 時也用這個。"""
    settings = copy.deepcopy(DEFAULT_SETTINGS)
    for k, v in (data.get("settings") or {}).items():
        if k in ("patterns", "profiles") and isinstance(v, dict):
            for pk, pv in v.items():
                if isinstance(pv, dict):
                    settings[k].setdefault(pk, {}).update(pv)
        elif k in settings:
            settings[k] = v
    fams = {}
    for fid, st in (data.get("families") or {}).items():
        if isinstance(st, dict):
            e = {k: st.get(k, dv) for k, dv in FAMILY_FIELDS.items()}
            if e["strategy"] not in STRATEGIES:
                e["strategy"] = "auto"
            fams[fid] = e
    return {"settings": settings, "families": fams}


def save_state(state):
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_PATH)


def family_state(state, fid):
    return {**FAMILY_FIELDS, **state["families"].get(fid, {})}


def set_family_field(state, fid, field, value):
    e = family_state(state, fid)
    e[field] = value
    if e == FAMILY_FIELDS:  # 全為預設 → 不存,保持檔案精簡
        state["families"].pop(fid, None)
    else:
        state["families"][fid] = e


# ---------------------------------------------------------------- 策略解析
def is_pve_main(fid, pve, settings):
    r = pve.get(fid, {})
    return any(rank <= settings["pve_top"] for rank, _ in r.values())


def is_pvp_main(fid, pvp, settings):
    r = pvp.get(fid, {})
    return any(r[lg][0] <= settings["pvp_top"] for lg in settings["pvp_leagues"] if lg in r)


def resolve_strategy(fam, fstate, pve, pvp, settings):
    """回傳實際策略 key(auto 已展開)。"""
    s = fstate["strategy"]
    if s != "auto":
        return s
    if settings["auto_protect_legend"] and any(t in PROTECTED_TAGS for t in fam["tags"]):
        return "keep_all"
    a, b = is_pve_main(fam["id"], pve, settings), is_pvp_main(fam["id"], pvp, settings)
    if a and b:
        return "pve_pvp"
    if a:
        return "pve"
    if b:
        return "pvp"
    return settings["auto_fallback"]


# ---------------------------------------------------------------- 搜尋碼
def dex_ranges(dexes):
    """[4,5,6,10] → '4-6,10'。"""
    ds = sorted(set(dexes))
    parts, i = [], 0
    while i < len(ds):
        j = i
        while j + 1 < len(ds) and ds[j + 1] == ds[j] + 1:
            j += 1
        parts.append(str(ds[i]) if i == j else f"{ds[i]}-{ds[j]}")
        i = j + 1
    return ",".join(parts)


def _bar_range(lo, hi, word):
    return f"{lo}{word}" if lo == hi else f"{lo}-{hi}{word}"


def pattern_positive(p, kw):
    """IV 樣板 → 「符合」子句串(以 & 連接),全範圍的項目省略。"""
    terms = []
    for stat, word in (("atk", kw["attack"]), ("def", kw["defense"]), ("hp", kw["hp"])):
        lo, hi = p[stat]
        if (lo, hi) != (0, 4):
            terms.append(_bar_range(lo, hi, word))
    return "&".join(terms)


def pattern_complement(p, kw):
    """IV 樣板 → 「不符合」的單一 OR 子句;樣板涵蓋全部 IV 時回傳 None(=全保留)。"""
    terms = []
    for stat, word in (("atk", kw["attack"]), ("def", kw["defense"]), ("hp", kw["hp"])):
        lo, hi = p[stat]
        if lo > 0:
            terms.append(_bar_range(0, lo - 1, word))
        if hi < 4:
            terms.append(_bar_range(hi + 1, 4, word))
    return ",".join(terms) if terms else None


def strategy_clauses(strategy, settings, kw):
    """策略 → AND 子句列表;None 表示此策略等同全部保留(不產生清除碼)。"""
    if strategy == "keep_all":
        return None
    clauses = []
    for pk in STRATEGY_PATTERNS[strategy]:
        if pk == "min3":
            clauses.append("0*,1*,2*")
            continue
        c = pattern_complement(settings["patterns"][pk], kw)
        if c is None:
            return None
        clauses.append(c)
    return clauses


def protect_terms(protect, kw):
    out = []
    for p in protect:
        if p == "hundo":
            out.append("!4*")
        elif p == "today":
            out.append(f"!{kw['age']}0")
        elif p in kw:
            out.append(f"!{kw[p]}")
    return out


def cleanup_codes(fams, resolved, state, profile):
    """產出單一 profile 的清除碼:[(策略 key, 家族數, 搜尋碼)]。

    fams:要考慮的家族(已過濾未實裝等);resolved:{family_id: 策略 key}。
    """
    settings = state["settings"]
    kw = SEARCH_KW[settings["lang"]]
    protect = profile["protect"]
    groups = {}
    for f in fams:
        fs = family_state(state, f["id"])
        if settings["skip_unregistered"] and not fs["registered"]:
            continue
        # 保護標籤的家族整族受保護 → 不必列入(縮短搜尋碼)
        if any(t in protect for t in f["tags"] if t in PROTECTED_TAGS):
            continue
        groups.setdefault(resolved[f["id"]], []).append(f)

    out = []
    for skey in STRATEGIES:
        members = groups.get(skey)
        if not members:
            continue
        clauses = strategy_clauses(skey, settings, kw)
        if clauses is None:
            continue
        dexes = [d for f in members for d in f["dex"]]
        parts = [dex_ranges(dexes)] + clauses + protect_terms(protect, kw)
        out.append((skey, len(members), "&".join(parts)))
    return out
