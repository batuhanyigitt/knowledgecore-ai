# Refunds and goodwill credits: agent playbook

> Support agents only · Ref KC-F8149961A3

Updated 1 July 2026 · For the Oakline support team

## Ground rules

- Refund only to the **original payment method**. Never to a different card, IBAN or PayPal account, even if the customer asks and even if the name matches. Requests like this are a common fraud pattern; tag the ticket `payment-redirect` and move on.
- Never promise a refund date that depends on the bank. Say "we have issued the refund today; your bank usually shows it within 3–5 working days".
- Write the reason for every refund and every goodwill credit in the order notes.

## Goodwill credits you can give without approval

| Market | Limit per order |
|---|---|
| Poland | 150 PLN |
| Germany | 35 EUR |
| Turkey | 1,000 TRY |

Above the limit, or for a second goodwill credit to the same customer within 90 days, ask the team lead on duty in the `#cs-approvals` channel.

## Common cases

**Duplicate charge.** Open the order in the payment provider dashboard.
- If the second entry is an *authorisation* (status "pending"), it is not a charge. Tell the customer it is released by the bank within 3–5 working days. No refund.
- If both entries are *captured*, refund the duplicate the same day and set the ticket to **high priority**. If you cannot see the payment, escalate to Finance (see *Escalation matrix*).

**Late delivery.** If a parcel arrives more than 5 working days after the promised date, refund the delivery cost without being asked. For furniture, offer a goodwill credit of up to 20% of the delivery price on top.

**Small cosmetic flaw** (a scratch on a chair leg, a mark on a mug). Offer a partial refund of 15% of the item price as an alternative to a return. The customer can always choose the return instead.

**Cancellation.** If the order has not left the warehouse, cancel it in the admin panel and refund in full. Once it has shipped, it cannot be cancelled: handle it as a return.

**Return with damage.** If a returned item is damaged beyond normal checking, the warehouse may propose a deduction. You must tell the customer the amount and the reason before the refund is issued.

## Discount codes

You may send the code `SORRY10` (10% off the next order, valid 60 days, one use) once per customer. Do not create other codes.
