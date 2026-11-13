"""Manage API keys in Windows Credential Manager. Keys are typed hidden and never printed or logged.

  python -m harmony.keys set [openai|firms]     # prompt for the key (hidden input), store it
  python -m harmony.keys check [openai|firms]   # one short request to verify the key
  python -m harmony.keys delete [openai|firms]
"""
import getpass
import sys
import urllib.request

from .ai_provider import DEFAULT_MODEL, KEYRING_SERVICE, KEYRING_USER, OpenAIProvider

USERS = {"openai": KEYRING_USER, "firms": "firms_map_key"}
FIRMS_AVAILABILITY = "https://firms.modaps.eosdis.nasa.gov/api/data_availability/csv/{key}/all"


def get_firms_key():
    import keyring
    return keyring.get_password(KEYRING_SERVICE, USERS["firms"])


def check_firms(key):
    """data_availability needs only the MAP_KEY and returns a small CSV of date ranges per source."""
    with urllib.request.urlopen(FIRMS_AVAILABILITY.format(key=key), timeout=30) as r:
        text = r.read().decode("utf-8", "replace")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines or not lines[0].lower().startswith("data_id"):
        raise RuntimeError("FIRMS did not accept the key (unexpected answer, key not printed)")
    return lines


def main(cmd, which="openai"):
    import keyring
    if which not in USERS:
        sys.exit(__doc__)
    user = USERS[which]
    if cmd == "set":
        key = getpass.getpass(f"{which} key (hidden): ").strip()
        if not key:
            sys.exit("empty key, nothing stored")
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
    elif cmd == "delete":
        keyring.delete_password(KEYRING_SERVICE, user)
        print("deleted")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "", sys.argv[2] if len(sys.argv) > 2 else "openai")
