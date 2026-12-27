# Copyright (c) 2026, Avunu LLC and contributors
# For license information, please see license.txt

"""The Payment Request raised on submit of a subscription invoice (PR 4, docs/development/architecture.md D-11): gateway resolved
from the line plans, header-sub plan validation switched off, the payment-terms due date as the collection
date, a kill switch, a staleness window that leaves a draft, and no request at all for returns."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import frappe
from erpnext.accounts.doctype.payment_request.payment_request import PaymentRequest
from erpnext.accounts.doctype.sales_invoice.mapper import make_sales_return
from erpnext.accounts.doctype.subscription.test_subscription import (
	create_parties,
	create_subscription,
	make_plans,
	reset_settings,
)
from frappe.core.doctype.error_log.error_log import ErrorLog
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, nowdate
from payments.payment_gateways.doctype.gocardless_settings.gocardless_settings import GoCardlessSettings
from payments.payment_gateways.doctype.stripe_settings.stripe_settings import StripeSettings

from automated_subscriptions.automated_subscriptions.billing.dates import as_date
from automated_subscriptions.automated_subscriptions.tests.utils import (
	get_subscription,
	make_payment_terms_template,
)

CUSTOMER = "_Test Customer"
COMPANY = "_Test Company"
ITEM = "_Test Non Stock Item"
BANK = "_Test Bank - _TC"
MONTH_PLAN = "_Test Plan Name"  # 900 / Month; carries the gateway in setUp
MONTH_PLAN_2 = "_Test Plan Name 2"  # 1999 / Month; no gateway
GATEWAY = "_Test AS Gateway"
GATEWAY_2 = "_Test AS Gateway 2"
TEMPLATE = "_Test AS NET15"
BEGINNING = "Prepaid (bill at period start)"
VALIDATION = "payment_gateway_validation"
CONTROLLER = "erpnext.accounts.doctype.payment_request.payment_request._get_payment_gateway_controller"
NOT_CONFIRMED = ("like", "Subscription payment not confirmed: %")


def make_gateway_account(gateway):
	"""A Payment Gateway without a settings doctype plus its INR account for _Test Company: a row of the
	gateway's accounts table, whose name is returned."""
	if frappe.db.exists("Payment Gateway", gateway):
		doc = frappe.get_doc("Payment Gateway", gateway)
	else:
		doc = frappe.get_doc({"doctype": "Payment Gateway", "gateway": gateway}).insert(
			ignore_permissions=True
		)
	rows = [row for row in doc.get("payment_gateway_account") if row.company == COMPANY]
	if rows:
		return rows[0].name
	row = doc.append("payment_gateway_account", {"company": COMPANY, "payment_account": BANK})
	doc.save(ignore_permissions=True)
	return row.name


def set_plan_gateway(plan, account, with_account=True):
	"""Point the plan to a gateway account row (None clears it); with_account=False leaves its Payment Account
	blank."""
	gateway, payment_account = (
		frappe.db.get_value("Payment Gateway Account", account, ["parent", "payment_account"])
		if account
		else (None, None)
	)
	values = {"payment_gateway": gateway, "payment_account": payment_account if with_account else None}
	frappe.db.set_value("Subscription Plan", plan, values)


def payment_requests_for(invoice):
	return frappe.get_all(
		"Payment Request",
		{"reference_doctype": "Sales Invoice", "reference_name": invoice.name},
		["name", "docstatus"],
	)


def record_charge(pr):
	"""What an off-session gateway leaves behind when it takes the payment: an Integration Request against
	the Payment Request, moved to Authorized once the payments API accepted the payment. Used as the side
	effect of a stubbed payment_gateway_validation returning False."""
	frappe.get_doc(
		{
			"doctype": "Integration Request",
			"integration_request_service": "GoCardless",
			"reference_doctype": "Payment Request",
			"reference_docname": pr.name,
			"data": "{}",
			"status": "Authorized",
		}
	).insert(ignore_permissions=True)
	return False


def charging_gateway():
	"""payment_gateway_validation stubbed as a gateway that charged the mandate itself."""
	return patch.object(PaymentRequest, VALIDATION, autospec=True, side_effect=record_charge)


def integration_requests_for(pr):
	return frappe.db.count(
		"Integration Request", {"reference_doctype": "Payment Request", "reference_docname": pr.name}
	)


def integration_request_statuses(pr):
	return frappe.get_all(
		"Integration Request",
		{"reference_doctype": "Payment Request", "reference_docname": pr.name},
		pluck="status",
	)


def gocardless_api(payments_create):
	"""Stock GoCardless with a mandate and only the network stubbed: the mandate lookup, and the client whose
	payments.create is the charge. Everything between (create_payment_request, the Integration Request,
	create_charge_on_gocardless and its status handling) is the real controller."""
	client = MagicMock()
	client.payments.create.side_effect = payments_create

	def initialize_client(settings):
		settings.client = client
		return client

	return client, (
		patch(CONTROLLER, side_effect=lambda gateway: frappe.new_doc("GoCardless Settings")),
		patch.object(
			GoCardlessSettings,
			"check_mandate_validity",
			return_value=({"mandate": "MD000AUTOSUBTEST"}, add_days(nowdate(), 3)),
		),
		patch.object(GoCardlessSettings, "initialize_client", autospec=True, side_effect=initialize_client),
	)


def error_log_count(title):
	# Error Logs live in their own database: rows survive the rollback, so count by title before and after
	return ErrorLog.get_count("Error Log", {"method": title})


class TestPaymentRequest(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		make_plans()
		create_parties()
		reset_settings()
		frappe.db.set_value("Company", COMPANY, "accounts_frozen_till_date", None)
		frappe.db.set_value("Customer", CUSTOMER, "consolidate_subscription_invoices", 0)
		frappe.db.set_value("Customer", CUSTOMER, "payment_terms", make_payment_terms_template(TEMPLATE, 15))
		frappe.clear_document_cache("Customer", CUSTOMER)
		frappe.db.set_single_value("Selling Settings", "allow_multiple_items", 1)
		frappe.db.set_single_value("Subscription Settings", "auto_charge_max_lateness_days", 30)
		frappe.flags.subscription_billing = None
		self.account = make_gateway_account(GATEWAY)
		set_plan_gateway(MONTH_PLAN, self.account)
		set_plan_gateway(MONTH_PLAN_2, None)
		self.today = nowdate()

	def tearDown(self):
		frappe.flags.in_import = False
		frappe.db.rollback()
		super().tearDown()

	# ---- fixtures
	def make_sub(self, plan, start_date=None):
		sub = create_subscription(
			party=CUSTOMER,
			start_date=start_date or self.today,
			plans=[{"plan": plan, "qty": 1}],
			generate_invoice_at=BEGINNING,
			submit_invoice=0,
			days_until_due=0,  # the customer's NET15 template sets the due date
			do_not_save=True,
		)
		frappe.flags.in_import = True  # insert without core's catch-up billing
		try:
			sub.insert()
		finally:
			frappe.flags.in_import = False
		return get_subscription(sub.name)

	def make_invoice(self, plans=(MONTH_PLAN,), posting_date=None, submit=True):
		"""One subscription per plan; the first sub's own draft (posting_date = its period start) carries the
		other subs' lines, like a consolidated invoice. Submitting fires the on_submit hook."""
		posting_date = posting_date or self.today
		subs = [self.make_sub(plan, posting_date) for plan in plans]
		invoice = subs[0].create_invoice()
		for sub, plan in zip(subs[1:], plans[1:], strict=True):
			invoice.append(
				"items",
				{
					"item_code": ITEM,
					"qty": 1,
					"rate": frappe.db.get_value("Subscription Plan", plan, "cost"),
					"subscription": sub.name,
					"subscription_plan": plan,
					"subscription_period_start": sub.next_billing_period_start,
					"subscription_period_end": sub.next_billing_period_end,
				},
			)
		invoice.save()
		self.assertEqual(as_date(invoice.posting_date), as_date(posting_date))
		self.assertEqual(as_date(invoice.due_date), as_date(add_days(posting_date, 15)))
		if submit:
			invoice.submit()
		return invoice

	def single_request(self, invoice):
		requests = payment_requests_for(invoice)
		self.assertEqual(len(requests), 1, requests)
		return frappe.get_doc("Payment Request", requests[0].name)

	# ---- (a)
	def test_gateway_from_line_plans(self):
		with charging_gateway() as validation:
			invoice = self.make_invoice((MONTH_PLAN, MONTH_PLAN_2))
		# only core's before_submit -> set_payment_request_url calls the gateway: for an off-session gateway
		# that call is the charge, so a second one would charge the customer twice
		self.assertEqual(validation.call_count, 1)
		self.assertEqual([d.subscription_plan for d in invoice.items], [MONTH_PLAN, MONTH_PLAN_2])
		pr = self.single_request(invoice)
		self.assertEqual(pr.payment_gateway, GATEWAY)
		self.assertEqual(pr.payment_account, BANK)
		self.assertEqual(pr.is_a_subscription, 0)
		self.assertEqual(pr.subscription_plans, [])
		self.assertEqual(as_date(pr.transaction_date), as_date(invoice.due_date))
		self.assertEqual(as_date(pr.transaction_date), as_date(add_days(invoice.posting_date, 15)))
		self.assertEqual(pr.mute_email, 1)
		self.assertEqual(pr.docstatus, 1)
		self.assertEqual(pr.status, "Requested")
		self.assertEqual(pr.grand_total, invoice.outstanding_amount)
		self.assertEqual(pr.party, CUSTOMER)

	# ---- (b)
	def test_no_gateway_no_pr(self):
		set_plan_gateway(MONTH_PLAN, None)
		with patch.object(PaymentRequest, VALIDATION, return_value=False) as validation:
			invoice = self.make_invoice((MONTH_PLAN, MONTH_PLAN_2))
		validation.assert_not_called()
		self.assertEqual(payment_requests_for(invoice), [])

	# ---- (c)
	def test_mixed_gateways_no_pr(self):
		set_plan_gateway(MONTH_PLAN_2, make_gateway_account(GATEWAY_2))
		before = error_log_count(("like", "Mixed payment gateways on subscription invoice %"))
		with patch.object(PaymentRequest, VALIDATION, return_value=False) as validation:
			invoice = self.make_invoice((MONTH_PLAN, MONTH_PLAN_2))
		validation.assert_not_called()
		self.assertEqual(payment_requests_for(invoice), [])
		self.assertEqual(invoice.docstatus, 1)  # a human raises the request; the submit is not aborted
		self.assertEqual(
			error_log_count(("like", "Mixed payment gateways on subscription invoice %")), before + 1
		)
		self.assertGreaterEqual(  # earlier runs' rows for the same (reused) invoice name survive
			error_log_count(f"Mixed payment gateways on subscription invoice {invoice.name}"), 1
		)

	# ---- (c2)
	def test_plan_without_a_payment_account_uses_the_gateways_row(self):
		"""A plan may name the gateway alone: the gateway's row for the company is used, and it is the same
		gateway as that of a plan which names the row's account."""
		set_plan_gateway(MONTH_PLAN_2, self.account, with_account=False)
		with charging_gateway() as validation:
			invoice = self.make_invoice((MONTH_PLAN, MONTH_PLAN_2))
		validation.assert_called_once()
		pr = self.single_request(invoice)
		self.assertEqual((pr.payment_gateway, pr.payment_account), (GATEWAY, BANK))

	# ---- (c3)
	def test_gateway_without_an_account_for_the_company_no_pr(self):
		"""ERPNext would make a request without a gateway, whose submit throws: the invoice must still submit."""
		title = ("like", "No payment gateway account for subscription invoice %")
		before = error_log_count(title)
		frappe.db.set_value("Payment Gateway Account", self.account, "company", "_Test Company 1")
		with patch.object(PaymentRequest, VALIDATION, return_value=False) as validation:
			invoice = self.make_invoice()
		validation.assert_not_called()
		self.assertEqual(invoice.docstatus, 1)
		self.assertEqual(payment_requests_for(invoice), [])
		self.assertEqual(error_log_count(title), before + 1)

	# ---- (d)
	def test_stale_due_date_leaves_draft(self):
		posting = add_days(self.today, -60)  # due = posting + 15 = today - 45 > 30 days late
		title = ("like", "Stale subscription invoice not auto-charged: %")
		before = error_log_count(title)
		with patch.object(PaymentRequest, VALIDATION, return_value=False) as validation:
			invoice = self.make_invoice(posting_date=posting)
		validation.assert_not_called()
		self.assertEqual(as_date(invoice.due_date), as_date(add_days(self.today, -45)))
		pr = self.single_request(invoice)
		self.assertEqual(pr.docstatus, 0)
		self.assertEqual((pr.payment_gateway, pr.payment_account), (GATEWAY, BANK))
		self.assertEqual(as_date(pr.transaction_date), as_date(invoice.due_date))
		self.assertEqual(error_log_count(title), before + 1)
		self.assertGreaterEqual(
			error_log_count(f"Stale subscription invoice not auto-charged: {invoice.name}"), 1
		)
		comments = frappe.get_all(
			"Comment",
			{"reference_doctype": "Payment Request", "reference_name": pr.name, "comment_type": "Comment"},
			pluck="content",
		)
		self.assertEqual(len(comments), 1)
		self.assertIn("Left as draft", comments[0])

		# the window is a setting: widen it and the same invoice charges
		frappe.db.set_single_value("Subscription Settings", "auto_charge_max_lateness_days", 60)
		with charging_gateway() as validation:
			invoice = self.make_invoice(posting_date=posting)
		validation.assert_called_once()
		self.assertEqual(self.single_request(invoice).docstatus, 1)

	# ---- (e)
	def test_kill_switch(self):
		with (
			patch.dict(frappe.local.conf, {"subscription_auto_charge_disabled": True}),
			patch.object(PaymentRequest, VALIDATION, return_value=False) as validation,
		):
			invoice = self.make_invoice()
		validation.assert_not_called()
		self.assertEqual(payment_requests_for(invoice), [])
		self.assertEqual(invoice.docstatus, 1)

	# ---- (f)
	def test_gateway_validation_outcome_drives_mute(self):
		with charging_gateway(), patch.object(PaymentRequest, "send_email") as send_email:
			invoice = self.make_invoice()
		self.assertEqual(self.single_request(invoice).mute_email, 1)  # the gateway charged the mandate itself
		send_email.assert_not_called()

		# True = the customer must visit the payment URL: the request is emailed. The test gateway has no
		# controller, so the URL and the mail (a Redis-backed enqueue) are stubbed at their entry points.
		with (
			patch.object(PaymentRequest, VALIDATION, return_value=True) as validation,
			patch.object(PaymentRequest, "get_payment_url", return_value="https://example.invalid/pay"),
			patch.object(PaymentRequest, "get_email_problem", return_value=None),
			patch.object(PaymentRequest, "send_email") as send_email,
		):
			invoice = self.make_invoice()
		validation.assert_called_once()
		pr = self.single_request(invoice)
		self.assertEqual(pr.mute_email, 0)
		self.assertEqual(pr.docstatus, 1)
		self.assertEqual(pr.payment_url, "https://example.invalid/pay")
		send_email.assert_called_once()

	# ---- (g)
	def test_late_fire_still_charges(self):
		with charging_gateway() as validation:
			invoice = self.make_invoice(posting_date=add_days(self.today, -3))
		validation.assert_called_once()
		self.assertEqual(as_date(invoice.due_date), as_date(add_days(self.today, 12)))
		pr = self.single_request(invoice)
		self.assertEqual(pr.docstatus, 1)
		self.assertEqual(as_date(pr.transaction_date), as_date(invoice.due_date))

	# ---- (h)
	def test_return_creates_no_pr(self):
		with charging_gateway() as validation:
			invoice = self.make_invoice()
			self.assertEqual(self.single_request(invoice).docstatus, 1)
			calls_for_original = validation.call_count
			credit_note = make_sales_return(invoice.name)
			credit_note.set("payment_schedule", [])
			credit_note.insert()
			credit_note.submit()
		self.assertEqual(validation.call_count, calls_for_original)  # nothing for the return
		self.assertEqual(credit_note.docstatus, 1)
		self.assertEqual(credit_note.is_return, 1)
		self.assertEqual(credit_note.subscription, invoice.subscription)  # still a subscription invoice
		self.assertEqual(payment_requests_for(credit_note), [])

	# ---- (i)
	def test_hook_skipped_under_in_import(self):
		with patch.object(PaymentRequest, VALIDATION, return_value=False) as validation:
			invoice = self.make_invoice(submit=False)
			frappe.flags.in_import = True
			try:
				invoice.submit()
			finally:
				frappe.flags.in_import = False
		validation.assert_not_called()
		self.assertEqual(invoice.docstatus, 1)
		self.assertEqual(payment_requests_for(invoice), [])

	# ---- (j)
	def test_stock_gocardless_charges_on_the_due_date(self):
		"""Stock payments' GoCardless charges on max(transaction_date, the mandate's next_possible_charge_date), and
		the API returns that date as a string. A datetime.date transaction_date made max() raise TypeError, which
		payment_gateway_validation turns into False ("handled"): a mandate customer was neither charged nor emailed.
		The mandate lookup (an API call) and the charge itself are stubbed at their entry points."""
		next_possible = add_days(self.today, 3)  # before the NET15 due date, so the due date wins
		with (
			patch(CONTROLLER, side_effect=lambda gateway: frappe.new_doc("GoCardless Settings")),
			patch.object(
				GoCardlessSettings,
				"check_mandate_validity",
				return_value=({"mandate": "MD000AUTOSUBTEST"}, next_possible),
			),
			patch.object(GoCardlessSettings, "create_payment_request", autospec=True) as charge,
		):
			invoice = self.make_invoice()
		pr = self.single_request(invoice)
		self.assertEqual(pr.docstatus, 1)
		charge.assert_called_once()  # was twice: once by the hook, once by core's before_submit
		data = charge.call_args.args[1]
		self.assertEqual(data["mandate"], "MD000AUTOSUBTEST")
		self.assertEqual(data["charge_date"], str(as_date(invoice.due_date)))

	# ---- (k)
	def test_stock_gocardless_mandate_charged_once(self):
		"""The real GoCardless create_payment_request and create_charge_on_gocardless run, with only the
		network stubbed: one mandate check, one payments.create, one Integration Request (Authorized), Mute
		Email set and no e-mail."""
		before = error_log_count(NOT_CONFIRMED)
		client, (controller, mandate, init) = gocardless_api(
			lambda **kwargs: SimpleNamespace(status="pending_submission")
		)
		with (
			controller,
			mandate as mandate_check,
			init,
			patch.object(PaymentRequest, "send_email") as send_email,
		):
			invoice = self.make_invoice()
		pr = self.single_request(invoice)
		mandate_check.assert_called_once()
		client.payments.create.assert_called_once()
		params = client.payments.create.call_args.kwargs
		self.assertEqual(params["headers"]["Idempotency-Key"], pr.name)
		self.assertEqual(params["params"]["links"]["mandate"], "MD000AUTOSUBTEST")
		self.assertEqual(integration_request_statuses(pr), ["Authorized"])
		self.assertEqual(pr.docstatus, 1)
		self.assertEqual(pr.status, "Requested")  # charged, not settled: see "After the payment"
		self.assertEqual(pr.mute_email, 1)
		self.assertFalse(pr.payment_url)
		send_email.assert_not_called()
		self.assertEqual(error_log_count(NOT_CONFIRMED), before)

	# ---- (k2)
	def test_stock_gocardless_charge_that_fails_is_not_treated_as_paid(self):
		"""Stock GoCardless logs the Integration Request before it calls the payments API and swallows what
		goes wrong after: the API raising leaves it Queued, a refused payment sets Failed or Cancelled. Either
		way validation returns False with an Integration Request behind it, and nothing was charged: Mute Email
		stays off and the request is flagged for a human. The API is called once, never retried."""

		def raises(**kwargs):
			raise ConnectionError("unreachable")

		cases = (
			("raises", raises, "Queued"),
			("failed", lambda **kwargs: SimpleNamespace(status="failed"), "Failed"),
			("cancelled", lambda **kwargs: SimpleNamespace(status="cancelled"), "Cancelled"),
		)
		for label, payments_create, status in cases:
			with self.subTest(label):
				before = error_log_count(NOT_CONFIRMED)
				client, (controller, mandate, init) = gocardless_api(payments_create)
				with controller, mandate, init, patch.object(PaymentRequest, "send_email") as send_email:
					invoice = self.make_invoice()
				pr = self.single_request(invoice)
				client.payments.create.assert_called_once()
				self.assertEqual(integration_request_statuses(pr), [status])
				self.assertEqual(pr.docstatus, 1)
				self.assertEqual(pr.status, "Requested")
				self.assertEqual(pr.mute_email, 0)
				self.assertFalse(pr.payment_url)
				send_email.assert_not_called()
				self.assertEqual(error_log_count(NOT_CONFIRMED), before + 1)

	# ---- (l)
	def test_gateway_check_that_raises_is_not_treated_as_paid(self):
		"""payment_gateway_validation swallows any exception from the gateway into False, the same answer as
		"charged". With no Integration Request behind it, the request stays submitted and unpaid, Mute Email
		stays off, nothing is e-mailed, and an Error Log plus a comment ask a human to collect it. The gateway
		is not called a second time."""
		before = error_log_count(NOT_CONFIRMED)
		with (
			patch(CONTROLLER, side_effect=lambda gateway: frappe.new_doc("GoCardless Settings")),
			patch.object(
				GoCardlessSettings, "check_mandate_validity", side_effect=ConnectionError("unreachable")
			) as mandate_check,
			patch.object(GoCardlessSettings, "create_payment_request") as charge,
			patch.object(PaymentRequest, "send_email") as send_email,
		):
			invoice = self.make_invoice()
		pr = self.single_request(invoice)
		mandate_check.assert_called_once()
		charge.assert_not_called()
		send_email.assert_not_called()
		self.assertEqual(pr.docstatus, 1)
		self.assertEqual(pr.status, "Requested")
		self.assertNotEqual(pr.status, "Paid")
		self.assertEqual(pr.mute_email, 0)
		self.assertFalse(pr.payment_url)
		self.assertEqual(integration_requests_for(pr), 0)
		self.assertEqual(error_log_count(NOT_CONFIRMED), before + 1)
		self.assertGreaterEqual(error_log_count(f"Subscription payment not confirmed: {pr.name}"), 1)
		comments = frappe.get_all(
			"Comment",
			{"reference_doctype": "Payment Request", "reference_name": pr.name, "comment_type": "Comment"},
			pluck="content",
		)
		self.assertEqual(len(comments), 1)
		self.assertIn("Payment not confirmed", comments[0])

	# ---- (m)
	def test_redirect_gateway_emails_the_link(self):
		"""A redirect gateway (Stripe) has no on_payment_request_submission: nothing is charged on submit,
		the request gets the gateway's payment URL and the customer is e-mailed it once, as before."""
		self.assertFalse(hasattr(StripeSettings, "on_payment_request_submission"))
		with (
			patch(CONTROLLER, side_effect=lambda gateway: frappe.new_doc("Stripe Settings")),
			patch.object(StripeSettings, "validate_transaction_currency") as currency_check,
			patch.object(StripeSettings, "validate_minimum_transaction_amount"),
			patch.object(
				StripeSettings, "get_payment_url", return_value="https://example.invalid/stripe"
			) as payment_url,
			patch.object(
				PaymentRequest,
				VALIDATION,
				autospec=True,
				side_effect=PaymentRequest.payment_gateway_validation,
			) as validation,
			patch.object(PaymentRequest, "get_email_problem", return_value=None),
			patch.object(PaymentRequest, "send_email") as send_email,
		):
			invoice = self.make_invoice()
		pr = self.single_request(invoice)
		validation.assert_called_once()
		currency_check.assert_called_once()
		payment_url.assert_called_once()
		send_email.assert_called_once()
		self.assertEqual(pr.docstatus, 1)
		self.assertEqual(pr.status, "Requested")
		self.assertEqual(pr.mute_email, 0)
		self.assertEqual(pr.payment_url, "https://example.invalid/stripe")
		self.assertEqual(integration_requests_for(pr), 0)
		communications = frappe.get_all(
			"Communication",
			{"reference_doctype": "Sales Invoice", "reference_name": invoice.name, "subject": pr.subject},
		)
		self.assertEqual(len(communications), 1)

	# ---- (m2)
	def test_link_that_cannot_be_emailed_does_not_stop_the_invoice(self):
		title = ("like", "Subscription payment link not e-mailed: %")
		before = error_log_count(title)
		with (
			patch.object(PaymentRequest, VALIDATION, return_value=True),
			patch.object(PaymentRequest, "get_payment_url", return_value="https://example.invalid/pay"),
			patch.object(PaymentRequest, "get_email_problem", return_value="No outgoing Email Account"),
			patch.object(PaymentRequest, "send_email") as send_email,
		):
			invoice = self.make_invoice()
		send_email.assert_not_called()
		self.assertEqual(invoice.docstatus, 1)
		pr = self.single_request(invoice)
		self.assertEqual((pr.docstatus, pr.payment_url), (1, "https://example.invalid/pay"))
		self.assertEqual(error_log_count(title), before + 1)
		comments = frappe.get_all(
			"Comment",
			{"reference_doctype": "Payment Request", "reference_name": pr.name, "comment_type": "Comment"},
			pluck="content",
		)
		self.assertEqual(len(comments), 1)
		self.assertIn("No outgoing Email Account", comments[0])

	# ---- (n)
	def test_phone_gateway_is_left_to_core(self):
		"""A phone channel (M-Pesa) request is sent to the customer's phone by core's before_submit, which logs
		a Queued Integration Request and never e-mails: no URL is expected and nothing is flagged."""
		frappe.db.set_value("Payment Gateway Account", self.account, "payment_channel", "Phone")
		before = error_log_count(NOT_CONFIRMED)
		with (
			patch.object(PaymentRequest, VALIDATION) as validation,
			patch.object(PaymentRequest, "request_phone_payment", autospec=True) as phone,
			patch.object(PaymentRequest, "send_email") as send_email,
		):
			invoice = self.make_invoice(submit=False)
			invoice.contact_mobile = "+254700000000"
			invoice.submit()
		pr = self.single_request(invoice)
		phone.assert_called_once()
		validation.assert_not_called()
		send_email.assert_not_called()
		self.assertEqual(pr.docstatus, 1)
		self.assertEqual(pr.payment_channel, "Phone")
		self.assertEqual(pr.phone_number, "+254700000000")
		self.assertEqual(pr.mute_email, 1)  # core mutes every non-Email channel
		self.assertEqual(error_log_count(NOT_CONFIRMED), before)

	# ---- (n2)
	def test_phone_gateway_without_a_number_does_not_stop_the_invoice(self):
		title = ("like", "No phone number for subscription invoice %")
		before = error_log_count(title)
		frappe.db.set_value("Payment Gateway Account", self.account, "payment_channel", "Phone")
		invoice = self.make_invoice(submit=False)
		invoice.contact_mobile = None
		with patch.object(PaymentRequest, "request_phone_payment", autospec=True) as phone:
			invoice.submit()
		phone.assert_not_called()
		self.assertEqual(invoice.docstatus, 1)
		self.assertEqual(payment_requests_for(invoice), [])
		self.assertEqual(error_log_count(title), before + 1)
