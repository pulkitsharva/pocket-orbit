"""Read-only Apple Calendar and Reminders integration.

The primary path uses fixed AppleScript (no user-interpolated code) when
macOS Automation permission is available.  If Automation is denied or hangs,
we fall back to the same apps' local SQLite stores opened read-only, so the
assistant still works without prompting the user.  No writes are performed.
"""
import calendar as _calendar
import os
import re
import sqlite3
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

APPLE_EPOCH = 978307200  # 2001-01-01 UTC in Unix seconds
CALENDAR_SCRIPT = r'''
on run argv
    set numberOfDays to item 1 of argv as integer
    set startOffset to item 2 of argv as integer
    set startTime to current date
    if startOffset > 0 then
        set time of startTime to 0
        set startTime to startTime + startOffset * days
    end if
    set endTime to startTime + numberOfDays * days
    set outputLines to {}
    tell application "Calendar"
        repeat with cal in calendars
            set selectedEvents to (every event of cal whose start date is less than endTime and end date is greater than startTime)
            repeat with ev in selectedEvents
                if (count of outputLines) >= 40 then exit repeat
                set end of outputLines to ((summary of ev as text) & tab & (start date of ev as text) & tab & (end date of ev as text))
            end repeat
        end repeat
    end tell
    set AppleScript's text item delimiters to linefeed
    return outputLines as text
end run
'''
REMINDERS_SCRIPT = r'''
on run argv
    set outputLines to {}
    tell application "Reminders"
        repeat with reminderList in lists
            set pending to (every reminder of reminderList whose completed is false)
            repeat with itemRef in pending
                if (count of outputLines) >= 40 then exit repeat
                set itemTitle to name of itemRef as text
                set dueValue to due date of itemRef
                if dueValue is missing value then
                    set dueText to "No due date"
                else
                    set dueText to dueValue as text
                end if
                set end of outputLines to (itemTitle & tab & dueText)
            end repeat
        end repeat
    end tell
    set AppleScript's text item delimiters to linefeed
    return outputLines as text
end run
'''

DEFAULT_CALENDAR_DB = Path.home() / 'Library/Group Containers/group.com.apple.calendar/Calendar.sqlitedb'
DEFAULT_REMINDERS_DIR = Path.home() / 'Library/Group Containers/group.com.apple.reminders/Container_v1/Stores'
_automation_unavailable_until = 0.0
_automation_lock = threading.Lock()


def _timeout():
    try:
        return max(1.0, min(25.0, float(os.getenv('DESK_AGENT_AGENDA_TIMEOUT', '6'))))
    except ValueError:
        return 6.0


def _run(script, args=()):
    """Run fixed AppleScript. A timeout or denial trips a short cooldown so
    every request does not wait on a missing macOS permission prompt."""
    global _automation_unavailable_until
    with _automation_lock:
        if time.monotonic() < _automation_unavailable_until:
            raise ValueError('The Mac app is unavailable or timed out.')
    try:
        result = subprocess.run(['/usr/bin/osascript', '-e', script, *args], capture_output=True,
                                text=True, timeout=_timeout(), check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        with _automation_lock:
            _automation_unavailable_until = time.monotonic() + 120
        raise ValueError('The Mac app is unavailable or timed out.') from exc
    if result.returncode:
        with _automation_lock:
            _automation_unavailable_until = time.monotonic() + 120
        raise ValueError('Could not read the Mac app. Check macOS Automation permission.')
    return result.stdout[:12000]


def _validate_window(days, start_offset_days):
    if (not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 14 or
            not isinstance(start_offset_days, int) or isinstance(start_offset_days, bool) or
            not 0 <= start_offset_days <= 13 or start_offset_days + days > 14):
        raise ValueError('Choose between 1 and 14 days, starting 0 to 13 days from today.')


def calendar(days=1, start_offset_days=0):
    _validate_window(days, start_offset_days)
    try:
        return _run(CALENDAR_SCRIPT, [str(days), str(start_offset_days)]) or 'No upcoming events.'
    except ValueError as fallback_reason:
        try:
            return _calendar_sqlite(days, start_offset_days)
        except (OSError, sqlite3.Error, ValueError):
            raise fallback_reason


def reminders():
    try:
        return _run(REMINDERS_SCRIPT) or 'No incomplete reminders.'
    except ValueError as fallback_reason:
        try:
            return _reminders_sqlite()
        except (OSError, sqlite3.Error, ValueError):
            raise fallback_reason


# ------------------------- read-only SQLite fallback -------------------------

def _open_ro(path):
    return sqlite3.connect(f'file:{quote(str(path))}?mode=ro', uri=True, timeout=2)


def _window_cocoa(days, start_offset_days):
    if start_offset_days > 0:
        now = datetime.now()
        start_day = (now + timedelta(days=start_offset_days)).replace(hour=0, minute=0, second=0, microsecond=0)
        end_day = start_day + timedelta(days=days)
        start_ts = start_day.timestamp()
        end_ts = end_day.timestamp()
    else:
        start_ts = time.time()
        end_ts = start_ts + days * 86400
    return start_ts - APPLE_EPOCH, end_ts - APPLE_EPOCH


def _zone(tz):
    if not tz or tz == '_float':
        return None
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def _cocoa_to_local(ts, zone):
    return datetime.fromtimestamp(ts + APPLE_EPOCH, zone) if zone else datetime.fromtimestamp(ts + APPLE_EPOCH)


def _cocoa_date_utc(ts):
    return datetime.fromtimestamp(ts + APPLE_EPOCH, timezone.utc).date()


def _to_cocoa(year, month, day, hour, minute, second, all_day, zone):
    if all_day:
        return datetime(year, month, day, tzinfo=timezone.utc).timestamp() - APPLE_EPOCH
    if zone:
        return datetime(year, month, day, hour, minute, second, tzinfo=zone).timestamp() - APPLE_EPOCH
    return datetime(year, month, day, hour, minute, second).astimezone().timestamp() - APPLE_EPOCH


def _nth_weekday(year, month, weekday_name, n):
    weekdays = {'MO': 0, 'TU': 1, 'WE': 2, 'TH': 3, 'FR': 4, 'SA': 5, 'SU': 6}
    target = weekdays[weekday_name]
    last_day = _calendar.monthrange(year, month)[1]
    if n > 0:
        first = datetime(year, month, 1).weekday()
        day = 1 + (target - first) % 7 + (n - 1) * 7
    else:
        last = datetime(year, month, last_day).weekday()
        day = last_day - (last - target) % 7 + (n + 1) * 7
    return day if 1 <= day <= last_day else None


def _recurrence_candidates(master, rec, window_start, window_end):
    """Yield (start_cocoa, end_cocoa) for one recurring event."""
    start = master['start_date']
    duration = max(0.0, master['item_end_date'] - start)
    all_day = bool(master['all_day'])
    zone = None if all_day else _zone(master['start_tz'])
    if all_day:
        base_date = _cocoa_date_utc(start)
        base = datetime(base_date.year, base_date.month, base_date.day)
        hour = minute = second = 0
    else:
        base = _cocoa_to_local(start, zone)
        hour, minute, second = base.hour, base.minute, base.second
    freq = int(rec['frequency'] or 0)
    interval = max(1, int(rec['rec_interval'] or 1))
    count = int(rec['rec_count'] or 0)
    specifier = rec['specifier'] or ''
    limit = 0.0
    for field in ('cached_end_date', 'rec_end_date'):
        value = rec[field]
        if isinstance(value, (int, float)) and value > 0:
            limit = min(limit, value + 90000) if limit else value + 90000
    if freq not in (1, 2, 3, 4):
        return
    nth = re.fullmatch(r'D=([+-]\d+)(MO|TU|WE|TH|FR|SA|SU);O=(\d+)', specifier)
    month_days = re.fullmatch(r'M=([\d,]+);S=(-?\d+)', specifier)
    if specifier and not (nth or month_days):
        return  # Unknown rule: do not guess occurrences.
    # Jump close to the requested window for high-frequency rules.
    approximate_days = {1: interval, 2: interval * 7, 3: interval * 28, 4: interval * 365}.get(freq, 30)
    jump = max(0, int((window_start - start - 90 * 86400) / (approximate_days * 86400)))
    k = jump
    while k < 20000:
        if count and k >= count:
            break
        year = base.year
        month = base.month
        day = base.day
        if freq in (1, 2):
            step_days = interval * (7 if freq == 2 else 1)
            d = base + timedelta(days=k * step_days)
            year, month, day = d.year, d.month, d.day
            if not all_day:
                hour, minute, second = d.hour, d.minute, d.second
        elif freq == 3:
            index = base.year * 12 + (base.month - 1) + k * interval
            year, month = index // 12, index % 12 + 1
            last_day = _calendar.monthrange(year, month)[1]
            if month_days:
                allowed = [int(item) for item in month_days.group(1).split(',') if item.isdigit()]
                day = max((item for item in allowed if item <= last_day), default=last_day)
            else:
                day = base.day if base.day <= last_day else 0
                if not day:
                    k += 1
                    continue
        else:  # yearly
            year = base.year + k * interval
            if nth:
                month = int(nth.group(3))
                day = _nth_weekday(year, month, nth.group(2), int(nth.group(1)))
                if not day:
                    k += 1
                    continue
            else:
                month = base.month
                last_day = _calendar.monthrange(year, month)[1]
                if base.day > last_day:
                    k += 1
                    continue
                day = base.day
        start_cocoa = _to_cocoa(year, month, day, hour, minute, second, all_day, zone)
        if limit and start_cocoa > limit:
            break
        if start_cocoa >= window_end:
            break
        if start_cocoa + duration > window_start:
            yield start_cocoa, start_cocoa + duration
        k += 1


def _calendar_line(summary, start, end, all_day):
    title = summary.strip() if isinstance(summary, str) and summary.strip() else '(No title)'
    if all_day:
        return f"{title}\t{_cocoa_date_utc(start).isoformat()} (all day)\t{_cocoa_date_utc(end).isoformat()} (all day)"
    start_dt = datetime.fromtimestamp(start + APPLE_EPOCH)
    end_dt = datetime.fromtimestamp(end + APPLE_EPOCH)
    return f"{title}\t{start_dt.strftime('%a %d %b %Y %H:%M')}\t{end_dt.strftime('%a %d %b %Y %H:%M')}"


def _calendar_sqlite(days, start_offset_days):
    db = Path(os.getenv('DESK_AGENT_CALENDAR_DB', str(DEFAULT_CALENDAR_DB))).expanduser()
    if not db.is_file():
        raise ValueError('Calendar database is unavailable.')
    window_start, window_end = _window_cocoa(days, start_offset_days)
    entries = []
    with _open_ro(db) as conn:
        conn.row_factory = sqlite3.Row
        recurring_ids = {row[0] for row in conn.execute('SELECT owner_id FROM Recurrence') if row[0] is not None}
        rows = conn.execute(
            "SELECT ROWID, summary, start_date, end_date, all_day, start_tz FROM CalendarItem "
            "WHERE start_date IS NOT NULL AND end_date IS NOT NULL AND COALESCE(hidden, 0) = 0 "
            "AND (end_date > ? OR (end_date = start_date AND start_date >= ?)) AND start_date < ?",
            (window_start, window_start, window_end)).fetchall()
        for row in rows:
            if row['ROWID'] in recurring_ids:
                continue
            entries.append((row['start_date'], _calendar_line(row['summary'], row['start_date'], row['end_date'], row['all_day'])))
        exceptions = {}
        try:
            for owner, date in conn.execute('SELECT owner_id, date FROM ExceptionDate'):
                if owner is not None and date is not None:
                    exceptions.setdefault(owner, set()).add(round(float(date)))
        except sqlite3.Error:
            pass
        for row in conn.execute(
                "SELECT ci.ROWID, ci.summary, ci.start_date, ci.end_date AS item_end_date, ci.all_day, ci.start_tz, "
                "r.frequency, r.interval AS rec_interval, r.count AS rec_count, r.cached_end_date, r.end_date AS rec_end_date, r.specifier "
                "FROM Recurrence r JOIN CalendarItem ci ON ci.ROWID = r.owner_id "
                "WHERE ci.start_date IS NOT NULL AND ci.end_date IS NOT NULL AND COALESCE(ci.hidden, 0) = 0 "
                "ORDER BY ci.start_date").fetchall():
            master = dict(row)
            skipped = exceptions.get(row['ROWID'], set())
            for start, end in _recurrence_candidates(master, master, window_start, window_end):
                if round(start) in skipped:
                    continue
                entries.append((start, _calendar_line(row['summary'], start, end, row['all_day'])))
    entries.sort(key=lambda item: item[0])
    lines = [line for _, line in entries[:40]]
    return '\n'.join(lines) if lines else 'No upcoming events.'


def _format_reminder_due(due, display_date, all_day):
    value = due if isinstance(due, (int, float)) and due > 0 else None
    if value is None and isinstance(display_date, (int, float)) and display_date > 0:
        value = display_date
    if value is None:
        return 'No due date'
    if all_day:
        return _cocoa_date_utc(value).isoformat()
    return datetime.fromtimestamp(value + APPLE_EPOCH).strftime('%a %d %b %Y %H:%M')


def _reminders_sqlite():
    directory = Path(os.getenv('DESK_AGENT_REMINDERS_DIR', str(DEFAULT_REMINDERS_DIR))).expanduser()
    if not directory.is_dir():
        raise ValueError('Reminders database is unavailable.')
    entries = []
    seen = set()
    for db in sorted(directory.glob('Data-*.sqlite')):
        if not db.is_file():
            continue
        try:
            with _open_ro(db) as conn:
                tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
                if 'ZREMCDREMINDER' not in tables:
                    continue
                list_join = ''
                list_filter = ''
                if 'ZREMCDBASELIST' in tables:
                    list_join = 'LEFT JOIN ZREMCDBASELIST l ON l.Z_PK = r.ZLIST'
                    list_filter = ' AND COALESCE(l.ZMARKEDFORDELETION, 0) = 0'
                rows = conn.execute(
                    "SELECT r.ZTITLE, r.ZDUEDATE, r.ZDISPLAYDATEDATE, COALESCE(r.ZDISPLAYDATEISALLDAY, 0) "
                    "FROM ZREMCDREMINDER r " + list_join +
                    " WHERE COALESCE(r.ZCOMPLETED, 0) = 0 AND COALESCE(r.ZMARKEDFORDELETION, 0) = 0" + list_filter +
                    " ORDER BY CASE WHEN COALESCE(r.ZDUEDATE, 0) > 0 THEN r.ZDUEDATE ELSE 9e18 END, r.ZTITLE").fetchall()
                for title, due, display_date, all_day in rows:
                    if not isinstance(title, str) or not title.strip():
                        continue
                    due_text = _format_reminder_due(due, display_date, bool(all_day))
                    key = (title.strip().casefold(), due_text)
                    if key in seen:
                        continue
                    seen.add(key)
                    sort_key = due if isinstance(due, (int, float)) and due > 0 else float('inf')
                    entries.append((sort_key, f'{title.strip()}\t{due_text}'))
        except sqlite3.Error:
            continue
    entries.sort(key=lambda item: item[0])
    lines = [line for _, line in entries[:40]]
    return '\n'.join(lines) if lines else 'No incomplete reminders.'
