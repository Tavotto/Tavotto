"""Date ticks on numeric day axes. The plotted samples stay in their source units."""

from datetime import date, timedelta
from math import ceil, floor, isfinite

from matplotlib import ticker

from .chartmodel import MAX_CALENDAR_MONTHS

_UNIX = date(1970, 1, 1)
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def calendar_day(value, epoch):
    try:
        return _UNIX + timedelta(days=floor(value - epoch))
    except (OverflowError, ValueError):
        return None


class CalendarTicks(ticker.Locator):
    def __init__(self, policy, minor=False):
        self.policy = policy
        self.minor = minor

    def __call__(self):
        lo, hi = sorted(self.axis.get_view_interval())
        epoch = self.policy["unix_day"]
        first, last = calendar_day(lo, epoch), calendar_day(hi, epoch)
        if first is None or last is None:
            raise ValueError("Date axis is outside the supported Gregorian calendar")
        if self.policy["interval"] == "endpoints":
            return [] if self.minor else [lo, hi]
        start = (first.year - 1) * 12 + first.month - 1
        end = (last.year - 1) * 12 + last.month - 1
        if end - start >= MAX_CALENDAR_MONTHS:
            raise ValueError("Monthly date axis exceeds the tick budget")
        ticks = []
        for serial in range(start, end + 1):
            year, month = divmod(serial, 12)
            day = date(year + 1, month + 1, 1)
            val = epoch + (day - _UNIX).days
            if self.minor:
                if (day.year, day.month) == (9999, 12):
                    continue
                following = date(day.year + (day.month == 12), day.month % 12 + 1, 1)
                val += (following - day).days / 2
            if lo <= val <= hi:
                ticks.append(val)
        return ticks


class DayTicks(ticker.Locator):
    def __init__(self, policy, step, minor=False):
        self.policy = policy
        self.step = step
        self.minor = minor

    def _tavotto_step_locator(self, step):
        return DayTicks(self.policy, step)

    def _tavotto_minor_locator(self, visible=True):
        return DayTicks(self.policy, self.step, minor=True) if visible else ticker.NullLocator()

    def __call__(self):
        lo, hi = sorted(self.axis.get_view_interval())
        epoch, step = self.policy["unix_day"], self.step
        # Editing the major interval replaces only the major locator. A
        # midpoint remains relative to that live interval, also after undo.
        if self.minor and isinstance(major := self.axis.get_major_locator(), DayTicks):
            step = major.step
        day = calendar_day(lo, epoch)
        if day is None or calendar_day(hi, epoch) is None:
            raise ValueError("Date axis is outside the supported Gregorian calendar")
        if not isfinite(step) or step < 1 or step != int(step):
            raise ValueError("A daily scale requires a positive whole-day interval")
        first = epoch + ceil(lo - epoch)
        if step % 7 == 0 and "week_start" in self.policy:
            weekday = (day.weekday() + int(first > lo)) % 7
            first += (self.policy["week_start"] - weekday) % 7
        if self.minor:
            first += step / 2
            if first - step >= lo:
                first -= step
        count = max(0, floor((hi - first) / step) + 1)
        at_end = not self.minor and self.policy.get("include_end", False)
        append = at_end and (not count or first + (count - 1) * step < hi)
        if count + append > self.MAXTICKS:
            raise ValueError("Date axis exceeds the tick budget")
        ticks = [first + i * step for i in range(count)]
        if append:
            ticks.append(hi)
        return ticks


class CalendarLabels(ticker.Formatter):
    def __init__(self, policy):
        self.policy = policy

    def __call__(self, value, pos=None):
        epoch = self.policy["unix_day"]
        if not isfinite(value) or (day := calendar_day(value, epoch)) is None:
            return ""
        fmt = self.policy["label"]
        if fmt == "md":
            return f"{day.month}/{day.day}"
        if fmt in ("mdy", "mdy_minute"):
            # Origin's "follow the system" date (formats 0 and 9). The order is
            # fixed rather than taken from this machine's locale.
            label = f"{day.year:04d}/{day.month}/{day.day}"
            if fmt == "mdy":
                return label
        else:
            label = day.isoformat()
        if fmt == "month_year":
            previous = (
                calendar_day(self.locs[pos - 1], epoch)
                if pos and 0 < pos <= len(self.locs)
                else None
            )
            year = f"\n{day.year:04d}" if previous is None or previous.year != day.year else ""
            return _MONTHS[day.month - 1] + year
        if fmt == "iso_date":
            return day.isoformat()
        minutes = int(((value - epoch) % 1) * 1440)
        return f"{label} {minutes // 60:02d}:{minutes % 60:02d}"


def install(axis, policy):
    if policy["interval"] == "days":
        locator = DayTicks(policy, policy["step_days"])
        axis.set_major_locator(locator)
        axis.set_major_formatter(CalendarLabels(policy))
        axis.set_minor_locator(locator._tavotto_minor_locator(policy["midpoint"]))
        return
    axis.set_major_locator(CalendarTicks(policy))
    axis.set_major_formatter(CalendarLabels(policy))
    if policy["midpoint"]:
        axis.set_minor_locator(CalendarTicks(policy, minor=True))
    else:
        axis.set_minor_locator(ticker.NullLocator())
