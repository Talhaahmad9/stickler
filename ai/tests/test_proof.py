from datetime import date
from decimal import Decimal

import pytest

from stickler.contracts import AgreedTerms, Clause
from stickler.proof import proof_holds, stating_sentence

PRICE = "USD 32.00 per pallet"
VOLUME = (
    f"{PRICE}. Where 10 or more pallets are invoiced, USD 29.50 per pallet applies."
)
TIERED = {"volume_threshold": "10", "volume_price": "29.50"}
BY_DAY = {
    "quote": "USD 40.00 per hour",
    "unit": "hour",
    "unit_price": "40.00",
    "conversion": {"other_unit": "day", "factor": "8"},
}


def holds(text: str, **terms: object) -> bool:
    agreed = AgreedTerms.model_validate(
        {
            "clause_id": "1",
            "quote": PRICE,
            "unit": "pallet",
            "unit_price": "32.00",
            **terms,
        }
    )
    clause = Clause(
        id="1",
        contract_id="SH-OK",
        number="1",
        page=1,
        text=text,
        valid_from=date(2026, 1, 1),
    )
    return proof_holds(agreed, clause)


# 1. The quote starts and ends on whole words and numbers


def test_the_quote_ignores_spacing() -> None:
    assert holds("Charged at USD  32.00 per\npallet.")


@pytest.mark.parametrize(
    ("text", "quote"),
    [
        (PRICE, "SD 32.00 per pallet"),
        (PRICE, "usd 32.00 per pallet"),
        (f"{PRICE}s only", PRICE),
        (f"{PRICE}-day", PRICE),
        (f"{PRICE}/day", PRICE),
    ],
)
def test_the_quote_cannot_cut_a_word_or_number(text: str, quote: str) -> None:
    assert not holds(text, quote=quote)


def test_the_quote_cannot_start_inside_a_number() -> None:
    text = f"{PRICE}. Also {PRICE}."

    assert not holds(text, quote=f"00 per pallet. Also {PRICE}")


# 2. Prices are written as US dollars


@pytest.mark.parametrize(
    "written", ["USD 32.00", "USD32.00", "$32.00", "$ 32", "US$32.00"]
)
def test_a_price_in_dollars(written: str) -> None:
    text = f"{written} per pallet"

    assert holds(text, quote=text)


@pytest.mark.parametrize("written", ["32.00", "EUR 32.00", "32.00 USD", "XUSD 32"])
def test_a_price_not_in_dollars(written: str) -> None:
    text = f"{written} per pallet"

    assert not holds(text, quote=text)


# 3 and 4. The quote has the price with its unit next to it


@pytest.mark.parametrize(
    "text",
    [
        "USD 32.00 per pallet",
        "USD 32.00 for each pallet",
        "USD 32.00/pallet",
        "USD 32.00 per Pallets",
    ],
)
def test_the_unit_is_next_to_the_price(text: str) -> None:
    assert holds(text, quote=text)


@pytest.mark.parametrize(
    "text",
    [
        "USD 32.00 per 100 pallets",
        "USD 32.00 per box",
        "USD 32.00 for each full pallet",
        "USD 32.00. Pallet rates",
        "USD 32.00 per half-pallet",
        "Per pallet: USD 32.00",
    ],
)
def test_the_unit_is_not_next_to_the_price(text: str) -> None:
    assert not holds(text, quote=text)


def test_the_quote_itself_needs_the_price() -> None:
    assert not holds(f"Pallet delivery is {PRICE}", quote="Pallet delivery is")


def test_a_unit_of_two_words() -> None:
    text = "USD 32.00 per pallet space"

    assert holds(text, quote=text, unit="pallet space")


# 5. The volume threshold


def test_a_threshold_with_its_unit() -> None:
    assert holds(VOLUME, **TIERED)


@pytest.mark.parametrize(
    "words", ["10 boxes", "USD 10 pallets", "ten pallets", "10. Pallets"]
)
def test_a_threshold_without_proof(words: str) -> None:
    text = f"{PRICE}. From {words} it is USD 29.50 per pallet, or USD 10."

    assert not holds(text, **TIERED)


# 6. The conversion


@pytest.mark.parametrize("sentence", ["One day is 8 hours.", "1 day = 8 hours."])
def test_a_conversion(sentence: str) -> None:
    assert holds(f"USD 40.00 per hour. {sentence}", **BY_DAY)


@pytest.mark.parametrize(
    "rest",
    [
        "A shift is 8 hours. One day counts.",
        "One day is 8 boxes.",
        "One day is USD 8 hours.",
        "One workday is 8 hours.",
    ],
)
def test_a_conversion_without_proof(rest: str) -> None:
    assert not holds(f"USD 40.00 per hour. {rest}", **BY_DAY)


# 7. The volume price is a lower dollar amount


def test_swapped_prices() -> None:
    swapped = {"unit_price": "29.50", "volume_price": "32.00"}
    text = "USD 29.50 per pallet from 10 pallets, else USD 32.00 per pallet"

    assert not holds(
        text, quote="USD 29.50 per pallet", volume_threshold="10", **swapped
    )


@pytest.mark.parametrize(
    "volume", ["29.50 per pallet applies", "USD 32.00 per pallet applies"]
)
def test_a_volume_price_that_is_no_lower_dollar_amount(volume: str) -> None:
    text = f"{PRICE}. From 10 pallets {volume}."
    price = "32.00" if "32.00" in volume else "29.50"

    assert not holds(text, volume_threshold="10", volume_price=price)


# 8. No other dollar amounts


def test_a_volume_price_left_out() -> None:
    assert not holds(VOLUME)


@pytest.mark.parametrize("amount", ["USD 5.00", "$32 000", "USD 32,00", "USD .50"])
def test_another_dollar_amount(amount: str) -> None:
    assert not holds(f"{PRICE}. A fee of {amount} applies.")


def test_the_same_amount_twice() -> None:
    assert holds(f"{PRICE}. The rate of $32 is fixed.")


# 9. Numbers that prove nothing


@pytest.mark.parametrize("written", ["32 000", "32,00", ".50", "132.00", "32.005"])
def test_a_number_that_proves_nothing(written: str) -> None:
    text = f"USD {written} per pallet"

    for price in ("32", "000", "50"):
        assert not holds(text, quote=text, unit_price=price)


def test_a_threshold_split_by_a_space_proves_nothing() -> None:
    text = f"{PRICE}. From 1 000 pallets USD 29.50 per pallet."

    assert not holds(text, volume_threshold="1", volume_price="29.50")


def test_a_thousands_comma_is_read() -> None:
    text = "USD 1,250.00 per pallet"

    assert holds(text, quote=text, unit_price="1250")


# Only the listed wordings are accepted; everything else goes to a person


def holds_tiered(wording: str) -> bool:
    return holds(f"{PRICE}. {wording}, USD 29.50 per pallet applies.", **TIERED)


@pytest.mark.parametrize(
    "text",
    [
        "USD 32.00 a pallet",
        "USD 32.00 an pallet",
        "USD 32.00 each pallet",
        "USD 32.00 every pallet",
        "USD 32.00 for one pallet",
        "USD 32.00 / pallet",
        "USD 32.00 Per pallet",
    ],
)
def test_a_listed_word_between_price_and_unit(text: str) -> None:
    assert holds(text, quote=text)


@pytest.mark.parametrize(
    "text",
    [
        "USD 32.00 per half pallet",
        "USD 32.00 per empty pallet",
        "USD 32.00 pallet-wise per pallet",
        "USD 32.00-pallet",
    ],
)
def test_another_word_between_price_and_unit(text: str) -> None:
    assert not holds(text, quote=text)


@pytest.mark.parametrize(
    "text",
    [
        "USD 32.00 per pallet per day",
        "USD 32.00 per pallet or per day",
        "USD 32.00 per pallet (per day)",
    ],
)
def test_a_second_unit(text: str) -> None:
    assert not holds(text, quote=text)
    # The AI can stop its quote before "per day".
    assert not holds(text)


def test_a_second_unit_on_the_volume_price() -> None:
    text = f"{PRICE}. From 10 pallets USD 29.50 per pallet per day."

    assert not holds(text, **TIERED)


def test_per_in_the_next_sentence_is_fine() -> None:
    assert holds(f"{PRICE}. Per day rates do not apply.")


@pytest.mark.parametrize("volume", ["USD 29.50 per box", "USD 29.50 applies"])
def test_a_volume_price_without_its_unit(volume: str) -> None:
    assert not holds(f"{PRICE}. From 10 pallets {volume}.", **TIERED)


@pytest.mark.parametrize(
    "wording",
    [
        "Where 10 or more pallets are invoiced",
        "For 10 pallets or more",
        "Orders from 10 pallets",
        "From 10 pallets",
        "With at least 10 pallets",
    ],
)
def test_a_listed_threshold(wording: str) -> None:
    assert holds_tiered(wording)


@pytest.mark.parametrize(
    "wording",
    [
        "For more than 10 pallets",
        "For up to 10 pallets",
        "For 10 pallets",
        "For 10 or more full pallets",
    ],
)
def test_another_threshold(wording: str) -> None:
    assert not holds_tiered(wording)


@pytest.mark.parametrize(
    ("rest", "other_unit"),
    [
        ("A week is 5 days and a day is 8 hours.", "week"),
        ("8 hours make one day.", "day"),
    ],
)
def test_the_other_unit_is_not_just_before_the_factor(
    rest: str, other_unit: str
) -> None:
    conversion = {"other_unit": other_unit, "factor": "8"}
    terms = {**BY_DAY, "conversion": conversion}

    assert not holds(f"USD 40.00 per hour. {rest}", **terms)


def test_the_right_unit_in_the_same_sentence_still_converts() -> None:
    text = "USD 40.00 per hour. A week is 5 days and a day is 8 hours."

    assert holds(text, **BY_DAY)


@pytest.mark.parametrize("written", ["A$32.00", "C$32.00", "AUS$32.00"])
def test_another_countrys_dollar(written: str) -> None:
    text = f"{written} per pallet"

    assert not holds(text, quote=text)


@pytest.mark.parametrize(
    "rest", ["A 5% discount applies.", "A surcharge of 2.5 % applies."]
)
def test_a_percentage(rest: str) -> None:
    assert not holds(f"{PRICE}. {rest}")


# 10. Every currency sign or code belongs to a US dollar price


@pytest.mark.parametrize(
    "fee",
    [
        "EUR 5.00",
        "5.00 EUR",
        "5.00 USD",
        "A$5.00",
        "AUS$5.00",
        "£5",
        "€ 5",
        "5 GBP",
        "CAD 5.00",
        "AUD5.00",
        "eur 5.00",
        "5.00 $",
    ],
)
def test_a_fee_in_another_form(fee: str) -> None:
    assert not holds(f"{PRICE}. A fee of {fee} applies.")


def test_a_volume_price_with_the_code_after_it() -> None:
    assert not holds(f"{PRICE}. From 10 pallets 29.50 USD per pallet.")


def test_a_code_with_no_price() -> None:
    assert not holds(f"{PRICE}. All prices are in USD.")


@pytest.mark.parametrize("written", ["US$32.00", "USD32.00", "$32.00"])
def test_a_currency_written_once_counts_once(written: str) -> None:
    assert holds(f"{PRICE}. The rate of {written} is fixed.")


def test_a_code_inside_a_word_is_not_a_code() -> None:
    assert holds(f"{PRICE}. Arranged by the EUROPEAN CADET office.")


# Code picks the quote


@pytest.mark.parametrize(
    ("text", "quote"),
    [
        (f"Item 4.1. Charged at {PRICE}. Later {PRICE}.", f"Charged at {PRICE}."),
        (f"Clause 4.2.12 is replaced by: Charged at {PRICE}.", f"Charged at {PRICE}."),
        (f"Charged at\n{PRICE}", f"Charged at {PRICE}"),
        ("Charged at USD 32.00 per box.", None),
        ("Charged at USD 31.00 per pallet.", None),
    ],
)
def test_the_first_sentence_that_states_the_price(text: str, quote: str | None) -> None:
    assert stating_sentence(text, "pallet", Decimal("32.00")) == quote
