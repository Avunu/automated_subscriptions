# Copyright (c) 2026, Avunu LLC and contributors
# For license information, please see license.txt

app_name = "automated_subscriptions"
app_title = "Automated Subscriptions"
app_publisher = "Avunu LLC"
app_description = "Subscription auto-billing for ERPNext: payment requests, anchors and proration"
app_email = "mail@avunu.net"
app_license = "MIT"

# Frappe's About dialog takes the logo from here. not_listed keeps the app off the apps screen.
# app_logo_url would change the site's own logo.
add_to_apps_screen = [
	{
		"name": "automated_subscriptions",
		"logo": "/assets/automated_subscriptions/images/automated_subscriptions-logo.svg",
		"title": "Automated Subscriptions",
		"route": "/desk",
		"has_permission": "automated_subscriptions.apps_screen.not_listed",
	}
]
required_apps = ["erpnext", "payments"]

# Fresh installs mark all patches as completed without running them (frappe/installer.py
# set_all_patches_as_completed); existing sites get this index from the post_model_sync patch.
after_install = ["automated_subscriptions.install.after_install"]
# Both run after sync_customizations (install: after_sync; migrate: after_migrate), unlike after_install and
# post_model_sync patches, so the Subscription Settings custom fields exist when the defaults are written.
after_sync = ["automated_subscriptions.automated_subscriptions.billing.settings.materialise_defaults"]
after_migrate = ["automated_subscriptions.automated_subscriptions.billing.settings.materialise_defaults"]

doc_events = {
	"Customer": {
		"validate": "automated_subscriptions.automated_subscriptions.custom.customer.validate",
	},
	"Sales Invoice": {
		"before_validate": "automated_subscriptions.automated_subscriptions.custom.sales_invoice.apply_subscription_billing_policy",
		"on_submit": "automated_subscriptions.automated_subscriptions.custom.sales_invoice.subscription_payment_request",
		"on_cancel": "automated_subscriptions.automated_subscriptions.custom.sales_invoice.refresh_subscriptions_on_cancel",
	},
}
# custom/subscription_settings.py and custom/sales_invoice_item.py only declare custom-field types: not registered
extend_doctype_class = {
	"Process Subscription": "automated_subscriptions.automated_subscriptions.custom.process_subscription.AutoSubProcessSubscription",
	"Sales Invoice": "automated_subscriptions.automated_subscriptions.custom.sales_invoice.AutoSubSalesInvoice",
	"Subscription": "automated_subscriptions.automated_subscriptions.custom.subscription.AutoSubSubscription",
}
