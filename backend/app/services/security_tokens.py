"""One place to hash a bearer-style secret before storing it.

Password reset tokens and invitation tokens are both "a long random string the holder
presents to prove something". Neither may be stored readable: a readable token in the
database is a standing takeover for anyone who can read the table, a backup included.

The construct was written inline at each site. Keeping it here means the two cannot drift
apart, and that a future change (a longer digest, a pepper) is one edit.

SHA-256 without a salt is correct HERE and would be wrong for a password: these tokens
carry 48 bytes of entropy from secrets.token_urlsafe, so there is nothing to brute force
and nothing a rainbow table can precompute. A password has neither property, which is why
passwords go through Argon2id in core/security.py instead.
"""

import hashlib
import hmac


def hash_token(token: str) -> str:
    """Hex digest of a high-entropy token, for storage and lookup."""
    return hashlib.sha256(token.encode()).hexdigest()


def token_matches(token: str, stored_hash: str) -> bool:
    """Constant-time comparison, so a lookup cannot be timed character by character."""
    return hmac.compare_digest(hash_token(token), stored_hash)
