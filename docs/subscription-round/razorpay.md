# FinBoy Premium on Razorpay

Premium costs ₹99 per month through Razorpay Subscriptions. Customers can set up AutoPay during
their 30-day trial. The first renewal debit starts at the end of trial or existing paid coverage.
Razorpay may show a separate temporary authorization amount. A customer past their trial authorizes
the first paid month during checkout. Each mandate is configured for 60 monthly cycles.

The household session still carries the plan. A signed-in household or an existing WhatsApp
pay-link holder starts checkout and can submit the signed result. The browser gets Razorpay's key
ID, the subscription ID, and an opaque FinBoy checkout ID. Razorpay collects payment contact
details in its Checkout. On a WhatsApp pay link, matching signed-in households can opt in
to prefill their linked number. The number stays editable, isn't added to the link, and
isn't returned to anonymous holders. Razorpay collects any remaining fields directly.
FinBoy keeps no new card, bank, UPI or contact details.

Only the raw-body signature-verified webhook is exempt from the API's Origin requirement.
Subscribe to `subscription.authenticated`, `subscription.activated`, `subscription.charged`,
`subscription.pending`, `subscription.halted`, `subscription.cancelled`,
`subscription.completed`, `subscription.paused`, `subscription.resumed`, and
`subscription.updated`. PostgreSQL stores the unique event ID and the linked enrollment.
The worker fetches the provider's current subscription state and invoices. It books an invoice
once after verifying the captured INR 9900 payment and applies only that invoice's coverage.
A mandate authorization on its own adds no paid time.

Razorpay runs renewals and retries. The grace period is three days from the end of covered time
when a scheduled collection fails. FinBoy verifies cancellation with Razorpay before ending
AutoPay, suspending or erasing a household. Paid coverage lasts until its recorded end. Admins
turn off AutoPay before granting time that would move the next collection date.

## Development and release

Use Razorpay Test keys with plan `plan_U5t6yWbYn9KLg6`, the disposable billing database and
loopback web/API. The Test webhook needs a public HTTPS ingress that forwards only the webhook
route. Keep the Test and Live secrets separate, and disable an ephemeral Test webhook before
shutting down its ingress. Environment names are in the API's example env file. Run the
[billing release procedure](../production.md#razorpay-subscription-release) for production.

## WhatsApp trial expiry rollout

`WHATSAPP_TRIAL_GATE=off` keeps the previous WhatsApp experience. Set it to `tester` with
`WHATSAPP_TRIAL_GATE_HOUSEHOLD_ID` for one self-serve household. Use the billing CLI
`trial-end <household-uuid> --end-now` to end that trial or `--restore` to use the ordinary
launch/signup rule again. The command rejects paid households and open enrollments.

An expired household's next diary request receives the localized checkout. Account controls
and web access remain available. Set the scope to `all` after the handset trial has confirmed
a real payment and resumed diary access. Set it back to `off` to restore prior chat behavior.
