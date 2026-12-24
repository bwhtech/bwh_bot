# Copyright (c) 2026, BWH Studios and Contributors
# See license.txt

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from bwh_bot.message_actions import ACTIONS
from bwh_bot.raven_bot import BOT_NAME, send_direct_message


class TestInstallCustomFields(IntegrationTestCase):
	def test_absent_doctypes_are_skipped(self):
		from bwh_bot import install

		with patch("bwh_bot.install.frappe.db.exists", return_value=None):
			with patch("bwh_bot.install.create_custom_fields") as create:
				install._make_custom_fields()

		create.assert_not_called()

	def test_present_doctypes_are_created(self):
		from bwh_bot import install

		with patch("bwh_bot.install.frappe.db.exists", return_value="Attendance Request"):
			with patch("bwh_bot.install.create_custom_fields") as create:
				install._make_custom_fields()

		create.assert_called_once()
		fields = create.call_args[0][0]
		self.assertIn("Attendance Request", fields)

	def test_migrate_does_not_need_raven(self):
		from bwh_bot import install

		with (
			patch("bwh_bot.install.frappe.get_installed_apps", return_value=["frappe"]),
			patch("bwh_bot.install._make_custom_fields"),
			patch("bwh_bot.install.create_message_actions") as create,
		):
			install.after_migrate()

		create.assert_not_called()

	def test_setup_does_not_duplicate_forms(self):
		from bwh_bot import install

		install.after_migrate()
		for action in ACTIONS:
			self.assertEqual(
				frappe.db.count("Raven Message Action", {"action_name": action["action_name"]}), 1
			)


class TestDirectMessage(IntegrationTestCase):
	def test_recipient_is_the_one_notified(self):
		"""Raven notifies the member who does not own the message."""
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": "bwh-bot-dm@example.com",
				"first_name": "Ada",
				"send_welcome_email": 0,
			}
		).insert()
		user.add_roles("Raven User")

		with self.set_user("Administrator"):
			send_direct_message(user.name, "<p>Hello</p>")

		sent = frappe.get_last_doc("Raven Message", {"is_bot_message": 1, "content": "Hello"})
		others = frappe.get_all(
			"Raven Channel Member",
			{"channel_id": sent.channel_id, "user_id": ["!=", sent.owner]},
			pluck="user_id",
		)
		self.assertEqual(others, [frappe.db.get_value("Raven User", {"user": user.name})])


class TestSettings(IntegrationTestCase):
	def test_bot_joins_the_channel_once(self):
		workspace = frappe.get_doc(
			{"doctype": "Raven Workspace", "workspace_name": "BWH Bot Test", "type": "Public"}
		).insert()
		channel = frappe.get_doc(
			{
				"doctype": "Raven Channel",
				"channel_name": "bwh-bot-test",
				"type": "Private",
				"workspace": workspace.name,
			}
		).insert()

		settings = frappe.get_single("BWH Bot Settings")
		settings.raven_channel = channel.name
		settings.save()
		settings.save()

		members = frappe.get_all("Raven Channel Member", {"channel_id": channel.name}, pluck="user_id")
		self.assertEqual(members.count(frappe.db.get_value("Raven Bot", BOT_NAME, "raven_user")), 1)
