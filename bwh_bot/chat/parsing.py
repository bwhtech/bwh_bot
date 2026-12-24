"""Pull dates, half days, amounts and choices out of a typed message.

Each function returns what it found and the rest of the text, so whatever is left at the
end is the reason or remark.
"""

import re
from datetime import date, timedelta

from bwh_bot.wfh import FIRST_HALF, FULL_DAY, SECOND_HALF

HALF_DAY = "Half Day"

MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
# Longer phrases first, or "day after tomorrow" would be read as "tomorrow".
RELATIVE_DAYS = {
	"day before yesterday": -2,
	"day after tomorrow": 2,
	"yesterday": -1,
	"today": 0,
	"tomorrow": 1,
}

DAY = r"(?:0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?"
MONTH = (
	r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
	r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
YEAR = r"20[2-9]\d"
DAY_MONTH = rf"{DAY}\s*{MONTH}(?:,?\s+{YEAR})?"
DATE = (
	rf"(?:{'|'.join(RELATIVE_DAYS)}|{'|'.join(WEEKDAYS)}|{YEAR}-\d{{1,2}}-\d{{1,2}}"
	rf"|\d{{1,2}}[/-]\d{{1,2}}[/-]{YEAR}|{DAY_MONTH}|{MONTH}\s+{DAY}(?:,?\s+{YEAR})?)"
)
TO = r"\s*(?:\bto\b|\btill\b|\buntil\b|-|\u2013)\s*"
DATE_RANGE = re.compile(
	rf"(?:\b(?:from|on)\s+)?(?:\bthe\s+)?\b(?:(?P<day>{DAY}){TO}(?P<day_end>{DAY_MONTH})"
	rf"|(?P<start>{DATE})(?:{TO}(?P<end>{DATE}))?)\b",
	re.IGNORECASE,
)

# A range longer than this is a typing mistake, such as "6 jan to 5 jan".
MAX_RANGE = timedelta(days=180)


def take_dates(text, today, earliest):
	"""Returns (from_date, to_date, rest). Dates are None if missing or impossible.

	A date without a year is the first one on or after `earliest`.
	"""
	match = DATE_RANGE.search(text)
	if not match:
		return None, None, text

	if match["day"]:
		start_text = re.sub(rf"^{DAY}", match["day"], match["day_end"], flags=re.IGNORECASE)
		end_text = match["day_end"]
	else:
		start_text, end_text = match["start"], match["end"]

	start = _to_date(start_text, today, earliest)
	end = start
	if start and end_text:
		# "monday" is the one after the start, but "tomorrow" is always counted from today.
		end = _to_date(end_text, today if end_text.lower() in RELATIVE_DAYS else start, start)
	if not end or not start <= end <= start + MAX_RANGE:
		return None, None, text
	return start, end, _without(text, match)


def take_half(text):
	"""Returns First Half, Second Half, Half Day (no half given), Full Day or None, and the rest."""
	match = re.search(
		r"\b(?:(first|1st|second|2nd)\s+half|half[\s-]?day|full[\s-]?day)\b", text, re.IGNORECASE
	)
	if not match:
		return None, text
	if match[0].lower().startswith("full"):
		return FULL_DAY, _without(text, match)
	half = {"first": FIRST_HALF, "1st": FIRST_HALF, "second": SECOND_HALF, "2nd": SECOND_HALF}
	return half.get((match[1] or "").lower(), HALF_DAY), _without(text, match)


def take_amount(text):
	match = re.search(r"(?:₹|\brs\.?|\binr)?\s*(?<![\w.])(\d[\d,]*(?:\.\d+)?)(?!\w)", text, re.IGNORECASE)
	if not match:
		return None, text
	return float(match[1].replace(",", "")), _without(text, match)


def take_choice(text, choices, optional_suffix=""):
	"""Find the choice that is named first. "casual" matches "Casual Leave" if the suffix is "Leave"."""
	found = []
	for choice in choices:
		stem = choice.removesuffix(f" {optional_suffix}")
		suffix = rf"(?:\s+{re.escape(optional_suffix)})?" if stem != choice else ""
		if match := re.search(rf"\b{re.escape(stem)}{suffix}(?!\w)", text, re.IGNORECASE):
			found.append((match.start(), -len(match[0]), choice, match))
	if not found:
		return None, text
	_start, _length, choice, match = min(found, key=lambda item: item[:2])
	return choice, _without(text, match)


def find_note(text):
	"""Returns the new text in "reason: family function" or "change remarks to snacks"."""
	match = re.match(
		r"(?:change\s+)?(?:the\s+)?(?:reason|remarks?|note)\b\s*(?:is\b|to\b|:|-)?\s*(.+)",
		text,
		re.IGNORECASE,
	)
	return match and match[1]


def clean_note(text):
	"""Tidy what is left: "for family function" becomes "family function"."""
	text = " ".join(text.split()).strip(" ,.:;-\u2013")
	return re.sub(r"^(?:for|because(?: of)?|due to|reason|as)\b[\s:,-]*", "", text, flags=re.IGNORECASE)


def _without(text, match):
	return f"{text[: match.start()]} {text[match.end() :]}"


def _to_date(text, today, earliest):
	text = text.lower()
	if text in RELATIVE_DAYS:
		return today + timedelta(days=RELATIVE_DAYS[text])
	if text in WEEKDAYS:
		return today + timedelta(days=(WEEKDAYS.index(text) - today.weekday()) % 7)

	if month := re.search("|".join(MONTHS), text):
		month_number = MONTHS.index(month[0]) + 1
		year = re.search(YEAR, text)
		day = int(re.search(r"\d{1,2}", text.replace(year[0], "") if year else text)[0])
		if year:
			return _make_date(int(year[0]), month_number, day)
		candidates = (_make_date(earliest.year + extra, month_number, day) for extra in (0, 1))
		return next((found for found in candidates if found and found >= earliest), None)

	numbers = [int(number) for number in re.split("[/-]", text)]
	# Year first, or day first as written in India.
	return _make_date(*(numbers if numbers[0] > 31 else reversed(numbers)))


def _make_date(year, month, day):
	try:
		return date(year, month, day)
	except ValueError:
		return None
