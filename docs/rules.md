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

## Order of checks

The first one that applies decides.

1. The line repeats an earlier line on the same invoice (same item code,
   description, quantity, unit, unit price and service date): needs_review,
   `duplicate`. The first copy is checked normally. The printed amount is
   ignored: a delivery billed twice is suspicious even when the totals differ.
2. The contract was not in force on the line's service date: needs_review,
   `no_valid_price`.
3. No clause covers the line: needs_review, `no_clause`.
4. The proof does not hold: needs_review, `proof_failed`. Either the quote is not
   found in the clause, or the unit price, volume threshold, volume price or unit
   conversion does not appear in that clause's text. This also catches a number
   the AI made up. For the quote, differences in spacing and line breaks don't
   count. Any other difference does.
5. The units differ and the clause gives no conversion: needs_review,
   `unit_unclear`.
6. Otherwise compare the amounts: overcharge or matches.

## Dates and clauses

- A line without a service date uses the invoice date.
- A contract and each of its clauses have a start date and sometimes an end date.
  Both days count as valid.
- An amendment replaces the whole clause it names ("Clause 3.1 is replaced by:
  ..."), from its start date. Anything it doesn't repeat ends, including a volume
  price.
- Code, not the AI, picks the version of a clause by date. The AI is only shown
  clauses valid on the line's service date.
- One result uses one clause.

## Items and units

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
