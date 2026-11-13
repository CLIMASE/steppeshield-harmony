"""AiProvider: the only place with OpenAI code (spec T7).

GPT-6.1 Sol via the Responses API (tool calling needs Responses, not Chat
Completions). No fine-tuning. No temperature/top_p: reasoning cannot be turned
off on this model. Reasoning items are passed back with tool outputs
(store=False, encrypted reasoning content). The key lives only in Windows
Credential Manager via keyring; it is never logged or stored in files.
"""
import json
from dataclasses import dataclass, field

from .analyst import ProviderError

KEYRING_SERVICE = "harmony"                 # owner rule: keys only in keyring service "harmony"
OLD_KEYRING_SERVICE = "steppeshield-harmony"   # read once to migrate; never deleted automatically
KEYRING_USER = "openai_api_key"
DEFAULT_MODEL = "gpt-6.1-sol"
# USD per 1M tokens (model page, checked 2026-11-13): input, cached input, output.
PRICE = {"gpt-6.1-sol": (2.00, 0.10, 10.00)}


@dataclass
class ProviderResponse:
    text: str | None
    function_calls: list = field(default_factory=list)  # [{"call_id", "name", "arguments"}]
    output_items: list = field(default_factory=list)    # to append to the next input verbatim
    usage: dict = field(default_factory=dict)


def get_secret(user):
    """Key from keyring service "harmony"; a valid key found only under the old service is copied over first.
    Values are never printed or logged."""
    import keyring  # lazy: CI and offline mode do not need it
    value = keyring.get_password(KEYRING_SERVICE, user)
    if value:
        return value
    old = keyring.get_password(OLD_KEYRING_SERVICE, user)
    if old and old.isprintable() and old.strip() == old:      # a broken paste (control char) is not migrated
        try:
            keyring.set_password(KEYRING_SERVICE, user, old)
        except Exception:   # locked Credential Manager: still usable this time, migration retried next time
            pass
        return old
    return None


def get_key():
    return get_secret(KEYRING_USER)


def cost_usd(model, usage):
    p_in, p_cached, p_out = PRICE.get(model, (0, 0, 0))
    cached = usage.get("cached_tokens", 0)
    return ((usage.get("input_tokens", 0) - cached) * p_in + cached * p_cached
            + usage.get("output_tokens", 0) * p_out) / 1e6


class OpenAIProvider:
    """Created without touching the key; the client is built on first use, so "no key" becomes a card."""

    def __init__(self, model=DEFAULT_MODEL, effort="low", timeout=60.0):
        self.model, self.effort, self.timeout, self._client = model, effort, timeout, None

    @property
    def client(self):
        if self._client is None:
            try:
                from openai import OpenAI  # lazy import
                key = get_key()
            except ImportError as e:
                raise ProviderError("openai/keyring not installed") from e
            if not key:
                raise ProviderError("no OpenAI key in Windows Credential Manager")
            # T7: 60 s timeout, at most 2 retries on 429/5xx; the SDK does not retry 401.
            self._client = OpenAI(api_key=key, timeout=self.timeout, max_retries=2)
        return self._client

    def respond(self, system_text, items, tool_schemas, answer_schema):
        r = self.client.responses.create(
            model=self.model,
            instructions=system_text,            # not carried over between requests: send every time
            input=items,
            tools=tool_schemas,
            reasoning={"effort": self.effort},
            text={"format": {"type": "json_schema", "name": "harmony_answer",
                             "schema": answer_schema, "strict": True}},
            store=False,
            include=["reasoning.encrypted_content"],
        )
        calls = [{"call_id": o.call_id, "name": o.name, "arguments": o.arguments}
                 for o in r.output if o.type == "function_call"]
        u = r.usage
        usage = {"input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
                 "cached_tokens": getattr(getattr(u, "input_tokens_details", None), "cached_tokens", 0) or 0}
        return ProviderResponse(None if calls else r.output_text, calls, list(r.output), usage)


class ScriptedProvider:
    """Offline test double: replays a list of ProviderResponse objects."""

    def __init__(self, responses):
        self.responses, self.requests = list(responses), []

    def respond(self, system_text, items, tool_schemas, answer_schema):
        self.requests.append(json.loads(json.dumps(items, default=str)))
        if not self.responses:
            raise RuntimeError("script exhausted")
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
