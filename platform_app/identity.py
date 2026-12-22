"""Access tokens for the sample users. Only a hash of each token is stored.

This stands in for single sign-on and has no expiry, so keep the platform on a private network.
"""
import hashlib
import json
import os
import secrets

from . import config
from .policy import Policy, User


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue(policy: Policy) -> dict[str, str]:
    """Create one token for each user and replace any earlier ones. The plain tokens are returned once."""
    tokens = {name: "gdp_" + secrets.token_urlsafe(24) for name in policy.users}
    config.DATA.mkdir(parents=True, exist_ok=True)
    fd = os.open(config.TOKENS, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({_hash(t): name for name, t in tokens.items()}, f)
    return tokens


def who(token: str | None, policy: Policy) -> User | None:
    if not token or not config.TOKENS.exists():
        return None
    name = json.loads(config.TOKENS.read_text()).get(_hash(token.strip()))
    return policy.user(name) if name in policy.users else None
