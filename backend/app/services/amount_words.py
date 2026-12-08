"""Parse Chinese uppercase (大写) RMB amounts into :class:`Decimal`.

Chinese invoices print the payable total twice: once in digits (小写) and once
in uppercase characters (大写). The uppercase form is written out under the
regulator's own rules, so it is an *independent* witness of the total -- which
makes it the best cross-check available when the digits disagree with the
amount/tax columns.

The parser is deliberately forgiving about decoration (currency words, 大写
prefix, brackets, 整/正 suffixes) because OCR output carries that noise freely,
but strict about the arithmetic: anything it cannot account for yields ``None``
so the caller keeps treating the total as unknown rather than trusting a guess.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Optional

__all__ = ["find_upper_amount", "parse_rmb_upper"]


# Formal (大写) and everyday (小写) numerals both appear in real OCR output.
_DIGITS = {
    "零": 0,
    "〇": 0,
    "壹": 1,
    "一": 1,
    "贰": 2,
    "貳": 2,
    "二": 2,
    "两": 2,
    "兩": 2,
    "叁": 3,
    "參": 3,
    "三": 3,
    "肆": 4,
    "四": 4,
    "伍": 5,
    "五": 5,
    "陆": 6,
    "陸": 6,
    "六": 6,
    "柒": 7,
    "七": 7,
    "捌": 8,
    "八": 8,
    "玖": 9,
    "九": 9,
}

_SMALL_UNITS = {
    "拾": 10,
    "十": 10,
    "佰": 100,
    "百": 100,
    "仟": 1000,
    "千": 1000,
}

_BIG_UNITS = {"万": 10**4, "萬": 10**4, "亿": 10**8, "億": 10**8}

_DIGIT_CLASS = "".join(_DIGITS)

# Decoration that carries no amount information. Dots and minus signs are kept
# out of this pattern: they belong to the digits-first branch below.
_NOISE_RE = re.compile(r"[\s,，、:：\"'“”‘’_—…·。]+")
_BRACKETS_RE = re.compile(r"[（(）)\[\]【】]")
# A bracketed segment such as （大写）or（税价合计）is a printed label, not the
# amount; a bracketed segment that holds numerals is the amount itself.
_BRACKETED_RE = re.compile(r"[（(][^（()）]*[）)]")


def _has_numeral(text: str) -> bool:
    return any(char in _DIGITS or char.isdigit() for char in text)


def _strip_decoration(text: str) -> str:
    """Drop currency words, prefixes, brackets and trailing 整/正."""
    cleaned = text.strip()
    # Labels arrive both bracketed （大写）and bare 价税合计; neither is amount
    # information. Only bracketed segments without numerals are dropped, so an
    # amount that is itself wrapped in brackets survives.
    cleaned = _BRACKETED_RE.sub(
        lambda match: "" if not _has_numeral(match.group(0)) else match.group(0),
        cleaned,
    )
    cleaned = _BRACKETS_RE.sub("", cleaned)
    for token in ("人民币", "人民幣", "大写", "大寫", "金额", "金額", "合计", "合計", "小写", "小寫"):
        cleaned = cleaned.replace(token, "")
    cleaned = cleaned.replace("￥", "").replace("¥", "").replace("$", "")
    cleaned = _NOISE_RE.sub("", cleaned)
    # 整 / 正 are explicit "no fractional part" markers.
    cleaned = cleaned.replace("整", "").replace("正", "")
    return cleaned


def _drop_label_prefix(text: str) -> str:
    """Trim a leading label such as 价税 that OCR glued onto the amount."""
    startable = set(_DIGITS) | set(_SMALL_UNITS) | set(_BIG_UNITS)
    index = 0
    while index < len(text) and text[index] not in startable:
        index += 1
    return text[index:]


def _parse_section(text: str) -> Optional[int]:
    """Parse a run of digits without 万/亿, e.g. 玖仟零伍拾 -> 9050."""
    total = 0
    pending: Optional[int] = None
    for char in text:
        if char in _DIGITS:
            pending = _DIGITS[char]
        elif char in _SMALL_UNITS:
            # 拾 on its own means ten, not "one ten" written out.
            total += (pending if pending is not None else 1) * _SMALL_UNITS[char]
            pending = None
        elif char in ("圆", "元", "園"):
            continue
        else:
            # An unexpected character means we cannot vouch for the value.
            return None
    if pending is not None:
        total += pending
    return total


def _parse_integer(text: str) -> Optional[int]:
    """Parse the yuan part, honouring 亿 / 万 as section multipliers."""
    if not text:
        return 0
    for big in ("亿", "億"):
        if big in text:
            left, _, right = text.partition(big)
            head = _parse_integer(left)
            tail = _parse_integer(right)
            if head is None or tail is None:
                return None
            return head * 10**8 + tail
    for big in ("万", "萬"):
        if big in text:
            left, _, right = text.partition(big)
            head = _parse_section(left)
            tail = _parse_section(right)
            if head is None or tail is None:
                return None
            return head * 10**4 + tail
    return _parse_section(text)


def _parse_fraction(text: str) -> Optional[int]:
    """Parse 角 / 分 out of the tail, returning the value in cents.

    The tail must consist of numerals plus 角 / 分 only: anything else means the
    text is not a clean RMB amount, and an unaccounted character must not be
    silently dropped (``壹佰圆多`` is not ``100.00``).
    """
    allowed = set(_DIGITS) | {"角", "分"}
    if any(char not in allowed for char in text):
        return None

    cents = 0
    jiao = re.search(rf"([{_DIGIT_CLASS}])\s*角", text)
    fen = re.search(rf"([{_DIGIT_CLASS}])\s*分", text)
    if jiao:
        cents += _DIGITS[jiao.group(1)] * 10
    if fen:
        cents += _DIGITS[fen.group(1)]
    return cents


def parse_rmb_upper(value: object) -> Optional[Decimal]:
    """Return the amount written in Chinese uppercase, or ``None``.

    ``parse_rmb_upper("壹佰叁拾圆整")`` -> ``Decimal("130.00")``
    ``parse_rmb_upper("玖仟零伍拾圆壹角壹分")`` -> ``Decimal("9050.11")``

    Plain digits are accepted too, because some models answer the uppercase
    question with the numeral they already read.
    """
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text or text.lower() in {"null", "none", "n/a", "-", "无", "未知"}:
        return None

    # A model may simply echo the digits it already read; trust a clean number.
    digits_only = re.sub(r"[\s¥￥$,，元圆]", "", text)
    if re.fullmatch(r"-?\d+(?:\.\d{1,2})?", digits_only):
        return Decimal(digits_only).quantize(Decimal("0.01"))

    cleaned = _strip_decoration(text)
    if not cleaned:
        return None

    negative = cleaned.startswith("负") or cleaned.startswith("負")
    if negative:
        cleaned = cleaned[1:]

    cleaned = _drop_label_prefix(cleaned)
    if not cleaned:
        return None

    # Split the yuan part from the jiao/fen tail at 圆 / 元. Without that
    # marker, a tail starting at 角 / 分 means the yuan part is simply zero.
    yuan_text = cleaned
    tail_text = ""
    for marker in ("圆", "元", "園"):
        if marker in cleaned:
            yuan_text, _, tail_text = cleaned.partition(marker)
            break
    else:
        if "角" in cleaned or "分" in cleaned:
            yuan_text, tail_text = "", cleaned

    yuan = _parse_integer(yuan_text)
    if yuan is None:
        return None

    cents = _parse_fraction(tail_text) if tail_text else 0
    if cents is None:
        return None

    amount = Decimal(yuan) + (Decimal(cents) / Decimal(100))
    if amount < 0 or amount >= Decimal("1000000000000"):
        return None
    amount = amount.quantize(Decimal("0.01"))
    return -amount if negative else amount


_UPPER_CHARS = "".join(_DIGITS) + "".join(_SMALL_UNITS) + "".join(_BIG_UNITS)
_UPPER_AMOUNT_RE = re.compile(
    rf"[{_UPPER_CHARS}]{{1,}}[圆元園](?:[{_UPPER_CHARS}]角)?(?:[{_UPPER_CHARS}]分)?"
)
_TOTAL_LABEL_RE = re.compile(r"价税合计|價稅合計|合计|合計|大写|大寫")


def find_upper_amount(*texts: Optional[str]) -> Optional[Decimal]:
    """Locate the uppercase total inside OCR text and parse it.

    Used as an independent witness for 价税合计: the uppercase form is written
    out by the issuer, so it cannot be confused with the tax column the way a
    digit can.

    When several amount-like phrases appear, the one standing next to a
    「价税合计 / 大写」 label wins; failing that the largest value is taken,
    because the gross total is the biggest number an invoice spells out.
    """
    candidates: list[tuple[Decimal, bool]] = []
    for text in texts:
        if not text:
            continue
        for raw_line in str(text).splitlines():
            matches = list(_UPPER_AMOUNT_RE.finditer(raw_line))
            if not matches:
                continue
            labelled = bool(_TOTAL_LABEL_RE.search(raw_line))
            for match in matches:
                amount = parse_rmb_upper(match.group(0))
                if amount is not None and amount > 0:
                    candidates.append((amount, labelled))

    if not candidates:
        return None

    labelled = [amount for amount, has_label in candidates if has_label]
    pool = labelled or [amount for amount, _ in candidates]
    distinct = {amount for amount in pool}
    if len(distinct) > 1:
        # Several conflicting spellings: the gross total is the largest, but the
        # caller may still be looking at a genuinely ambiguous page.
        return max(distinct)
    return pool[0]
