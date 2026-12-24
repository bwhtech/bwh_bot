# Copyright (c) 2026, BWH Studios and Contributors
# See license.txt

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import getdate

from bwh_bot.leave import _can_auto_approve, get_consecutive_leave_days

WEEKEND = {getdate("2026-08-08"), getdate("2026-08-09")}


def leave(from_date, to_date, days):
	return frappe._dict(
		name="new",
		employee="E1",
		from_date=getdate(from_date),
		to_date=getdate(to_date),
		total_leave_days=days,
		days=days,
	)


class TestConsecutiveLeaveDays(IntegrationTestCase):
	"""2026-08-03 is a Monday."""

	def count(self, new, *others):
		with (
			patch("bwh_bot.leave.frappe.get_all", return_value=list(others)),
			patch(
				"bwh_bot.approval.is_holiday_on", side_effect=lambda employee, date: getdate(date) in WEEKEND
			),
		):
			return get_consecutive_leave_days(new)

	def test_leave_on_its_own(self):
		self.assertEqual(self.count(leave("2026-08-03", "2026-08-04", 2)), 2)

	def test_leave_before_and_after_is_added(self):
		before, after = leave("2026-08-03", "2026-08-03", 1), leave("2026-08-05", "2026-08-05", 1)
		self.assertEqual(self.count(leave("2026-08-04", "2026-08-04", 1), before, after), 3)

	def test_chain_of_leaves_is_followed(self):
		chain = [leave(f"2026-08-0{day}", f"2026-08-0{day}", 1) for day in (3, 4, 5)]
		self.assertEqual(self.count(leave("2026-08-06", "2026-08-06", 1), *chain), 4)

	def test_weekend_does_not_break_the_run(self):
		friday = leave("2026-08-07", "2026-08-07", 1)
		self.assertEqual(self.count(leave("2026-08-10", "2026-08-11", 2), friday), 3)

	def test_working_day_breaks_the_run(self):
		monday = leave("2026-08-03", "2026-08-03", 1)
		self.assertEqual(self.count(leave("2026-08-05", "2026-08-06", 2), monday), 2)


class TestAutoApprove(IntegrationTestCase):
	def allowed(self, days, self_approval_blocked=0, block_dates=()):
		with (
			patch("bwh_bot.leave.frappe.db.get_single_value", return_value=self_approval_blocked),
			patch("bwh_bot.leave.get_applicable_block_dates", return_value=block_dates),
			patch("bwh_bot.leave.get_consecutive_leave_days", return_value=days),
		):
			return _can_auto_approve(leave("2026-08-03", "2026-08-03", 1))

	def test_only_under_three_days(self):
		self.assertTrue(self.allowed(2.5))
		self.assertFalse(self.allowed(3))

	def test_hr_restrictions_need_an_approver(self):
		self.assertFalse(self.allowed(1, self_approval_blocked=1))
		self.assertFalse(self.allowed(1, block_dates=["2026-08-03"]))
