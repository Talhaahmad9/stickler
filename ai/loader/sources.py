"""What a person types when adding a contract. The rest is read from the PDFs."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Source:
    contract_id: str
    supplier: str
    customer: str
    contract_file: str
    amendment_files: tuple[str, ...]


def _source(contract_id: str, supplier: str, slug: str, amendments: int) -> Source:
    return Source(
        contract_id,
        supplier,
        "Ostermere Kitchens",
        f"{slug}-contract.pdf",
        tuple(f"{slug}-amendment-{n}.pdf" for n in range(1, amendments + 1)),
    )


SOURCES = (
    _source("SH-OK", "Skelderwick Haulage", "skelderwick", 3),
    _source("QB-OK", "Quarnfold Boards", "quarnfold", 2),
    _source("TF-OK", "Tolverrick Fixings", "tolverrick", 3),
    _source("RW-OK", "Ravelstrand Waste", "ravelstrand", 2),
)
