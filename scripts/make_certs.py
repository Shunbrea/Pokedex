"""產生 HTTPS 用的私人憑證(自建 CA + 伺服器憑證)。

用法(在專案根目錄):
    .venv\\Scripts\\python.exe scripts\\make_certs.py <固定IP> [<內網IP> ...]
    .venv\\Scripts\\python.exe scripts\\make_certs.py --renew-server <固定IP> [<內網IP> ...]

產出 certs/(已列入 .gitignore):
- ca.crt     → 安裝到手機,讓手機信任這張憑證(只需一次)
- ca.key     → CA 私鑰,只留在這台電腦,絕不外流
- server.crt / server.key → Streamlit 使用

CA 帶有 nameConstraints:只能簽發給這裡列出的 IP 與 localhost。
就算 ca.key 外流,也無法拿來偽造其他網站(例如銀行)的憑證。
伺服器憑證有效期 397 天(iOS/Chrome 上限),到期前用 --renew-server 重簽即可,手機不必重裝。
需要 openssl(Git for Windows 內建)。
"""

import ipaddress
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "certs")


def find_openssl() -> str:
    cands = [shutil.which("openssl"),
             r"C:\Program Files\Git\usr\bin\openssl.exe",
             r"C:\Program Files\Git\mingw64\bin\openssl.exe"]
    for c in cands:
        if c and os.path.exists(c):
            return c
    sys.exit("找不到 openssl。請安裝 Git for Windows,或把 openssl 加進 PATH。")


def run(*args):
    subprocess.run(args, check=True)


def main() -> None:
    argv = sys.argv[1:]
    renew = "--renew-server" in argv
    argv = [a for a in argv if a != "--renew-server"]
    if not argv:
        sys.exit(__doc__)
    ips = [str(ipaddress.ip_address(a)) for a in argv]  # 驗證格式
    ips += [ip for ip in ("127.0.0.1",) if ip not in ips]

    ossl = find_openssl()
    os.makedirs(OUT, exist_ok=True)
    ca_key, ca_crt = os.path.join(OUT, "ca.key"), os.path.join(OUT, "ca.crt")
    srv_key, srv_crt = os.path.join(OUT, "server.key"), os.path.join(OUT, "server.crt")

    with tempfile.TemporaryDirectory() as tmp:
        if not renew:
            if os.path.exists(ca_key):
                sys.exit("certs/ca.key 已存在。只想更新伺服器憑證請加 --renew-server;"
                         "要整組重建請先刪除 certs/ 資料夾(手機要重裝 ca.crt)。")
            permitted = "".join(f",permitted;IP:{ip}/255.255.255.255" for ip in ips)
            ca_ext = os.path.join(tmp, "ca.ext")
            with open(ca_ext, "w") as f:
                f.write(
                    "[req]\ndistinguished_name=dn\nprompt=no\n[dn]\nCN=Pokedex Private CA\nO=Pokedex\n"
                    "[v3_ca]\nbasicConstraints=critical,CA:TRUE,pathlen:0\n"
                    "keyUsage=critical,keyCertSign,cRLSign\nsubjectKeyIdentifier=hash\n"
                    f"nameConstraints=critical,permitted;DNS:localhost{permitted}\n"
                )
            run(ossl, "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", ca_key)
            run(ossl, "req", "-x509", "-new", "-key", ca_key, "-sha256", "-days", "3650",
                "-config", ca_ext, "-extensions", "v3_ca", "-out", ca_crt)
        elif not os.path.exists(ca_key):
            sys.exit("找不到 certs/ca.key,請先不加 --renew-server 執行一次。")

        san = ",".join(["DNS:localhost"] + [f"IP:{ip}" for ip in ips])
        srv_ext = os.path.join(tmp, "srv.ext")
        with open(srv_ext, "w") as f:
            f.write(
                f"[req]\ndistinguished_name=dn\nprompt=no\n[dn]\nCN={ips[0]}\n"
                "[v3_srv]\nbasicConstraints=critical,CA:FALSE\n"
                "keyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\n"
                f"subjectAltName={san}\nauthorityKeyIdentifier=keyid\n"
            )
        csr = os.path.join(tmp, "srv.csr")
        run(ossl, "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", srv_key)
        run(ossl, "req", "-new", "-key", srv_key, "-config", srv_ext, "-out", csr)
        run(ossl, "x509", "-req", "-in", csr, "-CA", ca_crt, "-CAkey", ca_key, "-CAcreateserial",
            "-days", "397", "-sha256", "-extfile", srv_ext, "-extensions", "v3_srv", "-out", srv_crt)

    print(f"完成。伺服器憑證涵蓋:localhost, {', '.join(ips)}")
    print(f"手機要安裝的 CA 憑證:{ca_crt}")


if __name__ == "__main__":
    main()
