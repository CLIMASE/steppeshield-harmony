"""Log in to NASA AppEEARS once and keep only the returned AppEEARS token (valid ~48 h) in keyring "harmony".

  .venv\\Scripts\\python scripts\\appeears_login.py

Run it yourself: it asks for the Earthdata Login user name and password (hidden). The password is sent only to
AppEEARS (HTTPS, Basic auth, as the AppEEARS API requires) and is never stored, printed or logged.
"""
import base64
import getpass
import json
import sys
import urllib.request

import keyring

LOGIN = "https://appeears.earthdatacloud.nasa.gov/api/login"


def main():
    user = input("Earthdata user name: ").strip()
    password = getpass.getpass("Earthdata password (hidden, paste with right click): ")
    if not user or not password or not password.isprintable():
        sys.exit("empty input or control characters, nothing sent")
    auth = base64.b64encode(f"{user}:{password}".encode()).decode()
    req = urllib.request.Request(LOGIN, data=b"", method="POST",
                                 headers={"Authorization": f"Basic {auth}", "Content-Length": "0"})
    del password, auth
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            answer = json.loads(r.read())
    except urllib.error.HTTPError as e:
        sys.exit(f"AppEEARS refused the login (HTTP {e.code}); nothing stored")
    keyring.set_password("harmony", "appeears_token", answer["token"])
    keyring.set_password("harmony", "appeears_token_expiration", answer.get("expiration", ""))
    print(f"AppEEARS token stored in Windows Credential Manager, expires {answer.get('expiration', '?')}")


if __name__ == "__main__":
    main()
