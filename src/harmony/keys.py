"""Manage the OpenAI key in Windows Credential Manager. The key is typed hidden and never printed.

  python -m harmony.keys set     # prompt for the key (hidden input), store it
  python -m harmony.keys check   # one short request to verify the key
  python -m harmony.keys delete
"""
import getpass
import sys

from .ai_provider import DEFAULT_MODEL, KEYRING_SERVICE, KEYRING_USER, OpenAIProvider


def main(cmd):
    import keyring
    if cmd == "set":
        key = getpass.getpass("OpenAI API key (hidden): ").strip()
        if not key:
            sys.exit("empty key, nothing stored")
        keyring.set_password(KEYRING_SERVICE, KEYRING_USER, key)
        print("stored in Windows Credential Manager")
    elif cmd == "check":
        p = OpenAIProvider()
        r = p.client.responses.create(model=DEFAULT_MODEL, input="ping", reasoning={"effort": "low"},
                                      max_output_tokens=32, store=False)
        print(f"key ok, model {r.model}")
    elif cmd == "delete":
        keyring.delete_password(KEYRING_SERVICE, KEYRING_USER)
        print("deleted")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")
