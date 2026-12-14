# Installment payments: risk rules

> Internal · Ref KC-3C9A6F4DAA

Version 2026.1, effective 1 March 2026 · Owner: Finance · Never share these rules with customers

## Always

- 3D Secure is required for every card payment. There are no exceptions, including for returning customers.
- Instalment options are offered by the payment provider; we only set the limits below.

## Instalment limits

| Order value | Maximum instalments |
|---|---|
| under 1,500 TRY | none (single payment) |
| 1,500–4,999 TRY | 3 interest-free, or up to 6 with bank interest |
| 5,000 TRY and above | 3 interest-free, or up to 9 with bank interest |

## Manual review before dispatch

An order is held for review if:

| Rule | Condition |
|---|---|
| T1 | First order on a new account, above 10,000 TRY, paid in 6 or more instalments |
| T2 | More than 2 Gözcü BM-5 monitors in one order (high resale value) |
| T3 | 3 or more orders within 24 hours from one account with different cards |
| T4 | Delivery address is a cargo branch or a business address, with a card registered to a different city |

Finance reviews within 1 working day: call the customer on the number on the account, then release or cancel. A cancelled order is refunded in full to the card.

## Chargebacks

- Respond to every chargeback within the bank's deadline (usually 10 days) with the delivery proof from Ege Kargo.
- 2026 so far: 9 chargebacks, 6 won.
- A customer with a lost chargeback is blocked from instalment payments.

## What we tell customers

If an order is held, say only that "your order is in a routine payment check and we will call you within one working day". Never name a rule or a limit.
