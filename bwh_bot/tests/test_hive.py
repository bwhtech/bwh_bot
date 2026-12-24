# Copyright (c) 2026, BWH Studios and Contributors
# See license.txt
"""Tests for the Hive task form and its remote Hive client.

The remote HTTP calls are patched out, so Hive does not need to be installed.
"""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from bwh_bot import hive_client
from bwh_bot.hive_client import HiveSiteError
from bwh_bot.hive_tasks import DEFAULT_STATUS, create_hive_task, sync_form_options
from bwh_bot.message_actions import HIVE_ACTION

PROJECTS = [{"name": "PROJ-00001", "title": "Apollo"}]
MEMBERS = [{"user": "ada@example.com", "member_name": "Ada"}]
APOLLO = "Apollo (PROJ-00001) · Hive"
ADA = "Ada (ada@example.com) · Hive"


class FakeSite:
	"""Stands in for a BWH Bot Hive Site child row."""

	def __init__(self, name="row1", label="Hive", url="https://hive.example.com", is_active=1):
		self.name = name
		self.label = label
		self.site_url = url
		self.api_key = "key"
		self.is_active = is_active


class HiveTestCase(IntegrationTestCase):
	def setUp(self):
		self.sites = [FakeSite()]
		self.created = []
		self.assigned = []
		self.patch_client(
			active_sites=lambda: self.sites,
			list_projects=lambda site: PROJECTS,
			list_members=lambda site: MEMBERS,
			create_task=self.fake_create,
			assign_task=lambda site, task, users: self.assigned.append((task, users)),
		)

	def patch_client(self, **attrs):
		patcher = patch.multiple("bwh_bot.hive_client", **attrs)
		patcher.start()
		self.addCleanup(patcher.stop)

	def fake_create(self, site, **values):
		self.created.append((site, values))
		return "TASK-00007"

	def unreachable(self, *args, **kwargs):
		raise HiveSiteError("unreachable")


class TestCreateHiveTask(HiveTestCase):
	def create(self, project=APOLLO, due_date="2026-08-05", assignee=ADA):
		return create_hive_task("Ship it", project, "2026-08-03", due_date, assignee, "Details")

	def test_creates_and_assigns_the_remote_task(self):
		url, assigned = self.create()
		self.assertEqual(self.created[0][1]["project"], "PROJ-00001")
		self.assertEqual(self.assigned, [("TASK-00007", ["ada@example.com"])])
		self.assertTrue(url.endswith("/hive-task/TASK-00007"))
		self.assertTrue(assigned)

	def test_no_assignee_means_no_assign_call(self):
		self.create(assignee=None)
		self.assertEqual(self.assigned, [])

	def test_assign_failure_keeps_the_task(self):
		self.patch_client(assign_task=self.unreachable)
		url, assigned = self.create()
		self.assertIn("TASK-00007", url)
		self.assertFalse(assigned)

	def test_end_before_start_is_rejected(self):
		self.assertRaises(frappe.ValidationError, self.create, due_date="2026-08-01")
		self.assertEqual(self.created, [])

	def test_unknown_project_site_and_member_are_rejected(self):
		for values in (
			{"project": "Zeus (PROJ-9) · Hive"},
			{"project": "Apollo (PROJ-00001) · Gone"},
			{"assignee": "Bob (bob@example.com) · Hive"},
		):
			self.assertRaises(frappe.ValidationError, self.create, **values)
		self.assertEqual(self.created, [])

	def test_task_goes_to_the_site_in_the_option(self):
		self.sites.append(FakeSite(name="row2", label="Client"))
		self.create(project="Apollo (PROJ-00001) · Client", assignee=None)
		self.assertEqual(self.created[0][0].name, "row2")


class TestSyncFormOptions(HiveTestCase):
	def action(self):
		return frappe.get_doc("Raven Message Action", {"action_name": HIVE_ACTION})

	def test_fills_options_and_turns_the_form_on(self):
		sync_form_options()
		options = {field.fieldname: field.options for field in self.action().fields}
		self.assertTrue(self.action().enabled)
		self.assertEqual(options["project"], APOLLO)
		self.assertEqual(options["assignee"], ADA)

	def test_no_sites_turns_the_form_off(self):
		sync_form_options()
		self.sites.clear()
		sync_form_options()
		self.assertFalse(self.action().enabled)

	def test_unreachable_site_keeps_the_options(self):
		sync_form_options()
		self.patch_client(list_projects=self.unreachable)
		sync_form_options()
		self.assertTrue(self.action().enabled)


class TestHiveClient(IntegrationTestCase):
	"""The REST plumbing: auth header, query shape, error surfacing."""

	def test_auth_header_uses_token_scheme(self):
		site = FakeSite()
		with patch("bwh_bot.hive_client.get_decrypted_password", return_value="s3cret"):
			self.assertEqual(hive_client._auth_header(site), "token key:s3cret")

	def test_missing_secret_is_a_clear_error(self):
		site = FakeSite()
		with patch("bwh_bot.hive_client.get_decrypted_password", return_value=None):
			with self.assertRaises(HiveSiteError) as cm:
				hive_client._auth_header(site)
		self.assertIn("no API secret", str(cm.exception))

	def test_trailing_slash_in_site_url_does_not_double_up(self):
		site = FakeSite(url="https://hive.example.com/")
		self.assertEqual(
			hive_client.task_url(site, "TASK-1"), "https://hive.example.com/app/hive-task/TASK-1"
		)

	def test_label_falls_back_to_host(self):
		self.assertEqual(hive_client.site_label(FakeSite(label=None)), "hive.example.com")

	def test_http_error_is_wrapped_with_the_site_label(self):
		site = FakeSite()

		class Response:
			status_code = 403
			text = "forbidden"

			def json(self):
				return {"exception": "frappe.PermissionError: not allowed"}

		with patch("bwh_bot.hive_client.get_decrypted_password", return_value="s"):
			with patch("bwh_bot.hive_client.requests.request", return_value=Response()):
				with self.assertRaises(HiveSiteError) as cm:
					hive_client._request(site, "GET", "/api/resource/Hive Project")

		message = str(cm.exception)
		self.assertIn("Hive", message)
		self.assertIn("403", message)
		self.assertIn("PermissionError", message)

	def test_unreachable_host_is_wrapped(self):
		import requests

		site = FakeSite()
		with patch("bwh_bot.hive_client.get_decrypted_password", return_value="s"):
			with patch(
				"bwh_bot.hive_client.requests.request",
				side_effect=requests.ConnectionError("dns failure"),
			):
				with self.assertRaises(HiveSiteError) as cm:
					hive_client._request(site, "GET", "/api/resource/Hive Project")

		self.assertIn("Could not reach", str(cm.exception))

	def test_create_task_returns_the_remote_name(self):
		site = FakeSite()
		with patch.object(hive_client, "_request", return_value={"data": {"name": "TASK-42"}}):
			name = hive_client.create_task(
				site,
				title="T",
				project="P",
				status=DEFAULT_STATUS,
				start_date="2026-08-01",
				due_date="2026-08-02",
			)
		self.assertEqual(name, "TASK-42")

	def test_create_task_without_a_name_is_an_error(self):
		site = FakeSite()
		with patch.object(hive_client, "_request", return_value={"data": {}}):
			with self.assertRaises(HiveSiteError):
				hive_client.create_task(
					site,
					title="T",
					project="P",
					status=DEFAULT_STATUS,
					start_date="2026-08-01",
					due_date="2026-08-02",
				)

	def test_list_projects_filters_to_open_and_unarchived(self):
		site = FakeSite()
		captured = {}

		def fake_request(site, method, path, **kwargs):
			captured.update(path=path, params=kwargs.get("params"))
			return {"data": PROJECTS}

		with patch.object(hive_client, "_request", fake_request):
			result = hive_client.list_projects(site)

		self.assertEqual(result, PROJECTS)
		self.assertEqual(captured["path"], "/api/resource/Hive Project")
		self.assertIn("is_archived", captured["params"]["filters"])
		self.assertIn("Open", captured["params"]["filters"])
		self.assertEqual(captured["params"]["limit_page_length"], hive_client.MAX_PROJECTS)

	def test_list_members_filters_to_active_team_members(self):
		site = FakeSite()
		captured = {}

		def fake_request(site, method, path, **kwargs):
			captured.update(path=path, params=kwargs.get("params"))
			return {"data": MEMBERS}

		with patch.object(hive_client, "_request", fake_request):
			result = hive_client.list_members(site)

		self.assertEqual(result, MEMBERS)
		self.assertEqual(captured["path"], "/api/resource/Hive Member")
		self.assertIn("is_active", captured["params"]["filters"])
		self.assertIn("Team", captured["params"]["filters"])
		self.assertEqual(captured["params"]["limit_page_length"], hive_client.MAX_MEMBERS)

	def test_active_sites_skips_disabled_rows(self):
		settings = type("S", (), {"hive_sites": [FakeSite("a"), FakeSite("b", is_active=0)]})()
		with patch("bwh_bot.hive_client.frappe.get_single", return_value=settings):
			self.assertEqual([s.name for s in hive_client.active_sites()], ["a"])

	def test_non_json_response_is_reported(self):
		site = FakeSite()

		class Response:
			status_code = 200
			text = "<html>nope</html>"

			def json(self):
				raise ValueError("not json")

		with patch("bwh_bot.hive_client.get_decrypted_password", return_value="s"):
			with patch("bwh_bot.hive_client.requests.request", return_value=Response()):
				with self.assertRaises(HiveSiteError) as cm:
					hive_client._request(site, "GET", "/api/resource/Hive Project")

		self.assertIn("non-JSON", str(cm.exception))

	def test_error_text_falls_back_to_exc_type(self):
		class Response:
			status_code = 500
			text = ""

			def json(self):
				return {"exc_type": "ValidationError", "exc": "long traceback here"}

		message = hive_client._error_text(Response())
		self.assertEqual(message, "ValidationError")
		self.assertNotIn("traceback", message)

	def test_assign_uses_the_standard_assignment_endpoint(self):
		site = FakeSite()
		captured = {}

		def fake_request(site, method, path, **kwargs):
			captured.update(path=path, json=kwargs.get("json"))
			return {"message": "ok"}

		with patch.object(hive_client, "_request", fake_request):
			hive_client.assign_task(site, "TASK-1", ["ada@example.com"])

		self.assertEqual(captured["path"], "/api/method/frappe.desk.form.assign_to.add")
		self.assertEqual(captured["json"]["doctype"], "Hive Task")
		self.assertEqual(captured["json"]["assign_to"], ["ada@example.com"])
