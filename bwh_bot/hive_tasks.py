"""Creates tasks on remote Hive sites from the Raven form.

The form's dropdowns hold plain text, so each option carries the record name and the
site label, such as "Apollo (PROJ-00001) · Hive".
"""

import frappe
from frappe import _
from frappe.utils import getdate

from bwh_bot import hive_client
from bwh_bot.hive_client import HiveSiteError
from bwh_bot.message_actions import HIVE_ACTION

DEFAULT_STATUS = "To Do"


def create_hive_task(title, project, start_date, due_date, assignee=None, description=None):
	"""Returns the URL of the new task, and whether it could be assigned."""
	if getdate(due_date) < getdate(start_date):
		frappe.throw(_("End date cannot be before the start date."))

	site = _find_site(project)
	project_name = _find_name(project, _project_options(site))
	user = _find_name(assignee, _member_options(site)) if assignee else None

	task = hive_client.create_task(
		site,
		title=title,
		project=project_name,
		status=DEFAULT_STATUS,
		start_date=start_date,
		due_date=due_date,
		description=description,
	)
	return hive_client.task_url(site, task), _assign(site, task, user)


def sync_form_options():
	"""Refresh the projects and members offered in the form. Without a site, the form is turned off."""
	name = frappe.db.get_value("Raven Message Action", {"action_name": HIVE_ACTION})
	if not name:
		return

	sites = hive_client.active_sites()
	try:
		projects = [option for site in sites for option in _project_options(site)]
		members = [option for site in sites for option in _member_options(site)]
	except HiveSiteError:
		# Keep the options from the last successful sync.
		frappe.log_error("BWH Bot: could not refresh Hive options")
		return

	action = frappe.get_doc("Raven Message Action", name)
	action.enabled = bool(projects)
	for field in action.fields:
		if field.fieldname == "project":
			field.options = "\n".join(projects)
		elif field.fieldname == "assignee":
			field.options = "\n".join(members)
	action.save(ignore_permissions=True)


def _assign(site, task, user):
	"""The task already exists by now, so a failure here must not look like a failed task."""
	if not user:
		return True
	try:
		hive_client.assign_task(site, task, [user])
	except HiveSiteError:
		frappe.log_error("BWH Bot: could not assign Hive task", f"{task} to {user} on {site.site_url}")
		return False
	return True


def _project_options(site):
	return {
		_option(site, row.get("title"), row["name"]): row["name"] for row in hive_client.list_projects(site)
	}


def _member_options(site):
	return {
		_option(site, row.get("member_name"), row["user"]): row["user"]
		for row in hive_client.list_members(site)
	}


def _option(site, label, name):
	text = f"{label} ({name})" if label else name
	return " ".join(f"{text}{_site_suffix(site)}".split())


def _site_suffix(site):
	return f" · {hive_client.site_label(site)}"


def _find_site(option):
	for site in hive_client.active_sites():
		if option.endswith(_site_suffix(site)):
			return site
	frappe.throw(_("The Hive site for {0} is no longer configured.").format(option))


def _find_name(option, options):
	if option not in options:
		frappe.throw(_("{0} is not available on the selected project's Hive site.").format(option))
	return options[option]
