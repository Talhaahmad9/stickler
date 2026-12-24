"""The ways of finding a line's clause. A method is a name and a search."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from search.embed import Embedder
from search.meaning import ranker
from stickler.contracts import Clause
from stickler.invoices import InvoiceLine

# For each line number: its clauses, best first, or None for all of those in
# force, in no order.
Ranking = Mapping[int, Sequence[Clause] | None]
Search = Callable[[Sequence[Clause], Sequence[InvoiceLine]], Ranking]


@dataclass(frozen=True)
class Method:
    name: str
    # Makes the search, given what embeds and the form of clause text to use.
    search: Callable[[Embedder, str], Search]


def show_all(clauses: Sequence[Clause], lines: Sequence[InvoiceLine]) -> Ranking:
    return {line.line_number: None for line in lines}


def _meaning(name: str, top: int) -> Method:
    return Method(name, lambda embedder, form: ranker(embedder, form, top))


BASELINE = Method("baseline", lambda embedder, form: show_all)
METHODS = {
    method.name: method
    for method in (BASELINE, _meaning("meaning", 10), _meaning("meaning-5", 5))
}
