"""Whether a clause's own text backs up what the AI said about it."""

import re
from dataclasses import dataclass
from decimal import Decimal

from stickler.contracts import REPLACES, AgreedTerms, Clause
from stickler.matching import same_unit

# A full stop, ! or ? before a space or the end. The stop in "32.00" is neither.
_SENTENCE_END = re.compile(r"[.!?](?= |$)")
# Everything that hangs together as one number: "132.00", ".50", "32 000".
_RUN = re.compile(r"\.?\d(?:(?:[\d.,]|(?<=\d) (?=\d))*\d)?")
# The forms that are read: 1250, 1250.00 and 1,250.00.
_NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
# "USD", "US$" or "$" right before a number. A letter before them ("A$") means no.
_DOLLARS = re.compile(r"(?<![^\W\d_])(?:USD|US\$|\$) ?$")
# Any currency sign or code, in any country's money. "US$" is one, not two.
_CURRENCY = re.compile(
    r"US\$|[$£€]|(?<![^\W\d_])(?:USD|EUR|GBP|CAD|AUD)(?![^\W\d_])", re.IGNORECASE
)
# All that may stand between a price and its unit: "per", "for one", "/".
_PRICE_LINK = re.compile(
    r"(?: ?/ ?| )(?:(?:per|a|an|each|every|for|one) ){0,2}", re.IGNORECASE
)
# The wordings that may come right before a volume threshold.
_FROM = re.compile(r"\b(?:from|at least) $", re.IGNORECASE)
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
    before: str  # its sentence up to the number
    after: str  # the rest of its sentence


def proof_holds(terms: AgreedTerms, clause: Clause) -> bool:
    if terms.quote is None or terms.unit is None or terms.unit_price is None:
        return False
    text = _one_spaced(clause.text)
    # A discount or surcharge could change the amount.
    if "%" in text:
        return False
    numbers = _numbers(text)
    return (
        _quote_holds(_one_spaced(terms.quote), text, terms.unit, terms.unit_price)
        and _no_second_unit(numbers, terms.unit)
        and _volume_holds(numbers, terms, terms.unit, terms.unit_price)
        and _conversion_holds(numbers, terms, terms.unit)
        and _no_other_dollars(numbers, terms)
        and _no_other_currency(text, numbers)
    )


def stating_sentence(text: str, unit: str, price: Decimal) -> str | None:
    """The first sentence that states this price with this unit, to quote."""
    for sentence in _sentences(text):
        if opening := REPLACES.match(sentence):
            sentence = sentence[opening.end() :]
        if any(_is_price(number, unit, price) for number in _numbers(sentence)):
            return sentence
    return None


def dollar_sentence(text: str) -> str | None:
    """The first sentence with a dollar amount. A clause without one sets no price."""
    for sentence in _sentences(text):
        if any(number.is_dollars for number in _numbers(sentence)):
            return sentence
    return None


def _sentences(text: str) -> list[str]:
    """Each with its full stop."""
    return re.split(r"(?<=[.!?]) ", _one_spaced(text))


def _one_spaced(text: str) -> str:
    return " ".join(text.split())


def _numbers(text: str) -> list[Number]:
    return [
        Number(
            value=_value(run.group()),
            is_dollars=bool(_DOLLARS.search(sentence[: run.start()])),
            before=sentence[: run.start()],
            after=sentence[run.end() :],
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


def _after_price_unit(number: Number, unit: str) -> list[str] | None:
    """The words after a price's unit, or None if the unit isn't next to it."""
    link = _PRICE_LINK.match(number.after)
    if link is None:
        return None
    words = _words(number.after[link.end() :])
    return words[len(unit.split()) :] if _is_unit_at(words, 0, unit) else None


def _is_price(number: Number, unit: str, price: Decimal) -> bool:
    return (
        number.is_dollars
        and number.value == price
        and _after_price_unit(number, unit) is not None
    )


def _no_second_unit(numbers: list[Number], unit: str) -> bool:
    """No "per pallet per day" or "per pallet or per day"."""
    return not any(
        word.casefold() == "per"
        for number in numbers
        if number.is_dollars
        for word in (_after_price_unit(number, unit) or [])[:2]
    )


def _is_threshold(number: Number, unit: str) -> bool:
    """ "10 or more pallets", "10 pallets or more", "from" or "at least 10 pallets"."""
    if number.is_dollars or not number.after.startswith(" "):
        return False
    words = [word.casefold() for word in _words(number.after)]
    size = len(unit.split())
    if words[:2] == ["or", "more"]:
        return _is_unit_at(words, 2, unit)
    if not _is_unit_at(words, 0, unit):
        return False
    return words[size : size + 2] == ["or", "more"] or bool(_FROM.search(number.before))


def _comes_just_before(number: Number, unit: str) -> bool:
    """At most two words between the unit and the number: "One day is 8"."""
    words = _words(number.before)
    last_start = len(words) - len(unit.split())
    return any(
        start >= 0 and _is_unit_at(words, start, unit)
        for start in range(last_start - 2, last_start + 1)
    )


def _is_whole(quote: str, text: str) -> bool:
    """Whether the quote is in the text without cutting a word or number."""
    starts = (found.start() for found in re.finditer(f"(?={re.escape(quote)})", text))
    return any(
        not _INSIDE.match(text, start) and not _INSIDE.match(text, start + len(quote))
        for start in starts
    )


def _quote_holds(quote: str, text: str, unit: str, price: Decimal) -> bool:
    return _is_whole(quote, text) and any(
        _is_price(number, unit, price) for number in _numbers(quote)
    )


def _volume_holds(
    numbers: list[Number], terms: AgreedTerms, unit: str, unit_price: Decimal
) -> bool:
    threshold, price = terms.volume_threshold, terms.volume_price
    if threshold is None or price is None:
        return True
    threshold_written = any(
        number.value == threshold and _is_threshold(number, unit) for number in numbers
    )
    price_written = any(_is_price(number, unit, price) for number in numbers)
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
        and _comes_just_before(number, conversion.other_unit)
        for number in numbers
    )


def _no_other_dollars(numbers: list[Number], terms: AgreedTerms) -> bool:
    """A dollar amount nobody accounts for may be a price the AI left out."""
    known = [p for p in (terms.unit_price, terms.volume_price) if p is not None]
    return all(number.value in known for number in numbers if number.is_dollars)


def _no_other_currency(text: str, numbers: list[Number]) -> bool:
    """A fee in "EUR 5.00" or "5.00 USD" isn't read, so it could be a missed price."""
    # Each dollar number has exactly one sign or code right before it.
    return len(_CURRENCY.findall(text)) == sum(number.is_dollars for number in numbers)
