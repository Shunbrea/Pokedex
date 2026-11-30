"""build_box_data.py — 產出「寶可夢盒整理」頁所需的家族/標籤/PvP/異色快照 data/box.json。

資料來源:
  - pvpoke/pvpoke gamemaster(進化家族、傳說/幻/究極異獸/御三家/地區限定/不可交換標籤、released)
  - pvpoke/pvpoke 排名(超級聯盟 1500 / 高級聯盟 2500 / 大師聯盟 10000,overall)
  - pogoapi.net shiny_pokemon.json(異色是否已開放;可能落後最新活動,可用 overrides.json 的 "shiny" 修正)
  - PokeMiners 繁中文字檔(種族繁中名)

用法:
    python scripts/build_box_data.py
    python scripts/build_box_data.py --local 目錄   # 目錄內需有下列檔名(離線用)

產出 data/box.json:
    species  {dex: {zh, en, types, released, shiny, tags}}
    families [{id, dex: [依進化順序]}]
    pvp      {great|ultra|master: [[dex, 標籤名, is_shadow], ...]}  (索引+1 = 名次)
"""

import argparse
import json
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_data import DATA_DIR, ZH_REPO, fetch  # noqa: E402

PVPOKE = "pvpoke/pvpoke"
SRC = {
    "gm": ((PVPOKE, "master", "src/data/gamemaster/pokemon.json"), "pvp_pokemon.json"),
    "great": ((PVPOKE, "master", "src/data/rankings/all/overall/rankings-1500.json"), "rankings-1500.json"),
    "ultra": ((PVPOKE, "master", "src/data/rankings/all/overall/rankings-2500.json"), "rankings-2500.json"),
    "master": ((PVPOKE, "master", "src/data/rankings/all/overall/rankings-10000.json"), "rankings-10000.json"),
}
SHINY_URL = "https://pogoapi.net/api/v1/shiny_pokemon.json"
SHINY_FILE = "shiny_pokemon.json"
ZH_FILE = "i18n_chinesetraditional.json"

# 家族標籤(pvpoke tag → 保留);其餘 tag(shadow/mega/alolan…)屬形態層級,不列為家族標籤
FAMILY_TAGS = ["legendary", "mythical", "ultrabeast", "starter", "regional", "untradeable"]

# pvpoke speciesName 括號形態 → 繁中前綴
FORM_ZH = {
    "Shadow": "暗影", "Alolan": "阿羅拉", "Galarian": "伽勒爾", "Hisuian": "洗翠",
    "Paldean": "帕底亞", "Mega": "超級", "Mega X": "超級X", "Mega Y": "超級Y",
    "Primal": "原始", "Origin": "起源", "Altered": "別種", "Therian": "靈獸",
    "Incarnate": "化身", "Armored": "盔甲", "Attack": "攻擊", "Defense": "防禦",
    "Speed": "速度", "Crowned Sword": "劍之王", "Crowned Shield": "盾之王",
    "White": "白", "Black": "黑", "Ice Rider": "冰騎", "Shadow Rider": "黑馬",
    "Dusk Mane": "黃昏之鬃", "Dawn Wings": "拂曉之翼",
}


def _load(local_dir, src, fname):
    if local_dir:
        with open(os.path.join(local_dir, fname), encoding="utf-8") as f:
            return json.load(f)
    return fetch(*src)


def _load_shiny(local_dir):
    if local_dir:
        with open(os.path.join(local_dir, SHINY_FILE), encoding="utf-8") as f:
            return json.load(f)
    import requests
    r = requests.get(SHINY_URL, timeout=90)
    r.raise_for_status()
    return r.json()


def _zh_names(local_dir):
    raw = (_load(local_dir, ZH_REPO, ZH_FILE))["data"]
    kv = {raw[i]: raw[i + 1] for i in range(0, len(raw) - 1, 2)}
    out = {}
    for k, v in kv.items():
        m = re.fullmatch(r"pokemon_name_(\d{4})", k)
        if m:
            out[int(m.group(1))] = v
    return out


def _label_zh(species_name, zh_base):
    """'Marowak (Alolan) (Shadow)' → '暗影阿羅拉嘎啦嘎啦'(未知形態保留英文)。"""
    forms = re.findall(r"\(([^)]+)\)", species_name)
    shadow = "暗影" if "Shadow" in forms else ""
    rest = [FORM_ZH.get(f, f) for f in forms if f != "Shadow"]
    return shadow + "".join(rest) + zh_base


def build(local_dir=None):
    print("下載 pvpoke gamemaster / 排名 …")
    gm = _load(local_dir, *SRC["gm"])
    print("下載異色清單(pogoapi)…")
    shiny = _load_shiny(local_dir)
    print("下載繁中名稱 …")
    zh = _zh_names(local_dir)

    # --- species:每個 dex 以「非暗影、非超級」的第一個條目為代表 ---
    by_id = {e["speciesId"]: e for e in gm}  # 先建完整索引(幼年形態 dex 較大,如皮丘)
    species, parent_of = {}, {}
    for e in gm:
        dex = e["dex"]
        tags = e.get("tags", [])
        if "shadow" in tags or "mega" in tags:
            continue
        fam = e.get("family") or {}
        if fam.get("parent"):
            parent_of.setdefault(dex, by_id.get(fam["parent"], {}).get("dex"))
        if dex in species:
            # 同 dex 其他形態:合併家族標籤與 released
            sp = species[dex]
            sp["tags"] = sorted(set(sp["tags"]) | {t for t in tags if t in FAMILY_TAGS})
            sp["released"] = sp["released"] or bool(e.get("released"))
            continue
        species[dex] = {
            "zh": zh.get(dex) or re.sub(r"\s*\(.*\)", "", e["speciesName"]),
            "en": re.sub(r"\s*\(.*\)", "", e["speciesName"]),
            "types": [t.upper() for t in e["types"] if t != "none"],
            "released": bool(e.get("released")),
            "shiny": str(dex) in shiny,
            "tags": sorted(t for t in tags if t in FAMILY_TAGS),
        }

    # --- 家族:同 family id 或同 dex 者聯集(糖果共用的單位;區域形態併入同一家族)---
    uf = {}

    def find(x):
        while uf.setdefault(x, x) != x:
            uf[x] = uf[uf[x]]
            x = uf[x]
        return x

    def union(a, b):
        uf[find(a)] = find(b)

    fam_name = {}
    for e in gm:
        node = ("dex", e["dex"])
        fid = (e.get("family") or {}).get("id")
        if fid:
            union(node, ("fam", fid))
            fam_name.setdefault(e["dex"], fid)
    groups = defaultdict(list)
    for dex in species:
        groups[find(("dex", dex))].append(dex)

    def depth(dex, seen=()):
        p = parent_of.get(dex)
        if p is None or p in seen or p == dex:
            return 0
        return 1 + depth(p, seen + (dex,))

    families = []
    for dexes in groups.values():
        dexes.sort(key=lambda d: (depth(d), d))
        base = dexes[0]
        fid = fam_name.get(base) or f"DEX_{base}"
        families.append({"id": fid, "dex": dexes})
    families.sort(key=lambda f: f["dex"][0])
    # family id 去重(極少數聯集後 id 相同)
    seen = set()
    for f in families:
        if f["id"] in seen:
            f["id"] = f"{f['id']}_{f['dex'][0]}"
        seen.add(f["id"])

    # --- PvP 排名 ---
    pvp = {}
    for league in ("great", "ultra", "master"):
        ranks = _load(local_dir, *SRC[league])
        rows = []
        for r in ranks:
            e = by_id.get(r["speciesId"])
            if not e:
                continue
            dex = e["dex"]
            base_zh = species.get(dex, {}).get("zh", e["speciesName"])
            rows.append([dex, _label_zh(e["speciesName"], base_zh), "shadow" in e.get("tags", [])])
        pvp[league] = rows
        print(f"  {league}: {len(rows)} 筆")

    return {
        "built_at": datetime.now(timezone.utc).isoformat(),
        "species": {str(k): v for k, v in sorted(species.items())},
        "families": families,
        "pvp": pvp,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--local", help="本地來源目錄(離線用)")
    args = ap.parse_args()
    out = build(args.local)
    path = os.path.join(DATA_DIR, "box.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"家族 {len(out['families'])}、種族 {len(out['species'])} → {path}"
          f"({os.path.getsize(path) // 1024} KB)")


if __name__ == "__main__":
    main()
