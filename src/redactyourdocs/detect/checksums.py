"""Checksum and structural validators for identifiers."""

from __future__ import annotations

import re

_INVALID_EIN_PREFIXES = {"00", "07", "08", "09", "17", "18", "19", "28", "29", "49", "69", "70", "78", "79", "89", "96", "97"}
_KNOWN_INVALID_SSNS = {"078051120", "219099999", "123456789", "111111111", "222222222", "333333333",
                       "444444444", "555555555", "777777777", "888888888"}


def luhn_valid(digits: str) -> bool:
    d = re.sub(r"\D", "", digits)
    if not 13 <= len(d) <= 19:
        return False
    total = 0
    for i, ch in enumerate(reversed(d)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def iban_valid(s: str) -> bool:
    s = re.sub(r"\s", "", s).upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", s):
        return False
    rearranged = s[4:] + s[:4]
    num = "".join(str(ord(c) - 55) if c.isalpha() else c for c in rearranged)
    return int(num) % 97 == 1


def aba_routing_valid(digits: str) -> bool:
    d = re.sub(r"\D", "", digits)
    if len(d) != 9:
        return False
    n = [int(c) for c in d]
    total = 3 * (n[0] + n[3] + n[6]) + 7 * (n[1] + n[4] + n[7]) + (n[2] + n[5] + n[8])
    if total % 10 != 0:
        return False
    # Federal Reserve routing symbol prefixes: 00-12, 21-32, 61-72, 80
    p = int(d[:2])
    return p <= 12 or 21 <= p <= 32 or 61 <= p <= 72 or p == 80


def ssn_structurally_valid(digits: str, *, allow_known_invalid: bool = False) -> bool:
    d = re.sub(r"\D", "", digits)
    if len(d) != 9:
        return False
    area, group, serial = d[:3], d[3:5], d[5:]
    if area == "000" or area == "666" or area[0] == "9":
        return False
    if group == "00" or serial == "0000":
        return False
    if not allow_known_invalid and d in _KNOWN_INVALID_SSNS:
        return False
    return True


def itin_valid(digits: str) -> bool:
    d = re.sub(r"\D", "", digits)
    if len(d) != 9 or d[0] != "9":
        return False
    g = int(d[3:5])
    return 50 <= g <= 65 or 70 <= g <= 88 or 90 <= g <= 92 or 94 <= g <= 99


def ein_prefix_valid(digits: str) -> bool:
    d = re.sub(r"\D", "", digits)
    return len(d) == 9 and d[:2] not in _INVALID_EIN_PREFIXES
