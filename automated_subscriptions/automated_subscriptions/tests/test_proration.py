# Copyright (c) 2026, Avunu LLC and contributors
# For license information, please see license.txt

from datetime import date
from typing import TYPE_CHECKING, cast
from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.subscription import subscription as core_subscription
from erpnext.accounts.doctype.subscription.test_subscription import (
	create_parties,
	create_plan,
	create_subscription,
	make_plans,
	reset_settings,
)
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, flt, nowdate

from automated_subscriptions.automated_subscriptions.billing.anchor import Grid, period_end
from automated_subscriptions.automated_subscriptions.billing.dates import as_date
from automated_subscriptions.automated_subscriptions.billing.exceptions import (
	BackdatedStartNotSupported,
	UnsupportedBillingGrid,
	ZeroPlanRate,
)
from automated_subscriptions.automated_subscriptions.tests.utils import (
	frozen_today,
	get_invoice,
	make_anchored_customer,
	make_payment_terms_template,
)

if TYPE_CHECKING:
	from automated_subscriptions.automated_subscriptions.custom.subscription import AutoSubSubscription

CALENDAR = "_Test AS Calendar Customer"
CALENDAR_YEAR = "_Test AS Calendar Year Customer"
DAY31 = "_Test AS Day31 Customer"
YEAR_PLAN = "_Test AS Year Plan"
MONTH_PLAN = "_Test Plan Name"  # 900 / Month, Fixed Rate, INR
CORE_PRORATA = "erpnext.accounts.doctype.subscription.subscription.get_prorata_factor"
BEGINNING = "Beginning of the current subscription period"


# Stock monthly periods for starts on the 28th..31st and in February, pinned to core's arithmetic: core's
# update_subscription_period sets each period's end to get_current_invoice_end(previous end + 1), i.e.
# add_to_date(period start, months=1, days=-1), so a month-end clamp carries forward (01-31 -> 02-27, then
# 02-28 -> 03-27) instead of re-reading start_date's day: start + 2 months - 1 day is NOT the second period's end.
# start -> the first three periods as (start, end, start, end, start, end)
MONTH_END_PERIODS = {
	"2026-01-28": ("2026-01-28", "2026-02-27", "2026-02-28", "2026-03-27", "2026-03-28", "2026-04-27"),
	"2026-01-29": ("2026-01-29", "2026-02-27", "2026-02-28", "2026-03-27", "2026-03-28", "2026-04-27"),
	"2026-01-30": ("2026-01-30", "2026-02-27", "2026-02-28", "2026-03-27", "2026-03-28", "2026-04-27"),
	"2026-01-31": ("2026-01-31", "2026-02-27", "2026-02-28", "2026-03-27", "2026-03-28", "2026-04-27"),
	"2026-02-28": ("2026-02-28", "2026-03-27", "2026-03-28", "2026-04-27", "2026-04-28", "2026-05-27"),
	"2028-02-29": ("2028-02-29", "2028-03-28", "2028-03-29", "2028-04-28", "2028-04-29", "2028-05-28"),
	"2026-03-28": ("2026-03-28", "2026-04-27", "2026-04-28", "2026-05-27", "2026-05-28", "2026-06-27"),
	"2026-03-29": ("2026-03-29", "2026-04-28", "2026-04-29", "2026-05-28", "2026-05-29", "2026-06-28"),
	"2026-03-30": ("2026-03-30", "2026-04-29", "2026-04-30", "2026-05-29", "2026-05-30", "2026-06-29"),
	"2026-03-31": ("2026-03-31", "2026-04-29", "2026-04-30", "2026-05-29", "2026-05-30", "2026-06-29"),
	"2026-10-31": ("2026-10-31", "2026-11-29", "2026-11-30", "2026-12-29", "2026-12-30", "2027-01-29"),
	"2026-12-31": ("2026-12-31", "2027-01-30", "2027-01-31", "2027-02-27", "2027-02-28", "2027-03-27"),
}


def invoice_for(sub):
	return frappe.get_doc(
		"Sales Invoice", frappe.get_all("Sales Invoice", {"subscription": sub.name}, pluck="name")[0]
	)


def invoices_for(sub):
	return [
		get_invoice(name)
		for name in frappe.get_all(
			"Sales Invoice", {"subscription": sub.name}, order_by="from_date asc", pluck="name"
		)
	]


def set_setting(fieldname, value):
	frappe.db.set_single_value("Subscription Settings", fieldname, value)


class TestProration(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		make_plans()
		create_parties()
		reset_settings()
		create_plan(plan_name=YEAR_PLAN, cost=12000, billing_interval="Year", currency="INR")
		frappe.db.set_value("Company", "_Test Company", "accounts_frozen_till_date", None)
		set_setting("prorate", 1)
		set_setting("mid_term_billing_mode", "Immediate")
		set_setting("annual_discount_percentage", 25)
		frappe.flags.subscription_billing = None
		make_anchored_customer(CALENDAR, "Calendar")
		make_anchored_customer(CALENDAR_YEAR, "Calendar", interval="Year")
		make_anchored_customer(DAY31, "Anniversary", anchor_date="2026-01-31")

	def tearDown(self):
		frappe.db.rollback()
		super().tearDown()

	def anchored_subscription(self, party, plan, start, today=None, qty=1, **kwargs):
		"""Insert an anchored subscription with today frozen at its start date (or `today`)."""
		kwargs.setdefault("days_until_due", 15)  # due date in the future -> status stays Active
		with frozen_today(today or start):
			return create_subscription(
				party=party,
				plans=[{"plan": plan, "qty": qty}],
				start_date=start,
				generate_invoice_at=BEGINNING,
				submit_invoice=1,
				**kwargs,
			)

	def assert_period(self, doc, start, end, start_field="from_date", end_field="to_date"):
		self.assertEqual(as_date(doc.get(start_field)), as_date(start))
		self.assertEqual(as_date(doc.get(end_field)), as_date(end))

	def assert_current_period(self, sub, start, end):
		self.assert_period(sub, start, end, "current_invoice_start", "current_invoice_end")

	# ---- 1
	def test_stub_period_and_prorated_rate_on_insert(self):
		sub = self.anchored_subscription(CALENDAR, YEAR_PLAN, "2026-04-15")

		self.assert_current_period(sub, "2027-01-01", "2027-12-31")
		self.assertEqual(len(invoices_for(sub)), 1)
		invoice = invoice_for(sub)
		self.assert_period(invoice, "2026-04-15", "2026-12-31")
		line = invoice.items[0]
		self.assertEqual(line.rate, 8580.82)  # 12000 * 261 / 365
		self.assertEqual(line.subscription, sub.name)
		self.assertEqual(line.subscription_plan, YEAR_PLAN)
		self.assert_period(
			line, "2026-04-15", "2026-12-31", "subscription_period_start", "subscription_period_end"
		)
		self.assertIsNone(line.service_start_date)
		self.assertIsNone(line.service_end_date)
		self.assertEqual(invoice.ignore_pricing_rule, 1)
		self.assertEqual(invoice.docstatus, 1)
		self.assertEqual(as_date(invoice.posting_date), date(2026, 4, 15))
		self.assertEqual(sub.status, "Active")

	# ---- 2
	def test_full_period_is_exact(self):
		sub = self.anchored_subscription(CALENDAR, YEAR_PLAN, "2026-01-01")

		invoice = invoice_for(sub)
		self.assert_period(invoice, "2026-01-01", "2026-12-31")
		self.assertEqual(invoice.items[0].rate, 12000.0)
		self.assert_current_period(sub, "2027-01-01", "2027-12-31")

	# ---- 3
	def test_month_plan_under_year_grid_with_discount(self):
		set_setting("annual_discount_percentage", 25)

		sub = self.anchored_subscription(CALENDAR_YEAR, MONTH_PLAN, "2026-04-15")
		invoice = invoice_for(sub)
		self.assert_period(invoice, "2026-04-15", "2026-12-31")
		self.assertEqual(invoice.items[0].rate, flt(900 * 261 / 365 * 12 * 0.75, 2))
		self.assertEqual(invoice.items[0].rate, 5792.05)
		self.assert_current_period(sub, "2027-01-01", "2027-12-31")

		sub = self.anchored_subscription(CALENDAR_YEAR, MONTH_PLAN, "2026-01-01")
		self.assertEqual(invoice_for(sub).items[0].rate, 8100.0)

		set_setting("annual_discount_percentage", 0)
		sub = self.anchored_subscription(CALENDAR_YEAR, MONTH_PLAN, "2026-01-01")
		self.assertEqual(invoice_for(sub).items[0].rate, 10800.0)

	# ---- 4
	def test_year_plan_under_year_grid_takes_no_discount(self):
		set_setting("annual_discount_percentage", 25)
		sub = self.anchored_subscription(CALENDAR_YEAR, YEAR_PLAN, "2026-01-01")
		self.assertEqual(invoice_for(sub).items[0].rate, 12000.0)

	# ---- 5
	def test_month_grid_day_31_anchor(self):
		sub = self.anchored_subscription(DAY31, MONTH_PLAN, "2026-02-10")

		invoice = invoice_for(sub)
		self.assert_period(invoice, "2026-02-10", "2026-02-27")
		self.assertEqual(invoice.items[0].rate, flt(900 * 18 / 28, 2))
		self.assertEqual(invoice.items[0].rate, 578.57)
		self.assert_period(
			invoice.items[0],
			"2026-02-10",
			"2026-02-27",
			"subscription_period_start",
			"subscription_period_end",
		)
		self.assert_current_period(sub, "2026-02-28", "2026-03-30")

	# ---- 6
	def test_prorate_setting_off_bills_full_units(self):
		set_setting("prorate", 0)
		sub = self.anchored_subscription(CALENDAR, YEAR_PLAN, "2026-04-15")

		invoice = invoice_for(sub)
		self.assert_period(invoice, "2026-04-15", "2026-12-31")
		self.assertEqual(invoice.items[0].rate, 12000.0)

	# ---- 7
	def test_trial_branch_preserved(self):
		today = "2026-04-15"
		trial_end = add_days(today, 30)  # 2026-05-15
		with frozen_today(today):
			sub = create_subscription(
				party=CALENDAR,
				plans=[{"plan": YEAR_PLAN, "qty": 1}],
				start_date=today,
				trial_period_start=today,
				trial_period_end=trial_end,
				generate_invoice_at=BEGINNING,
				submit_invoice=1,
				days_until_due=15,
			)

		self.assertEqual(as_date(sub.current_invoice_start), as_date(add_days(trial_end, 1)))
		self.assertEqual(
			as_date(sub.current_invoice_end),
			period_end(Grid(date(2000, 1, 1), "Year"), as_date(add_days(trial_end, 1))),
		)
		self.assert_current_period(sub, "2026-05-16", "2026-12-31")
		self.assertEqual(sub.status, "Trialing")
		self.assertEqual(invoices_for(sub), [])

	# ---- 8
	def test_end_date_clamp_on_second_period(self):
		# generate_new_invoices_past_due_date lets the second period bill while the stub is still unpaid
		sub = self.anchored_subscription(
			CALENDAR, YEAR_PLAN, "2026-04-15", end_date="2027-06-30", generate_new_invoices_past_due_date=1
		)
		first = invoice_for(sub)
		self.assert_period(first, "2026-04-15", "2026-12-31")
		self.assertEqual(first.items[0].rate, 8580.82)
		self.assert_current_period(sub, "2027-01-01", "2027-06-30")

		sub.reload()
		with frozen_today("2027-01-01"):
			sub.process(posting_date="2027-01-01")

		invoices = invoices_for(sub)
		self.assertEqual(len(invoices), 2)
		second = invoices[1]
		self.assert_period(second, "2027-01-01", "2027-06-30")
		self.assertEqual(second.items[0].rate, flt(12000 * 181 / 365, 2))
		self.assertEqual(second.items[0].rate, 5950.68)
		self.assert_period(
			second.items[0],
			"2027-01-01",
			"2027-06-30",
			"subscription_period_start",
			"subscription_period_end",
		)

	# ---- 9
	def test_stock_path_untouched_and_uses_core_prorata(self):
		# pinned to a month-end start (the date this test first failed on when it used the real today): core
		# chains each period from the previous one, so the second period is 11-30 -> 12-29, not start + 2 months
		start, end = "2026-10-31", "2026-11-29"
		with frozen_today(start):
			sub = create_subscription(
				start_date=start,
				generate_invoice_at="End of the current subscription period",
				submit_invoice=1,
			)  # _Test Customer: no anchor
		self.assertIsNone(sub._billing_profile())
		self.assertEqual(as_date(sub.current_invoice_end), as_date(end))

		# "End of the current subscription period" only fires at the period end (core can_generate_new_invoice:
		# posting < trigger -> False), so process at the period end with today frozen there
		original = core_subscription.get_prorata_factor
		with frozen_today(end), patch(CORE_PRORATA, wraps=original) as m:
			sub.process(posting_date=end)
		m.assert_called()
		self.assertEqual(as_date(m.call_args.args[0]), as_date(end))
		self.assertEqual(as_date(m.call_args.args[1]), as_date(start))

		invoice = invoice_for(sub)
		self.assert_period(invoice, start, end)
		self.assertEqual(invoice.items[0].rate, 900.0)  # core factor = 1 at the period end
		self.assertEqual(invoice.ignore_pricing_rule, 0)
		line = invoice.items[0]
		self.assertEqual(line.subscription, sub.name)
		self.assertEqual(line.subscription_plan, MONTH_PLAN)
		self.assertEqual(as_date(line.subscription_period_start), as_date(start))
		self.assertEqual(as_date(line.subscription_period_end), as_date(end))
		# stock period roll-over after billing: core's get_current_invoice_end(end + 1), i.e.
		# add_to_date("2026-11-30", months=1, days=-1); add_to_date(start, months=2, days=-1) would be 12-30
		self.assert_current_period(sub, "2026-11-30", "2026-12-29")

	def test_items_take_cores_to_date(self):
		"""Newer ERPNext calls get_items_from_plans(plans, prorate, to_date), older without `to_date`."""
		sub = create_subscription(start_date="2026-10-01", do_not_save=True)
		core = "erpnext.accounts.doctype.subscription.subscription.Subscription.get_items_from_plans"
		for given, passed in ((None, {}), ("2026-10-15", {"to_date": "2026-10-15"})):
			with self.subTest(to_date=given), patch(core, return_value=[{}]) as m:
				items = sub.get_items_from_plans(sub.plans, 1, given)
			m.assert_called_once_with(sub.plans, 1, **passed)
			self.assertEqual(items[0]["subscription_plan"], MONTH_PLAN)

	# ---- 9 (month ends)
	@staticmethod
	def core_month_chain(start, count):
		"""`count` consecutive (start, end) periods from core's own Subscription.get_current_invoice_end (unbound,
		so the app's override is bypassed), fed the state core's update_subscription_period gives it."""
		scratch = create_subscription(start_date=start, do_not_save=True)
		chain, period_start = [], start
		for _ in range(count):
			period_end = core_subscription.Subscription.get_current_invoice_end(scratch, period_start)
			chain.append((as_date(period_start), as_date(period_end)))
			scratch.current_invoice_start, scratch.current_invoice_end = period_start, period_end
			period_start = add_days(period_end, 1)
		return chain

	def test_stock_path_month_end_periods_follow_core(self):
		for start, dates in MONTH_END_PERIODS.items():
			with self.subTest(start=start):
				periods = [(as_date(s), as_date(e)) for s, e in zip(dates[::2], dates[1::2], strict=True)]
				chain = self.core_month_chain(start, len(periods) + 1)
				self.assertEqual(chain[:-1], periods)  # the pinned table is core's behaviour

				# today = the third period's start: core's after_insert catch-up bills periods 1..3 and rolls to 4
				with frozen_today(periods[2][0]):
					sub = create_subscription(
						start_date=start,
						generate_invoice_at=BEGINNING,
						submit_invoice=1,
						days_until_due=15,
						generate_new_invoices_past_due_date=1,
					)  # _Test Customer: no anchor
				self.assertIsNone(sub._billing_profile())
				invoices = invoices_for(sub)
				self.assertEqual(len(invoices), len(periods))
				for invoice, (period_start, period_end) in zip(invoices, periods, strict=True):
					self.assert_period(invoice, period_start, period_end)
					self.assertEqual(invoice.items[0].rate, 900.0)  # prepaid: core factor = 1
				self.assert_current_period(sub, *chain[-1])

	# ---- 10
	def test_core_prorata_factor_not_in_anchored_path(self):
		with patch(CORE_PRORATA, side_effect=AssertionError("must not run")) as m:
			sub = self.anchored_subscription(CALENDAR, YEAR_PLAN, "2026-04-15")
			self.assertEqual(invoice_for(sub).items[0].rate, 8580.82)
			sub = self.anchored_subscription(DAY31, MONTH_PLAN, "2026-02-10")
			self.assertEqual(invoice_for(sub).items[0].rate, 578.57)
		m.assert_not_called()

	# ---- 11
	def test_pricing_rule_does_not_defeat_proration(self):
		self.make_pricing_rule("_Test AS Rule Calendar", CALENDAR)
		sub = self.anchored_subscription(CALENDAR, YEAR_PLAN, "2026-04-15")
		invoice = invoice_for(sub)
		self.assertEqual(invoice.items[0].rate, 8580.82)
		self.assertEqual(invoice.ignore_pricing_rule, 1)

		# control: the stock path keeps Pricing Rules (documents stock behaviour)
		self.make_pricing_rule("_Test AS Rule Stock", "_Test Customer")
		today = nowdate()
		sub = create_subscription(
			plans=[{"plan": YEAR_PLAN, "qty": 1}],
			start_date=today,
			generate_invoice_at=BEGINNING,
			submit_invoice=1,
			days_until_due=15,
		)
		invoice = invoice_for(sub)
		self.assertEqual(invoice.ignore_pricing_rule, 0)
		self.assertEqual(invoice.items[0].rate, 2000.0)

	def make_pricing_rule(self, title, customer):
		rule = frappe.get_doc(
			{
				"doctype": "Pricing Rule",
				"title": title,
				"company": "_Test Company",
				"apply_on": "Item Code",
				"items": [{"item_code": "_Test Non Stock Item"}],
				"applicable_for": "Customer",
				"customer": customer,
				"selling": 1,
				"currency": "INR",
				"price_or_product_discount": "Price",
				"rate_or_discount": "Rate",
				"rate": 2000,
				"valid_from": "2020-01-01",
			}
		)
		rule.insert(ignore_permissions=True)
		return rule

	# ---- 12
	def test_next_daily_run_defers_catch_up(self):
		set_setting("mid_term_billing_mode", "Next Daily Run")
		sub = self.anchored_subscription(CALENDAR, YEAR_PLAN, "2026-04-15")
		self.assertEqual(invoices_for(sub), [])
		self.assert_current_period(sub, "2026-04-15", "2026-12-31")

		sub.reload()
		with frozen_today("2026-04-15"):
			sub.process(posting_date="2026-04-15")
		invoice = invoice_for(sub)
		self.assert_period(invoice, "2026-04-15", "2026-12-31")
		self.assertEqual(invoice.items[0].rate, 8580.82)
		self.assertEqual(invoice.items[0].subscription, sub.name)
		self.assertEqual(invoice.ignore_pricing_rule, 1)
		self.assertEqual(invoice.docstatus, 1)
		self.assert_current_period(sub, "2027-01-01", "2027-12-31")

		set_setting("mid_term_billing_mode", "Immediate")
		sub = self.anchored_subscription(CALENDAR, YEAR_PLAN, "2026-04-15")
		self.assertEqual(len(invoices_for(sub)), 1)

		# stock catch-up untouched by the setting
		set_setting("mid_term_billing_mode", "Next Daily Run")
		sub = create_subscription(
			start_date=nowdate(), generate_invoice_at=BEGINNING, submit_invoice=1, days_until_due=15
		)
		self.assertEqual(len(invoices_for(sub)), 1)

	# ---- 13
	def test_backdated_start_rejected_when_deferred(self):
		set_setting("mid_term_billing_mode", "Next Daily Run")
		today = "2026-09-14"
		# more than one billing cycle past the first period end (core caps the late fire at
		# current_invoice_end + one cycle): Month plan 2025-06-30 + 1 month, Year plan 2024-12-31 + 1 year
		with self.assertRaises(BackdatedStartNotSupported):
			self.anchored_subscription(CALENDAR, MONTH_PLAN, "2025-06-01", today=today)
		with self.assertRaises(BackdatedStartNotSupported):
			self.anchored_subscription(CALENDAR, YEAR_PLAN, "2024-06-01", today=today)

		# inside the one-cycle window (2025-12-31 + 1 year >= today) but the 2026 period has already begun:
		# with generate_new_invoices_past_due_date off core bills 2026 only once the stub is paid and drops
		# it on 2027-01-01, so the insert is rejected unless the flag is set
		with self.assertRaises(BackdatedStartNotSupported):
			self.anchored_subscription(CALENDAR, YEAR_PLAN, "2025-06-01", today=today)
		sub = self.anchored_subscription(
			CALENDAR, YEAR_PLAN, "2025-06-01", today=today, generate_new_invoices_past_due_date=1
		)
		self.assertEqual(invoices_for(sub), [])  # accepted and left to the daily run
		self.assert_current_period(sub, "2025-06-01", "2025-12-31")

		frappe.flags.in_import = True
		try:
			sub = self.anchored_subscription(CALENDAR, MONTH_PLAN, "2025-06-01", today=today)
		finally:
			frappe.flags.in_import = False
		self.assertEqual(invoices_for(sub), [])
		self.assert_current_period(sub, "2025-06-01", "2025-06-30")

		set_setting("mid_term_billing_mode", "Immediate")
		# generate_new_invoices_past_due_date: the stock catch-up loop stops after one invoice otherwise
		sub = self.anchored_subscription(
			CALENDAR, YEAR_PLAN, "2025-06-01", today=today, generate_new_invoices_past_due_date=1
		)
		invoices = invoices_for(sub)
		self.assertEqual(len(invoices), 2)
		self.assert_period(invoices[0], "2025-06-01", "2025-12-31")
		self.assertEqual(invoices[0].items[0].rate, flt(12000 * 214 / 365, 2))
		self.assert_period(invoices[1], "2026-01-01", "2026-12-31")
		self.assertEqual(invoices[1].items[0].rate, 12000.0)
		self.assert_current_period(sub, "2027-01-01", "2027-12-31")

	def test_backdated_start_guard_boundary_is_the_next_daily_run(self):
		# The daily job posts tomorrow at the earliest; core caps its late fire at current_invoice_end + one
		# cycle, so an insert on the cap day itself would be re-anchored (stub never billed) by the next run.
		set_setting("mid_term_billing_mode", "Next Daily Run")
		# stub 2025-12-15..2025-12-31, cap = 2026-01-30 (the cap is the only limit once
		# generate_new_invoices_past_due_date lets every elapsed period bill)
		with self.assertRaises(BackdatedStartNotSupported):
			self.anchored_subscription(
				CALENDAR, MONTH_PLAN, "2025-12-15", today="2026-01-30", generate_new_invoices_past_due_date=1
			)

		sub = self.anchored_subscription(
			CALENDAR, MONTH_PLAN, "2025-12-15", today="2026-01-29", generate_new_invoices_past_due_date=1
		)
		self.assertEqual(invoices_for(sub), [])
		self.assert_current_period(sub, "2025-12-15", "2025-12-31")
		# the accepted boundary is still billable by the next run
		sub.reload()
		with frozen_today("2026-01-30"):
			sub.process(posting_date="2026-01-30")
		invoice = invoice_for(sub)
		self.assert_period(invoice, "2025-12-15", "2025-12-31")
		self.assertEqual(invoice.items[0].rate, flt(900 * 17 / 31, 2))
		self.assert_current_period(sub, "2026-01-01", "2026-01-31")

		# flag 0: the boundary is the stub's own end (the next period must not have begun)
		with self.assertRaises(BackdatedStartNotSupported):
			self.anchored_subscription(CALENDAR, MONTH_PLAN, "2025-12-15", today="2026-01-02")
		sub = self.anchored_subscription(CALENDAR, MONTH_PLAN, "2025-12-15", today="2025-12-31")
		self.assertEqual(invoices_for(sub), [])
		self.assert_current_period(sub, "2025-12-15", "2025-12-31")

	def test_backdated_start_rejected_when_catch_up_stops_after_one_invoice(self):
		# Immediate mode, generate_new_invoices_past_due_date = 0 (the default): core's catch-up loop bills only
		# the stub and the daily run would then silently re-anchor the period to today
		today = "2026-09-14"
		with self.assertRaises(BackdatedStartNotSupported):
			self.anchored_subscription(CALENDAR, MONTH_PLAN, "2026-06-10", today=today)
		with self.assertRaises(BackdatedStartNotSupported):
			self.anchored_subscription(CALENDAR, MONTH_PLAN, "2025-06-01", today=today)

		# inside one cycle of the first period end (2026-08-31 + 1 month > today) but September has already
		# begun: the loop would bill the stub only, and September is dropped on 2026-10-01 unless the stub is
		# paid by then (core re-anchors the period to today) -> rejected
		with self.assertRaises(BackdatedStartNotSupported):
			self.anchored_subscription(CALENDAR, MONTH_PLAN, "2026-08-10", today=today)
		# Year plan: 2025-12-31 + 1 year > today, but 2026 has begun -> rejected
		with self.assertRaises(BackdatedStartNotSupported):
			self.anchored_subscription(CALENDAR, YEAR_PLAN, "2025-06-01", today=today)

		# start inside the current period: accepted, the stub is the only elapsed period
		sub = self.anchored_subscription(CALENDAR, MONTH_PLAN, "2026-09-10", today=today)
		self.assertEqual(len(invoices_for(sub)), 1)
		self.assert_period(invoice_for(sub), "2026-09-10", "2026-09-30")
		self.assertEqual(invoice_for(sub).items[0].rate, flt(900 * 21 / 30, 2))
		self.assert_current_period(sub, "2026-10-01", "2026-10-31")

		# flag 1: every elapsed period is billed on insert
		sub = self.anchored_subscription(
			CALENDAR, MONTH_PLAN, "2026-06-10", today=today, generate_new_invoices_past_due_date=1
		)
		self.assertEqual(
			[(as_date(i.from_date), as_date(i.to_date), i.items[0].rate) for i in invoices_for(sub)],
			[
				(as_date("2026-06-10"), as_date("2026-06-30"), 630.0),
				(as_date("2026-07-01"), as_date("2026-07-31"), 900.0),
				(as_date("2026-08-01"), as_date("2026-08-31"), 900.0),
				(as_date("2026-09-01"), as_date("2026-09-30"), 900.0),
			],
		)
		self.assert_current_period(sub, "2026-10-01", "2026-10-31")

		# stock control: never guarded
		with frozen_today(today):
			sub = create_subscription(
				start_date="2026-06-10", generate_invoice_at=BEGINNING, submit_invoice=1, days_until_due=15
			)
		self.assertIsNone(sub._billing_profile())
		self.assertEqual(len(invoices_for(sub)), 1)

	# ---- 14
	def test_follow_calendar_months_rejected_when_anchored(self):
		with frozen_today("2026-04-15"), self.assertRaises(UnsupportedBillingGrid):
			create_subscription(
				party=CALENDAR,
				plans=[{"plan": MONTH_PLAN, "qty": 1}],
				start_date="2026-04-15",
				end_date="2026-12-31",
				follow_calendar_months=1,
				generate_invoice_at=BEGINNING,
				submit_invoice=1,
				days_until_due=15,
			)

	# ---- 15
	def test_monthly_rate_plan_rejected(self):
		plan = "_Test AS Monthly Rate"
		create_plan(plan_name=plan, price_determination="Monthly Rate", cost=900, currency="INR")
		with self.assertRaises(UnsupportedBillingGrid):
			self.anchored_subscription(CALENDAR, plan, "2026-04-15")

		# rejected on the insert itself, not by the first (deferred) billing run
		set_setting("mid_term_billing_mode", "Next Daily Run")
		with self.assertRaises(UnsupportedBillingGrid):
			self.anchored_subscription(CALENDAR, plan, "2026-04-15")
		set_setting("mid_term_billing_mode", "Immediate")
		with self.assertRaises(UnsupportedBillingGrid):
			self.anchored_subscription(CALENDAR, plan, "2026-04-15", today="2026-04-01")  # future start

		# and on a later save that adds the plan (same billing cycle, so core's mixed-cycle check stays quiet)
		sub = self.anchored_subscription(CALENDAR, MONTH_PLAN, "2026-04-15")
		sub.append("plans", {"plan": plan, "qty": 1})
		with self.assertRaises(UnsupportedBillingGrid):
			sub.save()

		# stock customers keep core behaviour (Monthly Rate is a core option; core's own month math only
		# holds for a month-start date)
		with frozen_today("2026-04-01"):
			sub = create_subscription(
				plans=[{"plan": plan, "qty": 1}],
				start_date="2026-04-01",
				generate_invoice_at=BEGINNING,
				submit_invoice=1,
				days_until_due=15,
			)
		self.assertEqual(len(invoices_for(sub)), 1)

	# ---- 16
	def test_zero_rate_rejected(self):
		price_list = "_Test AS Empty Price List"
		if not frappe.db.exists("Price List", price_list):
			frappe.get_doc(
				{
					"doctype": "Price List",
					"price_list_name": price_list,
					"currency": "INR",
					"selling": 1,
					"enabled": 1,
				}
			).insert(ignore_permissions=True)
		plan_name = "_Test AS Price List"
		if not frappe.db.exists("Subscription Plan", plan_name):
			frappe.get_doc(
				{
					"doctype": "Subscription Plan",
					"plan_name": plan_name,
					"item": "_Test Non Stock Item",
					"price_determination": "Based On Price List",
					"price_list": price_list,
					"billing_interval": "Month",
					"billing_interval_count": 1,
					"currency": "INR",
				}
			).insert(ignore_permissions=True)
		self.assertFalse(
			frappe.db.exists("Item Price", {"item_code": "_Test Non Stock Item", "price_list": price_list})
		)

		with self.assertRaises(ZeroPlanRate):
			self.anchored_subscription(CALENDAR, plan_name, "2026-04-15")
		# the request-scoped policy must not leak past the failed insert (process_all continues with the next sub)
		self.assertIsNone(frappe.flags.get("subscription_billing"))

		# doc-level: insert without an invoice (deferred catch-up), then fail inside create_invoice itself
		set_setting("mid_term_billing_mode", "Next Daily Run")
		sub = self.anchored_subscription(CALENDAR, plan_name, "2026-04-15")
		self.assertEqual(invoices_for(sub), [])
		with self.assertRaises(ZeroPlanRate):
			sub.create_invoice()
		self.assertIsNone(frappe.flags.get("subscription_billing"))
		self.assertNotIn("subscription_billing_window", sub.flags)

	# ---- 16b
	def test_price_list_plan_prorated_rate_survives_save_with_qty(self):
		"""Based On Price List plan (16 of 20 live plans) with a real Item Price on the invoice's own selling
		price list, qty 9 (Bitwarden): the prorated rate must survive set_missing_item_details /
		calculate_item_rate (price_list_rate filled, TT:203-224 keeps our rate and derives the discount), and
		amount is round2(rate) x qty (the accepted deviation in PR2.md 3.3)."""
		price_list = "Standard Selling"  # INR; the list the Sales Invoice picks up from Selling Settings
		if not frappe.db.exists(
			"Item Price", {"item_code": "_Test Non Stock Item", "price_list": price_list}
		):
			frappe.get_doc(
				{
					"doctype": "Item Price",
					"item_code": "_Test Non Stock Item",
					"price_list": price_list,
					"price_list_rate": 1000,
					"valid_from": "2020-01-01",  # defaults to (real) today, which is after the frozen posting date
				}
			).insert(ignore_permissions=True)
		plan_name = "_Test AS Priced Year Plan"
		if not frappe.db.exists("Subscription Plan", plan_name):
			frappe.get_doc(
				{
					"doctype": "Subscription Plan",
					"plan_name": plan_name,
					"item": "_Test Non Stock Item",
					"price_determination": "Based On Price List",
					"price_list": price_list,
					"billing_interval": "Year",
					"billing_interval_count": 1,
					"currency": "INR",
				}
			).insert(ignore_permissions=True)

		sub = self.anchored_subscription(CALENDAR, plan_name, "2026-04-15", qty=9)

		invoice = invoice_for(sub)
		self.assert_period(invoice, "2026-04-15", "2026-12-31")
		self.assertEqual(invoice.ignore_pricing_rule, 1)
		self.assertEqual(invoice.selling_price_list, price_list)
		line = invoice.items[0]
		self.assertEqual(line.qty, 9)
		self.assertEqual(line.rate, flt(1000 * 261 / 365, 2))  # 715.07
		self.assertEqual(line.rate, 715.07)
		self.assertEqual(line.price_list_rate, 1000)
		self.assertEqual(line.discount_amount, flt(1000 - line.rate, 2))  # 284.93, derived by core
		self.assertEqual(line.discount_percentage, 0)
		self.assertFalse(line.margin_type)
		self.assertEqual(line.amount, flt(line.rate * 9, 2))  # 6435.63
		self.assertEqual(invoice.grand_total, 6435.63)
		# documented deviation: round2(rate) x qty, not round2(unrounded rate x qty)
		self.assertNotEqual(line.amount, flt(1000 * 261 / 365 * 9, 2))  # 6435.62
		self.assertEqual(line.subscription, sub.name)
		self.assertEqual(line.subscription_plan, plan_name)

	# ---- 17
	def test_due_date_from_template_when_days_until_due_zero(self):
		template = "_Test AS NET15"
		make_payment_terms_template(template, 15)
		frappe.db.set_value("Customer", CALENDAR, "payment_terms", template)

		sub = self.anchored_subscription(CALENDAR, YEAR_PLAN, "2026-04-15", days_until_due=0)
		invoice = invoice_for(sub)
		self.assertEqual(as_date(invoice.posting_date), date(2026, 4, 15))
		self.assertEqual(as_date(invoice.due_date), as_date(add_days(invoice.posting_date, 15)))
		self.assertEqual(len(invoice.payment_schedule), 1)
		self.assertEqual(invoice.payment_terms_template, template)

		# a preset days_until_due row wins (stock precedence)
		sub = self.anchored_subscription(CALENDAR, YEAR_PLAN, "2026-04-15", days_until_due=5)
		invoice = invoice_for(sub)
		self.assertEqual(as_date(invoice.due_date), as_date(add_days(invoice.posting_date, 5)))
		self.assertEqual(len(invoice.payment_schedule), 1)

	# ---- 18
	def test_money_baseline(self):
		cases = (
			(CALENDAR, YEAR_PLAN, "2026-04-15", 8580.82),
			(CALENDAR_YEAR, MONTH_PLAN, "2026-04-15", 5792.05),
			(DAY31, MONTH_PLAN, "2026-02-10", 578.57),
		)
		for party, plan, start, rate in cases:
			sub = self.anchored_subscription(party, plan, start)
			invoice = invoice_for(sub)
			self.assertEqual(invoice.items[0].rate, rate)
			self.assertEqual(invoice.grand_total, flt(sum(i.rate * i.qty for i in invoice.items), 2))
			self.assertEqual(invoice.grand_total, rate)

	# ---- cancellation arrears (core cancel_subscription passes current_invoice_start..cancelation_date)
	def test_cancellation_arrears_is_prorated(self):
		for party in (CALENDAR, "_Test Customer"):
			with frozen_today("2026-01-01"):
				sub = create_subscription(
					party=party,
					plans=[{"plan": YEAR_PLAN, "qty": 1}],
					start_date="2026-01-01",
					generate_invoice_at="End of the current subscription period",
					submit_invoice=1,
					days_until_due=15,
				)
			self.assertEqual(invoices_for(sub), [])
			self.assert_current_period(sub, "2026-01-01", "2026-12-31")
			self.assertEqual(sub.status, "Active")

			with frozen_today("2026-03-31"):
				sub.cancel_subscription()

			invoices = invoices_for(sub)
			self.assertEqual(len(invoices), 1, party)
			invoice = invoices[0]
			self.assert_period(invoice, "2026-01-01", "2026-03-31")
			self.assertEqual(invoice.items[0].rate, flt(12000 * 90 / 365, 2), party)
			self.assertEqual(invoice.items[0].rate, 2958.9)
			self.assert_period(
				invoice.items[0],
				"2026-01-01",
				"2026-03-31",
				"subscription_period_start",
				"subscription_period_end",
			)
			self.assertEqual(sub.status, "Cancelled")
			self.assertNotIn("subscription_billing_window", sub.flags)

	# ---- anchor switched on after the sub exists (docs/anchored-billing.md)
	def test_anchor_switched_on_existing_sub_bills_stub(self):
		customer = make_anchored_customer("_Test AS Late Anchor Customer", "").name
		with frozen_today("2026-09-02"):
			sub = create_subscription(
				party=customer,
				plans=[{"plan": MONTH_PLAN, "qty": 1}],
				start_date="2026-09-02",
				generate_invoice_at=BEGINNING,
				submit_invoice=1,
				days_until_due=15,
				generate_new_invoices_past_due_date=1,  # the stub is still unpaid on the next run
			)
		self.assertIsNone(sub._billing_profile())
		self.assert_period(invoice_for(sub), "2026-09-02", "2026-10-01")  # stock
		self.assert_current_period(sub, "2026-10-02", "2026-11-01")

		frappe.db.set_value("Customer", customer, "subscription_billing_anchor_mode", "Calendar")
		frappe.clear_cache(doctype="Customer")
		sub.reload()
		self.assertIsNotNone(sub._billing_profile())
		with frozen_today("2026-10-02"):
			sub.process(posting_date="2026-10-02")

		invoices = invoices_for(sub)
		self.assertEqual(len(invoices), 2)
		stub = invoices[1]
		self.assert_period(stub, "2026-10-02", "2026-10-31")
		self.assertEqual(stub.items[0].rate, flt(900 * 30 / 31, 2))
		self.assertEqual(stub.items[0].rate, 870.97)
		self.assertEqual(as_date(stub.items[0].subscription_period_end), as_date("2026-10-31"))
		self.assert_current_period(sub, "2026-11-01", "2026-11-30")
		sub.reload()
		self.assert_current_period(sub, "2026-11-01", "2026-11-30")
		self.assertFalse(sub._realign_current_period())

		# an already aligned period (Anniversary anchor on the sub's own start day) is left alone
		make_anchored_customer("_Test AS Sep2 Customer", "Anniversary", anchor_date="2026-09-02")
		sub = self.anchored_subscription("_Test AS Sep2 Customer", MONTH_PLAN, "2026-09-02")
		self.assert_current_period(sub, "2026-10-02", "2026-11-01")
		self.assertFalse(sub._realign_current_period())
		self.assert_current_period(sub, "2026-10-02", "2026-11-01")

	# ---- review round R7: End-of-period sub anchored after insert; the trigger *is* current_invoice_end
	def test_anchor_switched_end_of_period_sub_bills_stub_on_aligned_end(self):
		customer = make_anchored_customer("_Test AS Late Anchor EOP Customer", "").name
		with frozen_today("2026-04-15"):
			sub = create_subscription(
				party=customer,
				plans=[{"plan": YEAR_PLAN, "qty": 1}],
				start_date="2026-04-15",
				generate_invoice_at="End of the current subscription period",
				submit_invoice=1,
				days_until_due=15,
				generate_new_invoices_past_due_date=1,
			)
		self.assertEqual(invoices_for(sub), [])
		self.assert_current_period(sub, "2026-04-15", "2027-04-14")  # stock

		frappe.db.set_value("Customer", customer, "subscription_billing_anchor_mode", "Calendar")
		frappe.clear_cache(doctype="Customer")
		sub.reload()
		with frozen_today("2026-06-01"):
			sub.process(
				posting_date="2026-06-01"
			)  # a nightly run before the aligned end: no invoice, end persisted
		self.assertEqual(invoices_for(sub), [])
		sub.reload()
		self.assert_current_period(sub, "2026-04-15", "2026-12-31")

		# nothing fires before the aligned end (the stale end would have fired on 2027-04-14, back-dated)
		with frozen_today("2026-12-30"):
			sub.process(posting_date="2026-12-30")
		self.assertEqual(invoices_for(sub), [])

		with frozen_today("2026-12-31"):
			sub.process(posting_date="2026-12-31")
		invoices = invoices_for(sub)
		self.assertEqual(len(invoices), 1)
		stub = invoices[0]
		self.assertEqual(as_date(stub.posting_date), as_date("2026-12-31"))  # == today, never in the future
		self.assert_period(stub, "2026-04-15", "2026-12-31")
		self.assert_period(
			stub.items[0], "2026-04-15", "2026-12-31", "subscription_period_start", "subscription_period_end"
		)
		self.assertEqual(stub.items[0].rate, 8580.82)
		self.assertEqual(sub.status, "Active")
		sub.reload()
		self.assert_current_period(sub, "2027-01-01", "2027-12-31")

	# ---- review round R2-02: the realigned end moves *later* (Month plan under a Year grid)
	def test_anchor_switched_end_of_period_sub_waits_for_a_later_aligned_end(self):
		customer = make_anchored_customer("_Test AS Late Anchor EOP Year Customer", "").name
		with frozen_today("2026-10-02"):
			sub = create_subscription(
				party=customer,
				plans=[{"plan": MONTH_PLAN, "qty": 1}],
				start_date="2026-10-02",
				generate_invoice_at="End of the current subscription period",
				submit_invoice=1,
				days_until_due=15,
			)
		self.assertEqual(invoices_for(sub), [])
		self.assert_current_period(sub, "2026-10-02", "2026-11-01")  # stock

		frappe.db.set_value(
			"Customer",
			customer,
			{"subscription_billing_anchor_mode": "Calendar", "subscription_billing_interval": "Year"},
		)
		frappe.clear_cache(doctype="Customer")
		sub.reload()
		# the old period end: core's trigger check must see the realigned end, or it would post an invoice
		# dated 2026-12-31 today
		with frozen_today("2026-11-01"):
			sub.process(posting_date="2026-11-01")
		self.assertEqual(invoices_for(sub), [])
		sub.reload()
		self.assert_current_period(sub, "2026-10-02", "2026-12-31")

		with frozen_today("2026-12-31"):
			sub.process(posting_date="2026-12-31")
		invoices = invoices_for(sub)
		self.assertEqual(len(invoices), 1)
		stub = invoices[0]
		self.assertEqual(as_date(stub.posting_date), as_date("2026-12-31"))  # == today, never in the future
		self.assert_period(stub, "2026-10-02", "2026-12-31")
		self.assertEqual(
			stub.items[0].rate, flt(900 * 91 / 365 * 12 * 0.75, 2)
		)  # Month plan on the Year grid
		self.assertEqual(sub.status, "Active")
		sub.reload()
		self.assert_current_period(sub, "2027-01-01", "2027-12-31")

	def test_process_override_stays_whitelisted(self):
		# core whitelists process (desk "Fetch Subscription Updates" -> run_doc_method -> is_whitelisted per
		# function object), so the extend_doctype_class override must re-declare it
		fn = cast("AutoSubSubscription", frappe.new_doc("Subscription")).process.__func__
		self.assertEqual(fn.__module__, "automated_subscriptions.automated_subscriptions.custom.subscription")
		self.assertIn(fn, frappe.whitelisted)
		frappe.is_whitelisted(fn)  # must not raise PermissionError

	# ---- blank plan row: a ValidationError, never an IndexError from the anchored period computation
	def test_blank_plan_row_reports_mandatory_error(self):
		with frozen_today("2026-04-15"), self.assertRaises(frappe.MandatoryError):
			frappe.get_doc(
				{
					"doctype": "Subscription",
					"party_type": "Customer",
					"party": CALENDAR,
					"company": "_Test Company",
					"start_date": "2026-04-15",
					"generate_invoice_at": BEGINNING,
					"plans": [{"plan": "", "qty": 1}],
				}
			).insert()
