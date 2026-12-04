"""寶可夢盒整理頁:以家族為列的總表 + 帳號狀態登錄 + 處理策略 + 清理搜尋碼。

- 家族總表:屬性/標籤/實裝/異色/Mega/PvE 排名(依側邊欄設定即時計算)/PvP 排名(pvpoke)
- 可編輯欄:開圖、異色、亮晶晶、百分、Mega 解鎖、處理方式、備註 → 存 user_data/box_state.json
- 清理搜尋碼:每個「清除設定檔」× 每種策略各一串(GO 搜尋無法表達跨家族不同條件)
"""

import hashlib
import json

import pandas as pd
import streamlit as st

import auth_gate

from i18n import type_zh
from pokecalc import box
from pokecalc.typechart import TYPES
import ui_common

st.set_page_config(page_title="寶可夢盒整理", page_icon="🧹", layout="wide")
auth_gate.require_login()  # 必須緊接 set_page_config:未登入不執行任何頁面內容
st.title("🧹 寶可夢盒整理")

if not ui_common.data_available() or not box.data_available():
    st.error("找不到 data/box.json,請先執行:`python scripts/build_box_data.py`")
    st.stop()

ui_common.render_sidebar()
s = ui_common.build_settings()

# ---------------------------------------------------------------- 狀態
# 每次 rerun 都從檔案重讀:多個分頁/裝置同時編輯時不會拿記憶體舊副本整份覆蓋彼此。
# 家族欄位的編輯一律走 _update_families(讀檔 → 只改指定欄位 → 寫回)。
st.session_state.setdefault("box_ver", 0)
state = box.load_state()
cfg = state["settings"]


def _persist():
    """存規則設定:以最新檔案的家族狀態為底,只寫入本頁的 settings。"""
    fresh = box.load_state()
    fresh["settings"] = cfg
    box.save_state(fresh)


def _update_families(changes):
    """changes: [(family_id, 欄位, 值)];讀最新檔案後套用並寫回。"""
    fresh = box.load_state()
    for fid, field, val in changes:
        box.set_family_field(fresh, fid, field, val)
    box.save_state(fresh)


def _bump():
    """外部(批次/匯入)改了家族狀態 → 換 editor key,丟棄其殘留的編輯 delta。"""
    st.session_state["box_ver"] = st.session_state.get("box_ver", 0) + 1


# ---------------------------------------------------------------- 排名
fams = box.families()
pve_tables = {t: ui_common.ranking_for(s, t) for t in TYPES}
S_LABEL = box.STRATEGIES
S_KEY = {v: k for k, v in S_LABEL.items()}
REL_ZH = {"all": "✅", "partial": "部分", "none": "❌"}
SHINY_ZH = {"all": "✨", "partial": "✨部分", "none": ""}
MEGA_ZH = {"open": "✅ 已開放", "unreleased": "⏳ 未開放", "": ""}
LG_SHORT = {"great": "超", "ultra": "高", "master": "大"}

# 可編輯欄 → 狀態欄位
EDIT_COLS = {"開圖": "registered", "異色✓": "shiny", "亮晶晶": "lucky", "百分": "hundo",
             "Mega✓": "mega", "處理方式": "strategy", "備註": "note"}


def family_row(f):
    fs = box.family_state(state, f["id"])
    pr = sorted(pve.get(f["id"], {}).items(), key=lambda kv: kv[1][0])
    vr = pvp.get(f["id"], {})
    rep = []
    if pr:
        rep.append(f"PvE:{pr[0][1][1]}")
    if vr:
        lg, (rk, nm) = min(vr.items(), key=lambda kv: kv[1][0])
        rep.append(f"PvP:{nm}({LG_SHORT[lg]})")
    return {
        "圖": f["sprite"],
        "#": f["base_dex"],
        "家族": " → ".join(f["names"]),
        "屬性": [type_zh(t) for t in f["types"]],
        "標籤": [box.TAG_ZH[t] for t in f["tags"]],
        "地區": [box.REGION_ZH[r] for r in f["regions"]],
        "實裝": REL_ZH[f["released"]],
        "異色": SHINY_ZH[f["shiny"]],
        "Mega": MEGA_ZH[f["mega"]],
        "PvE": " · ".join(f"{type_zh(t)}{r}" for t, (r, _) in pr[:3]),
        "PvE#": pr[0][1][0] if pr else None,
        "超級": vr.get("great", (None,))[0],
        "高級": vr.get("ultra", (None,))[0],
        "大師": vr.get("master", (None,))[0],
        "開圖": fs["registered"],
        "異色✓": fs["shiny"],
        "亮晶晶": fs["lucky"],
        "百分": fs["hundo"],
        "Mega✓": fs["mega"] if f["mega"] == "open" else None,  # 無已開放 Mega → 留空
        "處理方式": S_LABEL[fs["strategy"]],
        "→ 實際": S_LABEL[resolved[f["id"]]] if fs["strategy"] == "auto" else "",
        "備註": fs["note"],
        "代表形態": " / ".join(rep),
    }


# 欄位順序:識別(釘選) → 處理/帳號狀態(可編輯) → 參考資訊
COL_ORDER = ["圖", "#", "家族", "處理方式", "→ 實際", "開圖", "異色✓", "亮晶晶", "百分", "Mega✓",
             "PvE", "PvE#", "超級", "高級", "大師", "屬性", "標籤", "地區", "實裝", "異色", "Mega",
             "代表形態", "備註"]

tab_table, tab_rules, tab_codes, tab_account = st.tabs(
    ["📋 家族總表", "⚙️ 處理規則", "🔍 清理搜尋碼", "💾 帳號資料"])

# ================================================================ 處理規則
# 先執行規則分頁(widgets 寫回 cfg),後面的分頁才拿得到最新設定;
# 分頁的「顯示順序」由 st.tabs 決定,與程式執行順序無關。
# 規則 widgets 一律以 key 綁 session_state(前綴 bxr_),初值取自存檔。


def _w(key, default):
    k = "bxr_" + key
    if k not in st.session_state:
        st.session_state[k] = default
    return k


with tab_rules:
    st.caption("規則變更會即時影響「→ 實際」欄與清理搜尋碼,並自動存檔。")

    c1, c2, c3 = st.columns(3)
    with c1:
        st.markdown("**自動策略判定**")
        cfg["pve_top"] = st.number_input(
            "PvE 主力:任一屬性榜名次 ≤", 1, 200, key=_w("pve_top", cfg["pve_top"]),
            help="家族內任一成員(含 Mega/暗影)在任一屬性攻擊手榜的名次;依側邊欄設定計算")
        cfg["pvp_top"] = st.number_input(
            "PvP 主力:任一聯盟名次 ≤", 1, 1000, key=_w("pvp_top", cfg["pvp_top"]),
            help="pvpoke overall 排名;家族內任一成員")
        cfg["pvp_leagues"] = st.multiselect(
            "PvP 參考聯盟", list(box.LEAGUES), key=_w("pvp_leagues", cfg["pvp_leagues"]),
            format_func=lambda k: box.LEAGUES[k] + "聯盟")
        cfg["pve_ignore_shadow"] = st.checkbox(
            "PvE 忽略暗影版排名", key=_w("pve_ignore_shadow", cfg["pve_ignore_shadow"]),
            help="只有暗影版上榜時不算 PvE 主力;表格的 PvE 排名也改看非暗影成員(名次沿用原榜)")
        cfg["pvp_ignore_shadow"] = st.checkbox(
            "PvP 忽略暗影版排名", key=_w("pvp_ignore_shadow", cfg["pvp_ignore_shadow"]),
            help="只有暗影版上榜時不算 PvP 主力(暗影本身通常已被保護)")
    with c2:
        st.markdown("**自動策略的其他情況**")
        cfg["auto_protect_legend"] = st.checkbox(
            "傳說/幻/究極異獸 → 全部保留", key=_w("auto_protect_legend", cfg["auto_protect_legend"]))
        fb_opts = [k for k in S_LABEL if k != "auto"]
        cfg["auto_fallback"] = st.selectbox(
            "非主力家族 →", fb_opts, key=_w("auto_fallback", cfg["auto_fallback"]),
            format_func=S_LABEL.get)
        cfg["skip_unregistered"] = st.checkbox(
            "未勾「開圖」的家族不列入清除碼", key=_w("skip_unregistered", cfg["skip_unregistered"]),
            help="開圖狀態填完後再開,避免誤清還沒登錄的進化型")
    with c3:
        st.markdown("**搜尋碼語言**")
        cfg["lang"] = st.radio("遊戲語言", ["zh", "en"], key=_w("lang", cfg["lang"]),
                               format_func={"zh": "繁體中文", "en": "English"}.get,
                               horizontal=True,
                               help="關鍵字需與遊戲語言一致;圖鑑編號在各語言通用")

    st.divider()
    st.markdown("**IV 保留樣板**(評價星條 0–4 格:0=0、1=1–5、2=6–10、3=11–14、4=15)")
    pnames = {"pve": "PvE 主力", "pvp": "PvP 候選", "custom": "自訂"}
    kw = box.SEARCH_KW[cfg["lang"]]
    for col, (pk, pn) in zip(st.columns(3), pnames.items()):
        with col:
            st.markdown(f"*{pn}*")
            p = cfg["patterns"][pk]
            for stat, lab in (("atk", "攻擊"), ("def", "防禦"), ("hp", "HP")):
                v = st.slider(f"{pn}・{lab}", 0, 4, step=1,
                              key=_w(f"pat_{pk}_{stat}", tuple(p[stat])))
                lo, hi = v if isinstance(v, (tuple, list)) else (v, v)
                p[stat] = [int(lo), int(hi)]
            st.caption("符合即保留:`" + (box.pattern_positive(p, kw) or "全部") + "`")

    st.divider()
    st.markdown("**清除設定檔的保護項**(搜尋碼中以 `!` 排除,永遠不會被選到)")
    for pk, prof in cfg["profiles"].items():
        prof["protect"] = st.multiselect(
            prof["name"], list(box.PROTECT_OPTIONS), key=_w(f"prof_{pk}", prof["protect"]),
            format_func=box.PROTECT_OPTIONS.get)
    st.caption("預設「糖果加倍清除」放寬了暗影、淨化、極巨化、XXL/XXS、可進化未登錄、今天抓的,"
               "適合傳送糖果加倍活動時大量清。可依習慣調整。")

# 規則變更 → 存檔;策略一律以最新規則重算(很便宜)
_snap = json.dumps(cfg, sort_keys=True)
if st.session_state.get("box_cfg_snapshot") not in (None, _snap):
    _persist()
st.session_state["box_cfg_snapshot"] = _snap
pve = box.pve_ranks(pve_tables, cfg["pve_ignore_shadow"])
pvp = box.pvp_ranks(cfg["pvp_ignore_shadow"])
resolved = {f["id"]: box.resolve_strategy(f, box.family_state(state, f["id"]), pve, pvp, cfg)
            for f in fams}

# ================================================================ 家族總表
with tab_table:
    st.caption("每列一個家族(共用糖果的單位,區域形態併入)。PvE 排名依側邊欄設定即時計算;"
               "PvP 為 pvpoke overall 名次。勾選欄與處理方式會自動存檔"
               "(「處理方式」雙擊儲存格即可下拉修改)。")
    if st.session_state.pop("bx_mega_rejected", None):
        st.toast("此家族沒有已開放的 Mega,無法勾選 Mega✓", icon="⚠️")
    f1, f2, f3, f4 = st.columns([2, 2, 2, 2])
    q = f1.text_input("搜尋(中/英名)", key="bx_q").strip().lower()
    ftypes = f2.multiselect("屬性", TYPES, format_func=type_zh, key="bx_types")
    tag_opts = list(box.TAG_ZH) + ["mega"]
    ftags = f3.multiselect("標籤", tag_opts, key="bx_tags",
                           format_func=lambda k: box.TAG_ZH.get(k, "可超級進化"))
    VIEWS = {
        "all": "全部", "pve": "PvE 主力", "pvp": "PvP 主力", "unreg": "未開圖",
        "noshiny": "異色已開放但未入手", "nomega": "Mega 已開放但未解鎖", "note": "有備註",
    }
    view = f4.selectbox("檢視", list(VIEWS), format_func=VIEWS.get, key="bx_view")
    g1, g2, g3 = st.columns([2, 3, 3])
    only_rel = g1.checkbox("只顯示已實裝", True, key="bx_only_rel")
    fregions = g2.multiselect("世代/地區", [r[0] for r in box.REGIONS], key="bx_regions",
                              format_func=box.REGION_ZH.get,
                              help="家族任一成員的原生地區,或擁有該地區形態(如洗翠風速狗)")
    fstrat = g3.multiselect("實際處理方式", [k for k in S_LABEL if k != "auto"],
                            format_func=S_LABEL.get, key="bx_fstrat")

    def keep(f):
        fs = box.family_state(state, f["id"])
        if only_rel and f["released"] == "none":
            return False
        if q and not any(q in n.lower() for n in f["names"]) and q not in f["name_en"].lower():
            return False
        if ftypes and not any(t in f["types"] for t in ftypes):
            return False
        if fregions and not any(r in f["regions"] for r in fregions):
            return False
        if ftags and not all((t == "mega" and f["mega"]) or t in f["tags"] for t in ftags):
            return False
        if fstrat and resolved[f["id"]] not in fstrat:
            return False
        return {
            "all": True,
            "pve": box.is_pve_main(f["id"], pve, cfg),
            "pvp": box.is_pvp_main(f["id"], pvp, cfg),
            "unreg": not fs["registered"],
            "noshiny": f["shiny"] != "none" and not fs["shiny"],
            "nomega": f["mega"] == "open" and not fs["mega"],
            "note": bool(fs["note"]),
        }[view]

    # 表格快照:只有篩選/規則/側邊欄設定/批次操作(box_ver)改變時才重建。
    # 在表格內勾選時沿用同一份 DataFrame —— 資料一變 Streamlit 會重掛表格、捲動歸零;
    # 勾選值由 editor 自己的編輯 delta 顯示,並已在 on_change 存檔。
    view_sig = repr((q, ftypes, ftags, view, only_rel, fregions, fstrat,
                     st.session_state.get("box_ver", 0), _snap,
                     tuple(sorted(s.__dict__.items()))))
    snap = st.session_state.get("bx_table_snap")
    if snap is None or snap[0] != view_sig:
        _shown = [f for f in fams if keep(f)]
        _df = pd.DataFrame([family_row(f) for f in _shown])
        if not _df.empty:
            for c in ("PvE#", "超級", "高級", "大師"):  # 空值顯示空白而非 None
                _df[c] = pd.to_numeric(_df[c]).astype("Int64")
            _df = _df[COL_ORDER]
        snap = (view_sig, _shown, _df)
        st.session_state["bx_table_snap"] = snap
    _, shown, df = snap
    ids = [f["id"] for f in shown]

    with st.expander(f"批次操作(目前篩選 {len(shown)} 個家族)"):
        b1, b2, b3, b4 = st.columns([3, 1, 1, 1])
        bs = b1.selectbox("處理方式", list(S_LABEL), format_func=S_LABEL.get, key="bx_bulk_s")
        if b2.button("套用處理方式", disabled=not shown):
            _update_families([(fid, "strategy", bs) for fid in ids])
            _bump(); st.rerun()
        if b3.button("全部標記開圖", disabled=not shown):
            _update_families([(fid, "registered", True) for fid in ids])
            _bump(); st.rerun()
        if b4.button("全部取消開圖", disabled=not shown):
            _update_families([(fid, "registered", False) for fid in ids])
            _bump(); st.rerun()

    if df.empty:
        st.info("沒有符合條件的家族。")
    else:
        mega_open = {f["id"]: f["mega"] == "open" for f in shown}

        def _on_edit(key, row_ids):
            # edited_rows 是此 editor 累積的全部編輯;只寫入與上次不同的儲存格,
            # 避免把其他分頁之後的修改用舊值蓋回去
            seen = st.session_state.setdefault(key + "_applied", {})
            rejected, updates = False, []
            for pos, changes in st.session_state[key]["edited_rows"].items():
                fid = row_ids[int(pos)]
                for col, val in changes.items():
                    if seen.get((pos, col), object()) == val:
                        continue
                    seen[(pos, col)] = val
                    field = EDIT_COLS.get(col)
                    if field == "mega" and not mega_open[fid]:
                        rejected = True  # 沒有已開放 Mega 的家族不能勾
                        continue
                    if field == "strategy":
                        val = S_KEY.get(val, "auto")
                    elif field == "note":
                        val = val or ""
                    if field:
                        updates.append((fid, field, val))
            if updates:
                _update_families(updates)
            if rejected:  # 換新 editor 讓被拒絕的勾選退回
                st.session_state["bx_mega_rejected"] = True
                _bump()

        # key 綁定「顯示的家族集合」:篩選改變時換新 editor,避免舊 delta 套到錯的列
        sig = hashlib.md5("|".join(ids).encode()).hexdigest()[:10]
        ekey = f"bx_ed_{st.session_state.get('box_ver', 0)}_{sig}"
        cc = st.column_config
        st.data_editor(
            df, key=ekey, on_change=_on_edit, args=(ekey, ids),
            hide_index=True, width="stretch", height=640,
            disabled=[c for c in df.columns if c not in EDIT_COLS],
            column_config={
                "圖": cc.ImageColumn("圖", width="small", pinned=True),
                "#": cc.NumberColumn("#", format="%d", width="small", pinned=True),
                "家族": cc.TextColumn("家族", width="medium", pinned=True),
                "屬性": cc.ListColumn("屬性"),
                "標籤": cc.ListColumn("標籤"),
                "地區": cc.ListColumn("地區", help="原生世代地區 + 地區形態"),
                "實裝": cc.TextColumn("實裝", width="small"),
                "異色": cc.TextColumn("異色", width="small", help="異色是否已在遊戲開放"),
                "Mega": cc.TextColumn("Mega", help="家族內是否有超級/原始進化,以及是否已開放"),
                "PvE": cc.TextColumn("PvE 排名", help="家族最佳成員的屬性攻擊手榜名次(前 3 個屬性)"),
                "PvE#": cc.NumberColumn("PvE 最佳", format="%d", width="small"),
                "超級": cc.NumberColumn("超級", format="%d", width="small", help="超級聯盟名次"),
                "高級": cc.NumberColumn("高級", format="%d", width="small", help="高級聯盟名次"),
                "大師": cc.NumberColumn("大師", format="%d", width="small", help="大師聯盟名次"),
                "開圖": cc.CheckboxColumn("開圖", help="全家族已登錄圖鑑"),
                "異色✓": cc.CheckboxColumn("異色✓", help="已擁有/登錄異色"),
                "亮晶晶": cc.CheckboxColumn("亮晶晶"),
                "百分": cc.CheckboxColumn("百分", help="已有 4★"),
                "Mega✓": cc.CheckboxColumn("Mega✓", help="已超級進化過(解鎖);僅限 Mega 已開放的家族"),
                "處理方式": cc.SelectboxColumn("處理方式", options=list(S_LABEL.values()),
                                           required=True, width="medium"),
                "→ 實際": cc.TextColumn("→ 實際", help="「自動」解析後的策略"),
                "備註": cc.TextColumn("備註", width="medium"),
                "代表形態": cc.TextColumn("代表形態", width="medium"),
            },
        )

# ================================================================ 清理搜尋碼
with tab_codes:
    scope = [f for f in fams if f["released"] != "none"]
    counts = {}
    for f in scope:
        counts[resolved[f["id"]]] = counts.get(resolved[f["id"]], 0) + 1
    st.markdown("**處理方式分布**(已實裝家族):" + " · ".join(
        f"{S_LABEL[k]} {counts[k]}" for k in S_LABEL if k in counts))
    st.info(
        "Pokémon GO 搜尋只能「整串同一組條件」,所以**每種處理方式各一串**,請逐串貼上 → 全選 → 傳送。\n\n"
        "- 用圖鑑編號選家族(各語言通用,會含該編號的所有形態)\n"
        "- 設為「我的最愛」或夥伴的寶可夢遊戲本身就無法傳送,不必另外排除\n"
        "- 傳送前請快速掃一眼結果;搜尋碼不會區分招式(如傳承招),有重要招式的請先設最愛")

    for pk, prof in cfg["profiles"].items():
        st.subheader(prof["name"])
        codes = box.cleanup_codes(scope, resolved, state, prof)
        if not codes:
            st.caption("沒有需要清除的家族(全部為「全部保留」或已被保護)。")
        for skey, n, code in codes:
            st.markdown(f"**{S_LABEL[skey]}** — {n} 個家族・{len(code)} 字")
            st.code(code, language=None, wrap_lines=True)

    st.divider()
    st.subheader("其他實用搜尋")
    kw = box.SEARCH_KW[cfg["lang"]]

    def _code(title, dexes, extra, note=""):
        if not dexes:
            return
        st.markdown(f"**{title}**" + (f" — {note}" if note else ""))
        st.code("&".join([box.dex_ranges(dexes)] + [e for e in extra if e]),
                language=None, wrap_lines=True)

    pve_f = [d for f in scope if resolved[f["id"]] in ("pve", "pve_pvp") for d in f["dex"]]
    pvp_f = [d for f in scope if resolved[f["id"]] in ("pvp", "pve_pvp") for d in f["dex"]]
    _code("PvE 主力檢視", pve_f, [box.pattern_positive(cfg["patterns"]["pve"], kw)],
          "主力家族中符合 PvE 樣板者,可確認要培育誰")
    _code("PvP 候選檢視", pvp_f, [box.pattern_positive(cfg["patterns"]["pvp"], kw)],
          "主力家族中符合 PvP 樣板者")
    unreg = [d for f in scope if not box.family_state(state, f["id"])["registered"] for d in f["dex"]]
    _code("未開圖家族", unreg, [], "看看盒裡有沒有可以進化開圖的")
    st.markdown(f"**可進化出未登錄圖鑑** — 遊戲內建關鍵字")
    st.code(kw["evolvenew"], language=None)

# ================================================================ 帳號資料
with tab_account:
    rel_f = [f for f in fams if f["released"] != "none"]
    fs_all = {f["id"]: box.family_state(state, f["id"]) for f in rel_f}
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("開圖家族", f"{sum(v['registered'] for v in fs_all.values())} / {len(rel_f)}")
    sh_av = [f for f in rel_f if f["shiny"] != "none"]
    m2.metric("異色入手", f"{sum(fs_all[f['id']]['shiny'] for f in sh_av)} / {len(sh_av)}")
    m3.metric("亮晶晶", f"{sum(v['lucky'] for v in fs_all.values())} / {len(rel_f)}")
    mg_av = [f for f in rel_f if f["mega"] == "open"]
    m4.metric("Mega 解鎖", f"{sum(fs_all[f['id']]['mega'] for f in mg_av)} / {len(mg_av)}")

    st.caption(f"資料存於 `{box.STATE_PATH}`。可匯出備份或在其他電腦匯入。")
    st.download_button("⬇️ 匯出帳號資料(JSON)",
                       json.dumps(state, ensure_ascii=False, indent=1).encode("utf-8"),
                       file_name="box_state.json", mime="application/json")
    up = st.file_uploader("⬆️ 匯入帳號資料(會覆蓋目前資料)", type="json", key="bx_upload")
    if up is not None and st.button("確認匯入"):
        try:
            new = box.normalize_state(json.load(up))
        except (json.JSONDecodeError, UnicodeDecodeError, AttributeError) as e:
            st.error(f"檔案格式錯誤:{e}")
        else:
            st.session_state.pop("box_cfg_snapshot", None)
            for k in [k for k in st.session_state if k.startswith("bxr_")]:
                del st.session_state[k]
            box.save_state(new)
            _bump()
            st.rerun()

    with st.expander("⚠️ 重設"):
        sure = st.checkbox("我確定要清除所有家族狀態(規則設定保留)")
        if st.button("清除家族狀態", disabled=not sure):
            fresh = box.load_state()
            fresh["families"] = {}
            box.save_state(fresh)
            _bump(); st.rerun()

    st.caption("資料來源:家族/標籤/PvP 排名 — pvpoke;異色 — pogoapi.net(可能落後最新活動,"
               "可在 data/overrides.json 加 `\"shiny\": {\"圖鑑編號\": true}` 修正);"
               "Mega 與實裝 — 本專案 GameMaster 快照。更新:`python scripts/build_box_data.py`")
