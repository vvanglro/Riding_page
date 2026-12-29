"""Export Strava browser cookies from local Chrome and update GitHub Secret.

Strava's `strava_remember_token` is now an encrypted blob bound to
`strava_remember_id` and `_strava4_session`, so CI needs the full cookie jar
(secret STRAVA_COOKIES). Run this on the Mac where Chrome is logged in to
Strava; it reads Chrome's cookie store (read-only), decrypts the Strava
cookies, and can update the GitHub repository secret directly.

Usage:
    python run_page/refresh_strava_cookies.py                  # print JSON
    python run_page/refresh_strava_cookies.py --set-gh-secret  # update secret
    python run_page/refresh_strava_cookies.py --profile "Profile 1"
"""

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile

from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

CHROME_COOKIES = os.path.expanduser(
    "~/Library/Application Support/Google/Chrome/{profile}/Cookies"
)
IV = b" " * 16
V10_DIGEST_LEN = 32  # modern Chrome prepends a 32-byte MAC to the plaintext


def _chrome_key():
    return subprocess.check_output(
        ["security", "find-generic-password", "-s", "Chrome Safe Storage", "-w"],
        text=True,
    ).strip()


def export_cookies(profile="Default"):
    key = hashlib.pbkdf2_hmac(
        "sha1", _chrome_key().encode("utf-8"), b"saltysalt", 1003, 16
    )
    src = CHROME_COOKIES.format(profile=profile)
    if not os.path.isfile(src):
        raise FileNotFoundError(f"Chrome cookie store not found: {src}")

    with tempfile.TemporaryDirectory() as tmpdir:
        db = os.path.join(tmpdir, "Cookies")
        shutil.copy2(src, db)
        conn = sqlite3.connect(db)
        rows = conn.execute(
            "SELECT host_key, name, value, encrypted_value, path, is_secure "
            "FROM cookies WHERE host_key LIKE '%strava.com%'"
        ).fetchall()
        conn.close()

    cookies = []
    for host, name, plain, enc, path, secure in rows:
        value = plain or ""
        if enc and enc[:3] == b"v10":
            raw = AES.new(key, AES.MODE_CBC, IV).decrypt(enc[3:])
            for body in (raw[V10_DIGEST_LEN:], raw):
                try:
                    value = unpad(body, 16).decode("utf-8")
                    break
                except (UnicodeDecodeError, ValueError):
                    continue
        if value:
            cookies.append(
                {
                    "name": name,
                    "value": value,
                    "domain": host,
                    "path": path or "/",
                    "secure": bool(secure),
                }
            )
    return cookies


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--profile",
        default="Default",
        help="Chrome profile directory (default: Default)",
    )
    parser.add_argument(
        "--set-gh-secret",
        action="store_true",
        help="pipe the cookie JSON into `gh secret set STRAVA_COOKIES`",
    )
    options = parser.parse_args()

    cookies = export_cookies(options.profile)
    required = {"strava_remember_token", "strava_remember_id", "_strava4_session"}
    found = {c["name"] for c in cookies}
    missing = required - found
    if missing:
        raise SystemExit(
            "Missing required Strava cookies: "
            + ", ".join(sorted(missing))
            + ". Log in to strava.com in Chrome first."
        )

    payload = json.dumps(cookies, ensure_ascii=False)
    if options.set_gh_secret:
        subprocess.run(
            ["gh", "secret", "set", "STRAVA_COOKIES"],
            input=payload,
            text=True,
            check=True,
        )
        print(f"Updated GitHub secret STRAVA_COOKIES with {len(cookies)} cookies.")
    else:
        print(payload)


if __name__ == "__main__":
    main()
