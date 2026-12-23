"""Whether two texts, units or items are the same."""

from stickler.invoices import InvoiceLine


def _tidy(text: str) -> str:
    return " ".join(text.split()).casefold()


def same_text(first: str, second: str) -> bool:
    return _tidy(first) == _tidy(second)


def same_unit(first: str, second: str) -> bool:
    return _tidy(first).removesuffix("s") == _tidy(second).removesuffix("s")


def same_item(first: InvoiceLine, second: InvoiceLine) -> bool:
    if _tidy(first.item_code) or _tidy(second.item_code):
        return same_text(first.item_code, second.item_code)
    return same_text(first.description, second.description)
