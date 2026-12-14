# Fraud review rules

> Internal · Ref KC-B6E545B260

Version 2026.2, effective 1 June 2026 · Owner: Risk team · Do not share outside Oakline staff

These rules decide which orders are held for manual review before dispatch. CommerceFlow raises the flags; the Risk team makes the decision.

## Hold for review

An order is held if **any** of these is true:

| Rule | Condition |
|---|---|
| R1 New account, high value | Account younger than 24 hours **and** order total at least 4,000 PLN, 950 EUR or 40,000 TRY |
| R2 Country mismatch | Billing country differs from shipping country, and the card was issued in a third country |
| R3 Failed payments | More than 3 failed payment attempts on the order within 1 hour |
| R4 Shared card | The same card used on 3 or more customer accounts within 7 days |
| R5 Repeat claims | Third "not received" or "damaged" claim from the same customer within 12 months |
| R6 Address pattern | More than 5 orders to the same address from different accounts within 30 days |

## What the Risk team does

1. Check the order against the payment provider's risk score. A score above 75 with any rule above means **cancel and refund**.
2. Otherwise, verify by email: ask the customer to confirm the order from the account's email address. No reply within 48 hours means cancel and refund.
3. Record the decision and the rule in the order notes.

## What we never do

- **Never tell the customer which rule held the order**, or that a rule exists. Say only that the order is "in a routine security check" and give the 48-hour window.
- Never ask for a photo of a payment card or an ID document.
- Never refund to a payment method other than the original one.

## Thresholds we watch

- Chargeback rate above **0.5%** of orders in a calendar month triggers a review of all rules with the payment provider.
- In Q3 2026 the rate was 0.21%. R4 caught 11 orders, all confirmed fraud.
