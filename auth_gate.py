"""遠端存取登入閘門。

每個頁面在 st.set_page_config() 之後立刻呼叫 require_login();未通過驗證就 st.stop(),
頁面內容(含資料讀寫)完全不會執行。

防護項目:
- 密碼只存 scrypt 雜湊(.streamlit/secrets.toml,已列入 .gitignore),比對用常數時間
- 沒設定密碼 → 遠端一律拒絕(fail closed),只有本機可用
- 暴力破解防護:同一 IP 15 分鐘內錯 5 次 → 鎖 15 分鐘,之後每次再被鎖時間加倍(上限 24 小時);
  全部 IP 合計 1 小時內錯 20 次 → 所有遠端登入暫停 1 小時(本機不受影響)
- 每次登入失敗固定延遲 1 秒
- 閒置 2 小時或登入滿 12 小時自動登出
- 所有登入成功/失敗/鎖定事件寫入 logs/access.log
- IP 取自 TCP 連線端點(uvicorn 只信任來自 127.0.0.1 的 X-Forwarded-For),遠端無法偽造

設定密碼:.venv\\Scripts\\python.exe scripts\\set_password.py
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import json
import os
import threading
import time

import streamlit as st

ROOT = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(ROOT, "logs")
STATE_PATH = os.path.join(LOG_DIR, "auth_state.json")
LOG_PATH = os.path.join(LOG_DIR, "access.log")
LOG_MAX_BYTES = 1_000_000

MAX_FAILS_PER_IP = 5
FAIL_WINDOW = 15 * 60
LOCK_BASE = 15 * 60
LOCK_MAX = 24 * 60 * 60
GLOBAL_MAX_FAILS = 20
GLOBAL_WINDOW = 60 * 60
GLOBAL_LOCK = 60 * 60
FAIL_DELAY = 1.0
IDLE_TIMEOUT = 2 * 60 * 60
ABSOLUTE_TIMEOUT = 12 * 60 * 60

# scrypt 參數上限:避免被竄改的雜湊字串拖垮 CPU/記憶體
_SCRYPT_MAX_N = 2 ** 17

_lock = threading.Lock()
_SESSION_KEY = "_auth_session"


# ---------------------------------------------------------------- 密碼雜湊
def hash_password(password: str, n: int = 2 ** 15, r: int = 8, p: int = 1) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p,
                        dklen=32, maxmem=128 * r * n * 2)
    return f"scrypt${n}${r}${p}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt_hex, hash_hex = stored.split("$")
        n, r, p = int(n), int(r), int(p)
        if algo != "scrypt" or not (2 ** 10 <= n <= _SCRYPT_MAX_N) or not (1 <= r <= 16) or not (1 <= p <= 4):
            return False
        salt, expected = bytes.fromhex(salt_hex), bytes.fromhex(hash_hex)
    except (ValueError, AttributeError):
        return False
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p,
                        dklen=len(expected), maxmem=128 * r * n * 2)
    return hmac.compare_digest(dk, expected)


# ---------------------------------------------------------------- 設定
def _auth_config() -> dict:
    try:
        cfg = st.secrets.get("auth", {})
        return dict(cfg) if cfg else {}
    except Exception:  # 沒有 secrets.toml 或格式錯誤
        return {}


# ---------------------------------------------------------------- 記錄
def _log(event: str, ip: str | None, detail: str = "") -> None:
    os.makedirs(LOG_DIR, exist_ok=True)
    line = f"{_dt.datetime.now().isoformat(timespec='seconds')}\t{event}\t{ip or 'localhost'}\t{detail}\n"
    with _lock:
        try:
            if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > LOG_MAX_BYTES:
                os.replace(LOG_PATH, LOG_PATH + ".1")
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass


# ---------------------------------------------------------------- 失敗計數(持久化,重啟不歸零)
def _load_state() -> dict:
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            data.setdefault("ips", {})
            data.setdefault("global_fails", [])
            data.setdefault("global_lock_until", 0)
            return data
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass
    return {"ips": {}, "global_fails": [], "global_lock_until": 0}


def _save_state(data: dict) -> None:
    os.makedirs(LOG_DIR, exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, STATE_PATH)


def _prune(data: dict, now: float) -> None:
    data["global_fails"] = [t for t in data["global_fails"] if now - t < GLOBAL_WINDOW]
    for ip in list(data["ips"]):
        e = data["ips"][ip]
        e["fails"] = [t for t in e.get("fails", []) if now - t < FAIL_WINDOW]
        # 鎖定已過期一天以上且沒有近期失敗 → 清掉(lock_count 跟著歸零)
        if not e["fails"] and now - e.get("lock_until", 0) > LOCK_MAX:
            del data["ips"][ip]


def _locked_for(ip: str | None, now: float) -> float:
    """回傳還要鎖多少秒(0 = 沒鎖)。"""
    with _lock:
        data = _load_state()
    remain = 0.0
    if ip is not None:
        remain = max(remain, data["global_lock_until"] - now)
    e = data["ips"].get(ip or "localhost")
    if e:
        remain = max(remain, e.get("lock_until", 0) - now)
    return max(0.0, remain)


def _record_failure(ip: str | None, now: float) -> None:
    key = ip or "localhost"
    with _lock:
        data = _load_state()
        _prune(data, now)
        e = data["ips"].setdefault(key, {"fails": [], "lock_until": 0, "lock_count": 0})
        e["fails"].append(now)
        if len(e["fails"]) >= MAX_FAILS_PER_IP:
            dur = min(LOCK_BASE * (2 ** e.get("lock_count", 0)), LOCK_MAX)
            e["lock_until"] = now + dur
            e["lock_count"] = e.get("lock_count", 0) + 1
            e["fails"] = []
            _log("IP_LOCKED", ip, f"{int(dur // 60)} 分鐘")
        if ip is not None:
            data["global_fails"].append(now)
            if len(data["global_fails"]) >= GLOBAL_MAX_FAILS:
                data["global_lock_until"] = now + GLOBAL_LOCK
                data["global_fails"] = []
                _log("GLOBAL_LOCKED", ip, f"{GLOBAL_LOCK // 60} 分鐘內暫停所有遠端登入")
        _save_state(data)


def _record_success(ip: str | None) -> None:
    key = ip or "localhost"
    with _lock:
        data = _load_state()
        e = data["ips"].get(key)
        if e:
            e["fails"] = []
        _save_state(data)


def _client_ip() -> str | None:
    """TCP 連線端點 IP;None = 本機 (127.0.0.1 / ::1)。"""
    return st.context.ip_address


# ---------------------------------------------------------------- UI
_HIDE_NAV_CSS = """
<style>
[data-testid="stSidebarNav"], [data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"]
{ display: none !important; }
</style>
"""


def _fmt_minutes(sec: float) -> str:
    return f"{max(1, int(sec // 60 + (sec % 60 > 0)))} 分鐘"


def _render_logout(ip: str | None) -> None:
    if st.sidebar.button("🔒 登出", key="_auth_logout", width="stretch"):
        st.session_state.pop(_SESSION_KEY, None)
        _log("LOGOUT", ip)
        st.rerun()


def require_login() -> None:
    """未登入 → 顯示登入表單並 st.stop()。已登入 → 更新活動時間後返回。"""
    ip = _client_ip()
    cfg = _auth_config()
    pw_hash = str(cfg.get("password_hash", "")).strip()
    allow_local = bool(cfg.get("allow_localhost_without_login", True))
    now = time.time()

    if ip is None and allow_local:
        if not pw_hash:
            st.warning("⚠️ 尚未設定登入密碼,遠端連線目前一律拒絕。設定方式:"
                       "`.venv\\Scripts\\python.exe scripts\\set_password.py`")
        return

    sess = st.session_state.get(_SESSION_KEY)
    if sess:
        expired = (now - sess["last"] > IDLE_TIMEOUT) or (now - sess["at"] > ABSOLUTE_TIMEOUT)
        if expired or sess.get("ip") != ip or sess.get("hash") != pw_hash:
            st.session_state.pop(_SESSION_KEY, None)
            _log("SESSION_EXPIRED", ip)
        else:
            sess["last"] = now
            _render_logout(ip)
            return

    st.markdown(_HIDE_NAV_CSS, unsafe_allow_html=True)

    if not pw_hash:
        _log("REJECTED_NO_PASSWORD", ip)
        st.error("遠端存取尚未啟用。")
        st.stop()

    st.subheader("🔐 請登入")
    remain = _locked_for(ip, now)
    if remain > 0:
        st.error(f"嘗試次數過多,請 {_fmt_minutes(remain)} 後再試。")
        st.stop()

    with st.form("_auth_form", clear_on_submit=True):
        pw = st.text_input("密碼", type="password", autocomplete="current-password")
        ok = st.form_submit_button("登入", width="stretch")

    if ok:
        if pw and len(pw) <= 256 and verify_password(pw, pw_hash):
            st.session_state[_SESSION_KEY] = {"at": now, "last": now, "ip": ip, "hash": pw_hash}
            _record_success(ip)
            _log("LOGIN_OK", ip)
            st.rerun()
        else:
            time.sleep(FAIL_DELAY)
            _record_failure(ip, now)
            _log("LOGIN_FAIL", ip)
            remain = _locked_for(ip, time.time())
            if remain > 0:
                st.error(f"嘗試次數過多,請 {_fmt_minutes(remain)} 後再試。")
            else:
                st.error("密碼錯誤。")
    st.stop()
