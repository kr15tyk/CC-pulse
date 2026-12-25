"""Match configured alert phrases while retaining their canonical display names."""

import re
from functools import lru_cache


@lru_cache(maxsize=256)
def _pattern(term: str, whole_words: bool) -> re.Pattern:
    # ML-KEM, ML KEM and ML‑KEM are the same signal. Preserve literal dots
    # in version numbers and underscores in profile and requirement IDs.
    pattern = re.escape(term).replace(r"\-", r"(?:\s*-\s*|\s+)").replace(r"\ ", r"\s+")
    if term.startswith("FIPS "):
        pattern = r"FIPS(?:\s+PUB\.?)?\s+" + pattern.removeprefix(r"FIPS\s+")
    # Preserve the general scanner's embedded matches (NDcPPv3, FCS_SSHC,
    # P802.11bt). Avoid matching new short acronyms or IDs inside other words.
    if whole_words or term in {"CNSA", "PQC"} or term.startswith("FIPS "):
        pattern = rf"(?<![a-z0-9]){pattern}(?![a-z0-9])"
    elif term.startswith(("PP_", "PKG_", "MOD_")):
        # MOD_WLAN covers both MOD_WLAN_AS and MOD_WLANC.
        pattern = rf"(?<![a-z0-9]){pattern}" + ("C?" if term == "MOD_WLAN" else "") + r"(?![a-z0-9])"
    return re.compile(pattern, re.IGNORECASE)


def matches(text: str, terms, *, whole_words: bool = False) -> list[str]:
    """Return each configured term once, in configuration order."""
    normalized = re.sub(r"[‐‑‒–—−]", "-", text or "")
    return [term for term in terms if _pattern(term, whole_words).search(normalized)]
