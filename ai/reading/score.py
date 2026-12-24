"""uv run --env-file .env.local python -m reading.score [--again] [NUMBER ...]

Reads the tuning invoices and compares them with their answer key. This is the
only code that opens the key, and nothing from it goes to the code that reads.
"""

import json
import os
import sys
import time
from collections.abc import Callable, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg

from llm.call import RejectedAnswer
from llm.model import KEY_SETTING, ModelCallError
from loader.__main__ import SETTING, check_url, redact
from loader.read import LoadError
from reading.read import InvoiceAnswer, UnusableInvoice, read_invoice

SAMPLES = Path(__file__).parent.parent / "samples"
INVOICES = SAMPLES / "invoices"
KEY = SAMPLES / "truth" / "tuning.json"
HEADER = ("invoice_number", "supplier", "customer", "invoice_date", "total")
NUMBERS = ("total", "quantity", "unit_price", "printed_amount")
LINE = (
    "item_code",
    "description",
    "quantity",
    "unit",
    "unit_price",
    "printed_amount",
    "service_date",
)
ROW = "{:12} {:>8} {:>5} {:>6} {:>7} {:>7} {:>7}  {:6}  {}"


def tuning(numbers: Sequence[str]) -> list[dict[str, Any]]:
    """The key's entries. Any other invoice is refused before a file is opened."""
    entries = json.loads(KEY.read_text(encoding="utf-8"))["invoices"]
    known = {entry["invoice"]["invoice_number"]: entry for entry in entries}
    if refused := [number for number in numbers if number not in known]:
        raise LoadError(f"not a tuning invoice, so not read: {', '.join(refused)}")
    return [known[number] for number in numbers] if numbers else entries


def _same(field: str, expected: str | None, read: str | None) -> bool:
    if field in NUMBERS:
        return read is not None and Decimal(read) == Decimal(str(expected))
    return (read or "") == (expected or "")


def differences(
    entry: dict[str, Any], answer: InvoiceAnswer
) -> list[tuple[int, str, str | None, str | None]]:
    """(line number or 0 for the header, field, expected, read)."""
    truth = {**entry["invoice"], "total": entry["total"]}
    read = answer.model_dump()
    found = [
        (0, field, truth[field], read[field])
        for field in HEADER
        if not _same(field, truth[field], read[field])
    ]
    # shortcut: lines are matched by position, so one missing line shifts the
    # rest. Align them if that ever makes the list hard to read.
    expected, got = truth["lines"], read["lines"]
    for number in range(1, max(len(expected), len(got)) + 1):
        if number > len(got):
            found.append((number, "line", "present", "missing"))
        elif number > len(expected):
            found.append((number, "line", "none", "extra"))
        else:
            line = {**got[number - 1], "printed_amount": got[number - 1]["amount"]}
            found += [
                (number, field, expected[number - 1][field], line[field])
                for field in LINE
                if not _same(field, expected[number - 1][field], line[field])
            ]
    return found


def score(conn: psycopg.Connection, numbers: Sequence[str], again: bool) -> None:
    entries = tuning(numbers)
    retries: list[float] = []

    def sleep(seconds: float) -> None:
        retries.append(seconds)
        time.sleep(seconds)

    listed: list[str] = []
    expected_lines = right_lines = passed = new = tokens_in = tokens_out = 0
    print(
        ROW.format(
            "invoice",
            "expected",
            "read",
            "wrong",
            "in",
            "out",
            "seconds",
            "answer",
            "check",
        )
    )
    for entry in entries:
        number = entry["invoice"]["invoice_number"]
        count = len(entry["invoice"]["lines"])
        expected_lines += count
        try:
            reading = read_invoice(
                INVOICES / entry["file"], conn, again=again, sleep=sleep
            )
        except (RejectedAnswer, UnusableInvoice) as error:
            new += isinstance(error, RejectedAnswer)
            print(ROW.format(number, count, "-", "-", "-", "-", "-", "-", error))
            listed.append(f"{number}: not read: {error}")
            continue
        record = reading.answer.record
        found = differences(entry, reading.answer.value)
        read_lines = len(reading.answer.value.lines)
        wrong_lines = {line for line, *_ in found if 0 < line <= count}
        right_lines += count - len(wrong_lines)
        passed += reading.problem is None
        new += not reading.answer.reused
        out = record.output_tokens + record.thinking_tokens
        tokens_in += record.input_tokens
        tokens_out += out
        print(
            ROW.format(
                number,
                count,
                read_lines,
                len(found),
                record.input_tokens,
                out,
                f"{record.time_ms / 1000:.1f}",
                "reused" if reading.answer.reused else "new",
                reading.problem or "passed",
            ),
            flush=True,
        )
        listed += [
            f"{number} {f'line {line}' if line else 'header'} {field}: "
            f"expected {expected!r}, read {read!r}"
            for line, field, expected, read in found
        ]
    print("\ndifferences:", *(listed or ["none"]), sep="\n  ")
    print(
        f"\n{right_lines} of {expected_lines} lines correct\n"
        f"{passed} of {len(entries)} invoices passed the check\n"
        f"{tokens_in} tokens in, {tokens_out} out (with thinking)\n"
        f"{new} new answers, {len(retries)} retries"
    )


def run(work: Callable[[psycopg.Connection, list[str], bool], None]) -> int:
    """A scoring command: invoice numbers and --again."""
    numbers = [arg for arg in sys.argv[1:] if arg != "--again"]
    try:
        tuning(numbers)  # refuse before connecting
    except LoadError as error:
        print(error, file=sys.stderr)
        return 1
    return connected(lambda conn: work(conn, numbers, "--again" in sys.argv))


def connected(work: Callable[[psycopg.Connection], None]) -> int:
    """Runs a scoring command's work on the database, with no secret in errors."""
    url = os.environ.get(SETTING, "")
    try:
        check_url(url)
        with psycopg.connect(url, autocommit=True, connect_timeout=15) as conn:
            work(conn)
    except (LoadError, ModelCallError) as error:
        print(error, file=sys.stderr)
        return 1
    except Exception as error:  # noqa: BLE001 - a traceback could show a secret
        text = redact(f"{type(error).__name__}: {error}", url)
        if key := os.environ.get(KEY_SETTING):
            text = text.replace(key, "[hidden]")
        print(text, file=sys.stderr)
        return 1
    return 0


def main() -> int:
    return run(score)


if __name__ == "__main__":
    sys.exit(main())
