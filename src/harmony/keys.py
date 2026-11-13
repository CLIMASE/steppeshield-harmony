"""Manage API keys in Windows Credential Manager. Keys are typed hidden and never printed or logged.

  python -m harmony.keys set [openai|firms|earthdata]     # prompt for the key (hidden input), store it
  python -m harmony.keys check [openai|firms|earthdata]   # one short request to verify the key
  python -m harmony.keys delete [openai|firms|earthdata]
"""
import getpass
import sys
import urllib.request

from .ai_provider import DEFAULT_MODEL, KEYRING_SERVICE, KEYRING_USER, OLD_KEYRING_SERVICE, OpenAIProvider, get_secret

USERS = {"openai": KEYRING_USER, "firms": "firms_map_key", "earthdata": "earthdata_token"}
# A small known L2 file (DOWNLOAD_LIST group C): LAADS serves it only with a valid Earthdata token.
EARTHDATA_PROBE = ("https://ladsweb.modaps.eosdis.nasa.gov/archive/allData/61/MYD14/2024/253/"
                   "MYD14.A2024253.0820.061.2024253152516.hdf")
FIRMS_AVAILABILITY = "https://firms.modaps.eosdis.nasa.gov/api/data_availability/csv/{key}/all"


def get_firms_key():
    return get_secret(USERS["firms"])


def check_firms(key):
    """data_availability needs only the MAP_KEY and returns a small CSV of date ranges per source."""
    with urllib.request.urlopen(FIRMS_AVAILABILITY.format(key=key), timeout=30) as r:
        text = r.read().decode("utf-8", "replace")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines or not lines[0].lower().startswith("data_id"):
        raise RuntimeError("FIRMS did not accept the key (unexpected answer, key not printed)")
    return lines


def get_earthdata_token():
    return get_secret(USERS["earthdata"])


def check_earthdata(token):
    """Fetch the first 16 bytes of a protected HDF4 file with the bearer token; HDF4 starts with 0e 03 13 01."""
    req = urllib.request.Request(EARTHDATA_PROBE, headers={"Authorization": f"Bearer {token}", "Range": "bytes=0-15",
                                                           "User-Agent": "steppeshield-harmony/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        head = r.read(16)
    if not head.startswith(bytes([0x0E, 0x03, 0x13, 0x01])):
        raise RuntimeError("Earthdata did not return the protected file (token not accepted; token not printed)")
    return len(head)


def main(cmd, which="openai"):
    import keyring
    if which not in USERS:
        sys.exit(__doc__)
    user = USERS[which]
    if cmd == "set":
        key = getpass.getpass(f"{which} key (hidden, paste with right click): ").strip()
        if not key or not key.isprintable():
            sys.exit("empty key or control characters (Ctrl+V in a hidden prompt?), nothing stored")
        keyring.set_password(KEYRING_SERVICE, user, key)
        print("stored in Windows Credential Manager")
    elif cmd == "check" and which == "openai":
        p = OpenAIProvider()
        r = p.client.responses.create(model=DEFAULT_MODEL, input="ping", reasoning={"effort": "low"},
                                      max_output_tokens=32, store=False)
        print(f"key ok, model {r.model}")
    elif cmd == "check" and which == "firms":
        key = get_firms_key()
        if not key:
            sys.exit("no FIRMS key in Windows Credential Manager")
        lines = check_firms(key)
        print(f"key ok, {len(lines) - 1} sources:")
        for ln in lines[1:]:
            print("  " + ln)
    elif cmd == "check" and which == "earthdata":
        token = get_earthdata_token()
        if not token:
            sys.exit("no Earthdata token in Windows Credential Manager")
        check_earthdata(token)
        print("token ok: protected LAADS file (MYD14, 2024-09-09 08:20 UTC) is readable")
    elif cmd == "delete":
        # explicit owner command: remove the key from both services, or the old copy would be migrated back
        gone = 0
        for service in (KEYRING_SERVICE, OLD_KEYRING_SERVICE):
            if keyring.get_password(service, user) is not None:
                keyring.delete_password(service, user)
                gone += 1
        print(f"deleted from {gone} keyring entr{'y' if gone == 1 else 'ies'}")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "", sys.argv[2] if len(sys.argv) > 2 else "openai")
