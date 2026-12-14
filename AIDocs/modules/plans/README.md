# plans

## Purpose

Subscriptions for Connect Answer itself: the plans we sell, which plan each tenant is on, the card we charge, the monthly charge through FluidPay, and invoices.

It also holds the list of AI employees an organization can hire, what each costs, and the monthly charge for each one hired. See "AI employees" below.

This is not the `billing` product module. That one will handle a tenant's own patient billing.

## Who does what

| Person | Where | Can |
| --- | --- | --- |
| Staff with `billing.read` (every staff role) | `/admin/billing` | See plans, subscriptions, cards (brand and last four digits), and invoices. |
| Staff with `billing.manage` (Billing, Admin, Super admin) | `/admin/billing` | Edit a plan, set or change a tenant's plan, cancel a subscription, ask for a retry, settle an invoice with an unknown result. Each needs a reason and writes the audit log. |
| A tenant's owner or admin | `/app/billing` | See their plan, card, and invoices. Add or replace the card. |
| A tenant's member | | Nothing. |

A tenant cannot choose or change its own plan. Staff set it.

## Card data

We never receive a card number.

1. The browser loads FluidPay's Tokenizer from FluidPay and shows its card fields in a frame on FluidPay's domain.
2. FluidPay gives the browser a token that lasts two minutes.
3. The browser sends the token to `PUT /tenants/{id}/billing/card`.
4. The API exchanges it for a FluidPay vault customer and stores that customer's id, the payment method id, the brand, the last four digits, and the expiry date in `tenant_payment_methods`.

FluidPay's ids stay on the server. The API returns only the brand, last four digits, and expiry. Replacing a card makes a new vault customer and deletes the old one.

## Plans and subscriptions

- `billing_plans` holds the plans. Migration `20261116_0011` adds three placeholders (Starter, Business, Enterprise, each with a 14-day trial). Staff set the real names and prices. A retired plan cannot be chosen but stays on the subscriptions that have it.
- A tenant has at most one row in `tenant_subscriptions`. It copies the plan's name and price when the plan is set, so editing a plan never changes what an existing customer pays.
- A first subscription starts as `trialing` when the plan has trial days. The first charge is on the day the trial ends.
- Changing the plan of a running subscription applies from the next charge. There is no part-month charge or refund.
- Canceling stops charges. It does not suspend the tenant or refund anything. Setting a plan on a canceled subscription restarts it at once.

## AI employees

An organization pays for each AI employee it hires, every month, on top of its own plan. The two are charged separately.

- The list of AI employees is in code (`domain/employees.py`): Sam (Outbound Sales) can be hired; Jess (Customer Service) is shown as coming soon.
- What each costs is a row in `billing_plans` with `kind = 'employee'` and the employee's key. Staff edit it on `/admin/billing` like any plan: the price, a free trial switch with its length, and whether it is offered. Migration `20261117_0013` adds Sam at $800 a month with the trial off.
- A subscription and an invoice carry an `item`: empty for the organization's plan, or the AI employee's key. An organization has one subscription per item and one invoice per item and period.
- An organization sees the list at `/app/employees` once its own setup steps are done (each completed or skipped). Staff approval is not needed. Only its owner or admin can hire.

Hiring (`application/hiring.py`):

| Case | What happens |
| --- | --- |
| Trial off (the default) | The card on file is charged the first month at once, through the same `Charger` as the monthly run. The employee is hired only if the charge is approved. |
| Trial on, first hire | Nothing is charged. The first charge is on the day the trial ends. A trial is given once per organization and employee. |
| Declined | Not hired. The customer is told why. Nothing is retried later: they fix the card and press Hire again. |
| No clear answer from FluidPay | Not hired, invoice `uncertain`, never charged again by the code. Staff settle the invoice; settling it as paid hires the employee. |
| Price is $0 | Hired with no card and no invoice. |
| The person is on the no-charge list | Hired at $0 whatever the list price is, with no card. The $0 is fixed on the subscription, so nothing is ever billed for it, even if the list price changes later. |

The no-charge list is the setting `CONNECT_FREE_HIRE_EMAILS`: sign-in emails separated by commas. It is for our own people and for testing. The API matches it against the verified sign-in email, never against anything the browser sends. The person must still be an owner or admin of the organization, and its setup must be done. Once hired this way, everyone in that organization can use the AI employee. Leave the setting empty and everyone pays.

After that the hourly run charges it each month like any subscription. A missed monthly payment keeps access while retries remain (1, 3 and 5 days) and loses it when they run out. The customer can stop paying at any time: access ends at once and nothing is refunded.

The outreach module asks billing whether an organization is paying for Sam (`composition/billing/payments.py: has_employee`). Sam's routes refuse everything except reading its state until it is.

A tenant's people can read their own subscriptions and invoices but not write them. The hire route checks who is asking as that person, then writes the billing rows the way the charge run does.

## The monthly charge

The scheduler job `charge-subscriptions` runs every hour (`hosts/scheduler/billing.py`, `application/charging.py`). It does nothing when `CONNECT_FLUIDPAY_API_KEY` is empty.

For each subscription that is due:

1. Find or create the invoice for the period. `billing_invoices` allows one invoice per tenant and period.
2. Mark the invoice `charging` and commit.
3. Call FluidPay once, with an idempotency key made from the invoice id and the attempt number.
4. Save the result and commit.

| Result | Invoice | Subscription |
| --- | --- | --- |
| Approved | `paid` | `active`, next charge one month after the period start |
| Declined | `failed`, with a plain reason | `past_due`, retried after 1, 3, and 5 days, then no more |
| No card on file | `failed` | `past_due`, charged within the hour once a card is saved |
| No clear answer | `uncertain` | Unchanged |

An invoice that is `charging` or `uncertain` is never charged again by the code, because the money may have moved. Staff look the payment up in FluidPay and settle the invoice as paid or not paid on `/admin/billing`.

A suspended or archived tenant is not charged. A plan priced at $0 moves on a month with no invoice.

## Alerts

| Rule | Severity | Opens when |
| --- | --- | --- |
| `payment.uncertain` | critical | An invoice is `uncertain`, or has been `charging` for 15 minutes. |
| `payment.past_due` | warning | A subscription is past due. |
| `trial.ending` | info | A paid trial ends within 3 days and the tenant has no card. |

## Settings

| Variable | Secret | Used by | Meaning |
| --- | --- | --- | --- |
| `CONNECT_FLUIDPAY_API_KEY` | yes | API, scheduler | FluidPay secret API key. |
| `CONNECT_FLUIDPAY_PUBLIC_KEY` | no | API | FluidPay public key (`pub_...`) for the card form in the browser. |
| `CONNECT_FLUIDPAY_BASE_URL` | no | API, scheduler | `https://sandbox.fluidpay.com` by default. Set the production address to take real payments. |

The card form is offered only when both keys are set.

## Boundaries

`plans` imports no other module. The hosts give it a `TenantCatalog`, an audit recorder, and a member-role lookup (`composition/billing/payments.py`). The FluidPay adapter is `connect.integrations.payments.fluidpay`, behind the `Payments` port.

Row-level security: a tenant's people can read their own subscription, card, and invoices. They can write only their own card row. Staff and the scheduler write the rest.

## Not built yet

- Tested against a real FluidPay sandbox. The adapter is tested against a fake server built from FluidPay's documentation.
- Receipts and failed-payment emails to the customer.
- Refunds, credits, proration, annual plans, tax, and usage-based charges.
- FluidPay webhooks, including chargebacks.
- Creating new plans in the portal. Edit the three that exist, or add a row by migration.
- Staff tools for AI employee subscriptions: the Subscriptions table on `/admin/billing` lists organization plans only. AI employee charges appear under Invoices.
- A receipt email when an AI employee is hired, and a customer-facing way to retry a past-due AI employee payment.
- Suspending a tenant automatically when it stays past due.
