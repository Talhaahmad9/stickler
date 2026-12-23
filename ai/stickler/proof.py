"""Whether a clause's own text backs up what the AI said about it."""

import re
from dataclasses import dataclass
from decimal import Decimal

from stickler.contracts import AgreedTerms, Clause
from stickler.matching import same_unit

# A full stop, ! or ? before a space or the end. The stop in "32.00" is neither.
_SENTENCE_END = re.compile(r"[.!?](?= |$)")
# Everything that hangs together as one number: "132.00", ".50", "32 000".
_RUN = re.compile(r"\.?\d(?:(?:[\d.,]|(?<=\d) (?=\d))*\d)?")
# The forms that are read: 1250, 1250.00 and 1,250.00.
_NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
# "USD" or "$" right before a number.
_DOLLARS = re.compile(r"(?:(?<![A-Za-z])USD|\$) ?$")
# A place inside a word ("pallet-day") or a number ("32.00"), where no quote may
# start or end.
_INSIDE = re.compile(
    r"(?<=\w)(?=\w)|(?<=\w)(?=[-/]\w)|(?<=\w[-/])(?=\w)"
    r"|(?<=\d)(?=[.,]\d)|(?<=\d[.,])(?=\d)"
)
# Punctuation around a word.
_EDGES = re.compile(r"^\W+|\W+$")


@dataclass(frozen=True)
class Number:
    """A number in a text, with what is around it."""

    value: Decimal | None  # None if it is written in a way that proves nothing
    is_dollars: bool
    after: str  # the rest of its sentence
    sentence: str


def proof_holds(terms: AgreedTerms, clause: Clause) -> bool:
    if terms.quote is None or terms.unit is None or terms.unit_price is None:
        return False
    text = _one_spaced(clause.text)
    numbers = _numbers(text)
    return (
        _quote_holds(_one_spaced(terms.quote), text, terms.unit, terms.unit_price)
        and _volume_holds(numbers, terms, terms.unit, terms.unit_price)
        and _conversion_holds(numbers, terms, terms.unit)
        and _no_other_dollars(numbers, terms)
    )


def _one_spaced(text: str) -> str:
    return " ".join(text.split())


def _numbers(text: str) -> list[Number]:
    return [
        Number(
            value=_value(run.group()),
            is_dollars=bool(_DOLLARS.search(sentence[: run.start()])),
            after=sentence[run.end() :],
            sentence=sentence,
        )
        for sentence in _SENTENCE_END.split(text)
        for run in _RUN.finditer(sentence)
    ]


def _value(written: str) -> Decimal | None:
    if not _NUMBER.fullmatch(written):
        return None
    return Decimal(written.replace(",", ""))


def _words(text: str) -> list[str]:
    return [_EDGES.sub("", word) for word in text.split()]


def _is_unit_at(words: list[str], start: int, unit: str) -> bool:
    size = len(unit.split())
    return same_unit(" ".join(words[start : start + size]), unit)


def _unit_follows(number: Number, unit: str) -> bool:
    """At most two words between, none of them with a digit."""
    words = _words(number.after)
    return any(
        _is_unit_at(words, skipped, unit)
        and not re.search(r"\d", " ".join(words[:skipped]))
        for skipped in range(3)
    )


def _mentions(sentence: str, unit: str) -> bool:
    words = _words(sentence)
    return any(_is_unit_at(words, start, unit) for start in range(len(words)))


def _is_whole(quote: str, text: str) -> bool:
    """Whether the quote is in the text without cutting a word or number."""
    starts = (found.start() for found in re.finditer(f"(?={re.escape(quote)})", text))
    return any(
        not _INSIDE.match(text, start) and not _INSIDE.match(text, start + len(quote))
        for start in starts
    )


def _quote_holds(quote: str, text: str, unit: str, price: Decimal) -> bool:
    return _is_whole(quote, text) and any(
        number.is_dollars and number.value == price and _unit_follows(number, unit)
        for number in _numbers(quote)
    )


def _volume_holds(
    numbers: list[Number], terms: AgreedTerms, unit: str, unit_price: Decimal
) -> bool:
    threshold, price = terms.volume_threshold, terms.volume_price
    if threshold is None or price is None:
        return True
    threshold_written = any(
        not number.is_dollars
        and number.value == threshold
        and _unit_follows(number, unit)
        for number in numbers
    )
    price_written = any(n.is_dollars and n.value == price for n in numbers)
    # A volume price that is not lower means the two prices were swapped.
    return threshold_written and price_written and price < unit_price


def _conversion_holds(numbers: list[Number], terms: AgreedTerms, unit: str) -> bool:
    conversion = terms.conversion
    if conversion is None:
        return True
    return any(
        not number.is_dollars
        and number.value == conversion.factor
        and _unit_follows(number, unit)
        and _mentions(number.sentence, conversion.other_unit)
        for number in numbers
    )


def _no_other_dollars(numbers: list[Number], terms: AgreedTerms) -> bool:
    """A dollar amount nobody accounts for may be a price the AI left out."""
    known = [p for p in (terms.unit_price, terms.volume_price) if p is not None]
    return all(number.value in known for number in numbers if number.is_dollars)
