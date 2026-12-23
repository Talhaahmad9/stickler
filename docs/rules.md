# Checking rules

How Stickler checks a supplier invoice against its contract. All names here are
made up: Skelderwick Haulage is the supplier, Ostermere Kitchens the customer.

## Outcomes

Every invoice line gets exactly one:

- **matches**: the charge agrees with the contract. It always names a clause.
- **overcharge**: the charge is higher than agreed. It always has a clause, an
  exact quote and an amount.
- **needs_review**: a person must decide. It always has a reason and never an
  amount.

## Before the checks

The invoice's supplier and customer must be the contract's, ignoring case and
extra spaces. Otherwise the invoice is not checked: it is an error.

## Order of checks

The first one that applies decides.

1. The line repeats an earlier line on the same invoice (same item code,
   description, quantity, unit, unit price and service date): needs_review,
   `duplicate`. The first copy is checked normally. The printed amount is
   ignored: a delivery billed twice is suspicious even when the totals differ.
   Item codes, descriptions and units are compared as under "Items and units":
   ignoring case and extra spaces, and one final "s" on units. Numbers are
   compared by value, so 4 equals 4.0.
2. The contract was not in force on the line's service date: needs_review,
   `no_valid_price`.
3. No clause covers the line: needs_review, `no_clause`.
4. The proof does not hold (see "Proof"): needs_review, `proof_failed`.
5. The units differ and the clause gives no conversion: needs_review,
   `unit_unclear`.
6. Otherwise compare the amounts: overcharge or matches.

## Proof

The proof catches a number the AI made up, swapped or left out. It holds only if
all of these are true:

- The AI names a clause it was shown.
- The quote is in the clause and starts and ends on whole words and whole
  numbers: "2.00 per pallet" is not a quote from "USD 32.00 per pallet".
  Differences in spacing and line breaks don't count. Any other difference does.
- A price only counts when written in US dollars, with "USD" or "$" directly
  before the number. The 1 in "1 July" never proves a price.
- The quote itself has the unit price with the agreed unit next to it, as in
  "USD 32.00 per pallet".
- The volume threshold is a number in the clause that is not a dollar amount,
  with the agreed unit next to it, as in "10 or more pallets".
- The conversion factor is a number that is not a dollar amount, with the agreed
  unit next to it, and the other unit is a whole word in the same sentence, as in
  "One day is 8 hours".
- The volume price is a dollar amount in the clause and is lower than the unit
  price.
- Every dollar amount in the clause is either the unit price or the volume price.
  A clause with other dollar amounts goes to a person.

**Next to** means: in the same sentence, the unit follows the number with at most
two other words between them, and none of those words contains a digit. So "USD
32.00 per 100 pallets" does not prove a price per pallet. Units are compared as
under "Items and units". A full stop inside a number does not end a sentence.

Only numbers written in digits count: "ten pallets" doesn't prove 10. Numbers are
compared by value, so "USD 1,250.00" proves 1250. "32 000", "32,00" and ".50"
prove nothing.

## What a needs_review result shows

- `unit_unclear` shows the clause and the quote.
- `proof_failed` shows only the clause. An unproven quote is never shown.
- A clause the AI wasn't shown is never named.
- The other reasons show neither.

## Dates and clauses

- A line without a service date uses the invoice date.
- A contract and each of its clauses have a start date and sometimes an end date.
  Both days count as valid.
- An amendment replaces the whole clause it names ("Clause 3.1 is replaced by:
  ..."), from its start date. Anything it doesn't repeat ends, including a volume
  price.
- A replaced clause never comes back, even if the clause that replaced it has
  ended.
- Code, not the AI, picks the version of a clause by date. The AI is only shown
  clauses valid on the line's service date.
- One result uses one clause.

## Items and units

- An invoice line needs an item code or a description. A line where both are
  blank is refused.
- Two lines are for the same item when their item codes match. If both codes are
  blank, their descriptions must match. Ignore case and extra spaces.
- Units are compared ignoring case, extra spaces and one final "s", so "Pallets"
  equals "pallet".

## Amounts

- US dollars only. `Decimal` everywhere, never `float`.
- Unit prices have at most 4 decimal places. Line amounts have 2.
- Agreed amount = quantity x agreed unit price, rounded once at the end, half up
  (2.05 x 1.30 = 2.665, which becomes 2.67).
- Compare the amount printed on the invoice line with the agreed amount. The
  difference is printed minus agreed.
- A difference of 0.01 or less counts as matches, because suppliers round
  differently. Being charged less than agreed also counts as matches.
- A volume price applies when the total quantity of that item on the invoice
  reaches the threshold. The total is counted after unit conversion, across every
  line for that item, whatever the service dates. Repeated lines from check 1
  don't count. The volume price then applies to every unit, not only the units
  above the threshold.
- If another line for the same item has a unit that can't be converted, leave it
  out of the total. If the total still reaches the threshold, use the volume
  price. If it doesn't, the missing line could change the answer, so the line
  being checked is needs_review, `unit_unclear`. This only matters when the
  clause has a volume price.
- Other lines in a volume total are converted with the conversion in the clause
  of the line being checked.

## Mistake types

These are used in the answer key.

| Mistake type          | Expected outcome                                                          |
| --------------------- | ------------------------------------------------------------------------- |
| `wrong_rate`          | overcharge                                                                |
| `missed_volume_price` | overcharge                                                                |
| `expired_price`       | overcharge, when a newer price was valid                                  |
| `wrong_unit`          | overcharge if the contract gives a conversion, otherwise needs_review     |
| `fee_not_in_contract` | needs_review                                                              |
| `duplicate_line`      | needs_review                                                              |

## Worked examples

The contract between Skelderwick Haulage and Ostermere Kitchens is in force from
1 January 2026.

- Clause 3.1, from 1 January 2026: "Pallet delivery is charged at USD 32.00 per
  pallet. Where 10 or more pallets are invoiced, all pallets are charged at USD
  29.50 per pallet."
- Clause 4.1, from 1 January 2026: "Waiting time is charged at USD 40.00 per
  hour. One day is 8 hours."
- Amendment clause A1, from 1 July 2026: "Clause 3.1 is replaced by: Pallet
  delivery is charged at USD 30.00 per pallet."

A1 does not repeat the volume price, so from 1 July 2026 there is none.

### wrong_rate

4 pallets on 10 March 2026 at 35.00, printed 140.00. Agreed: 4 x 32.00 = 128.00.
**overcharge 12.00**, clause 3.1.

### missed_volume_price

12 pallets on 10 March 2026 at 32.00, printed 384.00. 12 reaches the threshold
of 10, so agreed: 12 x 29.50 = 354.00. **overcharge 30.00**, clause 3.1.

### expired_price

4 pallets on 15 August 2026 at 32.00, printed 128.00. A1 replaced clause 3.1,
so agreed: 4 x 30.00 = 120.00. **overcharge 8.00**, clause A1.

### wrong_unit

Waiting time billed as 1 day at 360.00, printed 360.00. The contract converts:
1 day = 8 hours, so agreed: 8 x 40.00 = 320.00. **overcharge 40.00**, clause 4.1.

If clause 4.1 did not say how long a day is: **needs_review, `unit_unclear`**.

### fee_not_in_contract

"Fuel surcharge", 1 at 18.50, printed 18.50. No clause covers it.
**needs_review, `no_clause`**.

### duplicate_line

Lines 1 and 2 both read: 4 pallets, 10 March 2026, at 32.00, printed 128.00.
Line 1 **matches** (clause 3.1). Line 2 is **needs_review, `duplicate`**.

## Out of scope

Not supported:

- credits
- zero quantities
- currencies other than US dollars
- more than one volume price per clause
- two valid clauses that disagree
