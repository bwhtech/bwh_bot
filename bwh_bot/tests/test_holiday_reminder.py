from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from bwh_bot.tasks import send_holiday_reminder

TODAY = "2031-12-24"


class TestHolidayReminder(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.christmas = cls.create_list("Christmas", weekly_off=0)
		cls.weekly_off = cls.create_list("Thursday", weekly_off=1)

	@staticmethod
	def create_list(description, weekly_off):
		return (
			frappe.get_doc(
				{
					"doctype": "Holiday List",
					"holiday_list_name": f"BWH Bot Test {description}",
					"from_date": "2031-01-01",
					"to_date": "2031-12-31",
					"holidays": [
						{"holiday_date": "2031-12-25", "description": description, "weekly_off": weekly_off}
					],
				}
			)
			.insert()
			.name
		)

	def remind(self, employees_by_list):
		with (
			patch("bwh_bot.tasks.today", return_value=TODAY),
			patch("bwh_bot.tasks._get_employees_by_holiday_list", return_value=employees_by_list),
			patch("bwh_bot.tasks.post_to_channel") as post,
		):
			send_holiday_reminder()
		return post

	def test_names_the_holiday_and_date(self):
		html = self.remind({self.christmas: ["Ada"]}).call_args.args[0]
		self.assertIn("Holiday Tomorrow (Thu, 25 Dec 2031)", html)
		self.assertIn("Christmas", html)
		self.assertNotIn("Ada", html)

	def test_weekly_off_is_not_announced(self):
		self.remind({self.weekly_off: ["Ada"]}).assert_not_called()

	def test_says_who_is_off_when_lists_differ(self):
		html = self.remind({self.christmas: ["Ada"], self.weekly_off: ["Grace"]}).call_args.args[0]
		self.assertIn("Ada", html)
		self.assertNotIn("Grace", html)
