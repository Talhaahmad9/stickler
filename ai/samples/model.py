"""Turns a supplier's TOML source into its numbered clauses."""

import itertools
import tomllib
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

TERM_START, TERM_END = date(2026, 1, 1), date(2026, 12, 31)
CUSTOMER = "Ostermere Kitchens"
SUPPLIERS = ("skelderwick", "quarnfold", "tolverrick", "ravelstrand")
_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"  # no I or O, which read as 1 and 0


@dataclass(frozen=True)
class Offer:
    """What one price clause sells, before it is put into words."""

    service: str
    billing: str
    code: str | None
    unit: str
    price: Decimal
    volume: tuple[str, Decimal] | None  # threshold and price
    conversion: tuple[str, str] | None  # other unit and factor
    notes: str
    pattern: int


@dataclass(frozen=True)
class SampleClause:
    number: str
    heading: str
    text: str
    valid_from: date = TERM_START
    replaces: str | None = None  # a clause ID
    offer: Offer | None = None
    quote: str | None = None


@dataclass(frozen=True)
class Section:
    label: str
    title: str
    clauses: tuple[SampleClause, ...]


@dataclass(frozen=True)
class Document:
    file: str
    title: str
    intro: str
    sections: tuple[Section, ...]


@dataclass(frozen=True)
class Supplier:
    id: str
    slug: str
    name: str
    title: str
    schedule: tuple[Section, ...]
    contract: Document
    amendments: tuple[tuple[date, Document], ...]


def _money(source: dict[str, Any], amount: Decimal) -> str:
    return str(source["money"].format(f"{amount:,}"))


def _word(source: dict[str, Any], offer: Offer) -> tuple[str, str]:
    """The clause text for an offer, and the words in it that prove the price."""
    patterns = source["patterns"]
    unit = offer.unit
    sentence = patterns[offer.pattern % len(patterns)].format(
        service=offer.service,
        Service=offer.service[0].upper() + offer.service[1:],
        code=offer.code,
        price=_money(source, offer.price),
        unit=unit,
    )
    head, rest = sentence.split("[")
    quote, tail = rest.split("]")
    parts = [head + quote + tail]
    if offer.conversion:
        other, factor = offer.conversion
        parts.append(f"One {other} is {factor} {unit}s.")
    if offer.volume:
        threshold, price = offer.volume
        volumes = source["volume_patterns"]
        parts.append(
            volumes[offer.pattern % len(volumes)].format(
                t=threshold, unit=unit, units=f"{unit}s", price=_money(source, price)
            )
        )
    if offer.notes:
        parts.append(offer.notes)
    return " ".join(parts), quote


def _offers(source: dict[str, Any], family: dict[str, Any]) -> list[tuple[int, Any]]:
    """One (first option index, (heading, offer)) for each mix of the options."""
    names = family["axes"]
    base = Decimal(family["base"])
    offers = []
    mixes = itertools.product(*(list(enumerate(source["axes"][n])) for n in names))
    for i, mix in enumerate(mixes):
        options = {name: option for name, (_, option) in zip(names, mix, strict=True)}
        price = base + sum(Decimal(o["add"]) for o in options.values())

        volume = None
        rule = family.get("volume")
        if rule and i % rule.get("every", 4) == 1:
            volume = (rule["threshold"], price - Decimal(rule["off"]))
        conversion = None
        rule = family.get("conversion")
        if rule and i % rule.get("every", 1) == 0:
            conversion = (rule["other"], rule["factor"])

        notes = family["notes"]
        detail = family.get("detail", "").format(**options)
        offer = Offer(
            service=family["service"].format(**options),
            billing=family["billing"].format(**options),
            code=family["code"].format(**options) if "code" in family else None,
            unit=family["unit"],
            price=price,
            volume=volume,
            conversion=conversion,
            notes=" ".join(filter(None, [detail, notes[i % len(notes)]])),
            pattern=i,
        )
        heading = family["heading"].format(**options)
        offers.append((mix[0][0], (heading[0].upper() + heading[1:], offer)))
    return offers


def _general(source: dict[str, Any]) -> tuple[Section, ...]:
    sections = []
    for s, section in enumerate(source["general"], 1):
        ids = {"section": s, "letter": _LETTERS[s - 1]}
        clauses = tuple(
            SampleClause(
                number=source["general_number"].format(n=n, **ids),
                heading=clause["h"],
                text=clause["t"],
            )
            for n, clause in enumerate(section["clauses"], 1)
        )
        label = source["general_number"].rsplit("{n", 1)[0].format(**ids).rstrip(".-")
        sections.append(Section(label, section["heading"], clauses))
    return tuple(sections)


def _schedule(source: dict[str, Any]) -> tuple[Section, ...]:
    sections = []
    first = len(source["general"]) + 1
    for f, family in enumerate(source["family"]):
        ids = {"section": first + f, "letter": _LETTERS[first + f - 1], "part": f + 2}
        counts: dict[int, int] = {}
        clauses = []
        for group, (heading, offer) in _offers(source, family):
            sub = group + 1
            # Only a three level number restarts for each option of the first list.
            key = sub if "{sub}" in source["price_number"] else 0
            counts[key] = counts.get(key, 0) + 1
            number = source["price_number"].format(sub=sub, n=counts[key], **ids)
            text, quote = _word(source, offer)
            clauses.append(
                SampleClause(number, heading, text, offer=offer, quote=quote)
            )
        template = source["price_number"].split("{sub}")[0].split("{n")[0]
        label = template.format(**ids).rstrip(".-")
        sections.append(Section(label, family["title"], tuple(clauses)))
    return tuple(sections)


def _amend(
    source: dict[str, Any],
    latest: dict[str, SampleClause],
    change: dict[str, Any],
    number: str,
    start: date,
) -> SampleClause:
    named = change["clause"]
    old = latest[named]
    assert old.offer is not None
    by = Decimal(change["by"])
    volume = old.offer.volume
    if change.get("drop_volume"):
        if volume is None:
            raise ValueError(f"{source['id']} {named} has no volume price to drop")
        volume = None
    elif volume:
        volume = (volume[0], volume[1] + by)
    offer = replace(
        old.offer,
        price=old.offer.price + by,
        volume=volume,
        pattern=old.offer.pattern + 1,
    )
    text, quote = _word(source, offer)
    return SampleClause(
        number=number,
        heading=old.heading,
        text=f"Clause {named} is replaced by: {text}",
        valid_from=start,
        replaces=f"{source['id']}/{old.number}",
        offer=offer,
        quote=quote,
    )


def load(path: Path) -> Supplier:
    source = tomllib.loads(path.read_text(encoding="utf-8"))
    slug = source["slug"]
    file = f"{slug}-contract.pdf"
    general, schedule = _general(source), _schedule(source)
    latest = {c.number: c for section in schedule for c in section.clauses}
    amendments = []
    for k, amendment in enumerate(source["amendment"], 1):
        start, name = amendment["from"], f"{slug}-amendment-{k}.pdf"
        clauses = []
        for i, change in enumerate(amendment["changes"], 1):
            new = _amend(source, latest, change, f"A{k}.{i}", start)
            latest[change["clause"]] = new
            clauses.append(new)
        section = Section("", "", tuple(clauses))
        title = f"Amendment No. {k} to the {source['title']}"
        document = Document(name, title, amendment["intro"], (section,))
        amendments.append((start, document))
    return Supplier(
        id=source["id"],
        slug=slug,
        name=source["supplier"],
        title=source["title"],
        schedule=schedule,
        contract=Document(
            file, source["title"], source["preamble"], general + schedule
        ),
        amendments=tuple(amendments),
    )
