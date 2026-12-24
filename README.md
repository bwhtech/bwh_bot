### BWH Bot Backend

HR, petty cash and Hive automations for [Raven](https://github.com/frappe/raven). The app needs ERPNext, Frappe HR and Raven on the same site.

**Forms.** Open the menu of any message in Raven and choose **Actions**:

- Apply for leave. A reason is required. Leave under 3 days in a row is approved automatically. Longer leave stays in draft for the approver. Adjacent leave of any type counts, also across weekends and holidays.
- Request work from home. Under 3 working days in a row is approved automatically. Longer requests stay in draft until the leave approver submits them. Adjacent work from home counts, also across weekends and holidays.
- Leave and work from home cannot start on a past date. HR can still add those in Frappe HR.
- Add petty cash expense
- Create Hive task (shown when a Hive site is configured)

**Typed commands.** Tag `@BWH Bot` in a channel, or send it a direct message:

- `leave casual 5 jan to 6 jan family function`
- `wfh tomorrow first half`
- `cash 250 food snacks`

The bot replies in a thread under the tagged message, or in the direct message. It asks for anything missing, and saves only after you reply `yes`. In the thread, you can answer without tagging it again. Everyone in the channel can read the thread.

**Automatic messages**

- At 10:30 AM, who is on leave today and who is in the office in the first half
- At 3 PM, who is in the office in the second half
- A holiday tomorrow, from the holiday lists of active employees. Weekly offs are left out.
- Work from home requests to approve and automatic approvals, sent to the leave approver. Approved ones are posted in the channel and sent to the employee.
- Leave requests and automatic approvals, sent to the approver, and approvals or rejections, sent to the employee

A draft Journal Entry for petty cash is created each month.

Approved leave is posted in the channel with the name, type, dates and reason. Rejected and pending leave is not posted.

### Setup

The app creates the **BWH Bot** user and the forms in Raven. In **BWH Bot Settings**, set:

- **Raven Channel**: where the daily lists, approved leave and approved work from home are posted. The bot is added to this channel. To tag it in another channel, add it there as a member, or Raven warns that it will not be notified.
- **Default Cash Account** and **Default Company**: for the petty cash Journal Entry
- **Hive Sites**: optional

Also check these settings in Frappe HR:

- **Leave Type > Maximum Consecutive Leaves Allowed**: set it to 0 for Casual Leave. Frappe HR refuses longer leave outright, also as a draft, so the approver would never see it.
- Leave approvers need a role that can submit an Attendance Request, such as **HR User**, to approve work from home.

### Installation

You can install this app using the [bench](https://github.com/frappe/bench) CLI:

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app $URL_OF_THIS_REPO --branch develop
bench install-app bwh_bot
```

### Contributing

This app uses `pre-commit` for code formatting and linting. Please [install pre-commit](https://pre-commit.com/#installation) and enable it for this repository:

```bash
cd apps/bwh_bot
pre-commit install
```

Pre-commit is configured to use the following tools for checking and formatting your code:

- ruff
- eslint
- prettier
- pyupgrade
### CI

This app can use GitHub Actions for CI. The following workflows are configured:

- CI: Installs this app and runs unit tests on every push to `develop` branch.
- Linters: Runs [Frappe Semgrep Rules](https://github.com/frappe/semgrep-rules) and [pip-audit](https://pypi.org/project/pip-audit/) on every pull request.


### License

mit
