# Copyright (c) 2026, BWH Studios and Contributors
# See license.txt

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, today

from bwh_bot.api import forms
from bwh_bot.leave import on_leave_application_submit
from bwh_bot.raven_bot import message


class TestForms(IntegrationTestCase):
	def test_user_without_employee_is_rejected(self):
		with self.set_user("Guest"):
			for call in (
				lambda: forms.apply_for_leave("Casual Leave", "2099-08-03", "2099-08-03", "Trip"),
				lambda: forms.request_wfh("2099-08-03", "2099-08-03"),
				lambda: forms.add_petty_cash(10, "Food", "2099-08-03"),
			):
				self.assertRaises(frappe.ValidationError, call)

	def test_hive_form_needs_raven_access(self):
		with self.set_user("Guest"), patch("bwh_bot.api.forms.create_hive_task") as create:
			self.assertRaises(
				frappe.PermissionError, forms.add_hive_task, "T", "P", "2099-08-03", "2099-08-03"
			)
		create.assert_not_called()

	def test_invalid_values_are_rejected(self):
		self.assertRaises(frappe.ValidationError, forms.request_wfh, "2099-08-03", "2099-08-03", "Third Half")
		self.assertRaises(frappe.ValidationError, forms.add_petty_cash, 0, "Food", "2099-08-03")

	def test_leave_needs_a_reason(self):
		self.assertRaises(
			frappe.ValidationError, forms.apply_for_leave, "Sick Leave", "2099-08-03", "2099-08-03", " "
		)

	def test_past_dates_are_rejected(self):
		yesterday, tomorrow = add_days(today(), -1), add_days(today(), 1)
		with (
			patch("bwh_bot.api.forms.get_session_employee", return_value="E1"),
			patch("bwh_bot.api.forms.create_leave_application") as leave,
			patch("bwh_bot.api.forms.create_wfh_request") as wfh,
			patch("bwh_bot.api.forms._created"),
		):
			with self.assertRaisesRegex(frappe.ValidationError, "Past dates"):
				forms.apply_for_leave("Sick Leave", yesterday, tomorrow, "Fever")
			with self.assertRaisesRegex(frappe.ValidationError, "Past dates"):
				forms.request_wfh(yesterday, yesterday)
			leave.assert_not_called()
			wfh.assert_not_called()

			forms.request_wfh(today(), today())
			wfh.assert_called_once()

	def test_values_are_escaped_in_messages(self):
		self.assertNotIn("<img", message("Title", [("Reason", "<img src=x>")]))


class TestLeaveDecision(IntegrationTestCase):
	def decide(self, status):
		leave = frappe._dict(
			doctype="Leave Application",
			name="LAP-1",
			employee="E1",
			employee_name="Ada",
			leave_type="Sick Leave",
			description="surgery",
			from_date="2026-08-03",
			to_date="2026-08-04",
			total_leave_days=2,
			status=status,
		)
		with (
			patch("bwh_bot.leave.frappe.db.get_value", return_value="ada"),
			patch("bwh_bot.leave.frappe.enqueue") as post,
			patch("bwh_bot.leave.notify_user") as notify,
		):
			on_leave_application_submit(leave, "on_submit")
		user, html, _doc = notify.call_args.args
		self.assertEqual(user, "ada")
		self.assertIn(status.lower(), html)
		return post

	def test_channel_hears_who_is_away_and_why(self):
		html = self.decide("Approved").call_args.kwargs["html"]
		self.assertIn("Ada", html)
		self.assertIn("3 Aug → 4 Aug", html)
		self.assertIn("Sick Leave", html)
		self.assertIn("surgery", html)

	def test_rejected_leave_stays_private(self):
		self.decide("Rejected").assert_not_called()
