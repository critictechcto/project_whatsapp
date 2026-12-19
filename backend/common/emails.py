"""Email addresses as counter keys."""

import unicodedata


def email_key(email: str) -> str:
    """One key for every spelling that finds the same user.

    Users are looked up with ``email__iexact``, which Postgres compares in upper case. Lower case
    would give look-alikes such as a dotless i, which also upper-cases to I, a key of their own.
    """
    return unicodedata.normalize("NFKC", email).strip().upper()
