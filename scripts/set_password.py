"""設定(或更換)遠端登入密碼。

用法(在專案根目錄):
    .venv\\Scripts\\python.exe scripts\\set_password.py

密碼以 scrypt 雜湊寫入 .streamlit/secrets.toml 的 [auth] 區段(此檔已列入 .gitignore),
不會存明碼。更換密碼後,所有已登入的遠端裝置會被強制登出。
"""

import getpass
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from auth_gate import hash_password  # noqa: E402

SECRETS = os.path.join(ROOT, ".streamlit", "secrets.toml")
MIN_LEN = 12


def main() -> int:
    print(f"至少 {MIN_LEN} 個字元;建議用 3~4 個不相關的詞組成的長密碼,且不要跟其他網站共用。")
    pw = getpass.getpass("新密碼:")
    if len(pw) < MIN_LEN:
        print(f"密碼太短(至少 {MIN_LEN} 個字元),未變更。")
        return 1
    if len(pw) > 256:
        print("密碼太長(最多 256 個字元),未變更。")
        return 1
    if getpass.getpass("再輸入一次:") != pw:
        print("兩次輸入不一致,未變更。")
        return 1

    line = f'password_hash = "{hash_password(pw)}"'
    os.makedirs(os.path.dirname(SECRETS), exist_ok=True)
    text = ""
    if os.path.exists(SECRETS):
        with open(SECRETS, encoding="utf-8") as f:
            text = f.read()

    if re.search(r"(?m)^\s*password_hash\s*=.*$", text):
        text = re.sub(r"(?m)^\s*password_hash\s*=.*$", lambda _: line, text, count=1)
    elif re.search(r"(?m)^\[auth\]\s*$", text):
        text = re.sub(r"(?m)^\[auth\]\s*$", lambda _: "[auth]\n" + line, text, count=1)
    else:
        text = (text.rstrip() + "\n\n" if text.strip() else "") + (
            "[auth]\n"
            + line + "\n"
            + "# true = 在這台電腦用 https://localhost:8501 開啟時免登入\n"
            + "allow_localhost_without_login = true\n"
        )

    with open(SECRETS, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"已更新 {SECRETS}。重新整理網頁即生效(不必重啟服務)。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
