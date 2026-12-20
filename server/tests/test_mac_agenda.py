import sqlite3
import subprocess
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from desk_agent import mac_agenda


@pytest.fixture(autouse=True)
def reset_automation_cooldown(monkeypatch):
    monkeypatch.setattr(mac_agenda, '_automation_unavailable_until', 0.0)


def cocoa(year, month, day, hour=0, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc).timestamp() - mac_agenda.APPLE_EPOCH


def test_agenda_uses_fixed_script_and_validated_days(monkeypatch):
    calls = []
    monkeypatch.setattr(mac_agenda.subprocess, 'run',
                        lambda args, **kwargs: calls.append(args) or SimpleNamespace(returncode=0, stdout='Event\tdate\tdate'))
    assert mac_agenda.calendar(2).startswith('Event')
    assert calls[0][-2:] == ['2', '0']
    mac_agenda.calendar(1, 1)
    assert calls[1][-2:] == ['1', '1']
    with pytest.raises(ValueError):
        mac_agenda.calendar(999)
    with pytest.raises(ValueError):
        mac_agenda.calendar('2')
    with pytest.raises(ValueError):
        mac_agenda.calendar(1, 1.5)
    with pytest.raises(ValueError):
        mac_agenda.calendar(1, 14)
    with pytest.raises(ValueError):
        mac_agenda.calendar(14, 1)


def test_agenda_falls_back_to_read_only_sqlite_after_timeout(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired('osascript', 1)
    monkeypatch.setattr(mac_agenda.subprocess, 'run', timeout)
    monkeypatch.setattr(mac_agenda, '_calendar_sqlite', lambda days, offset: f'fallback {days} {offset}')
    assert mac_agenda.calendar(3, 2) == 'fallback 3 2'


def test_agenda_falls_back_when_automation_is_denied(monkeypatch):
    monkeypatch.setattr(mac_agenda.subprocess, 'run',
                        lambda *args, **kwargs: SimpleNamespace(returncode=1, stdout='', stderr='Not authorized'))
    monkeypatch.setattr(mac_agenda, '_reminders_sqlite', lambda: 'fallback reminders')
    assert mac_agenda.reminders() == 'fallback reminders'
    # A denial/timeout triggers a cooldown instead of retrying the hanging call every request.
    assert mac_agenda._automation_unavailable_until > 0


@pytest.fixture
def no_automation(monkeypatch):
    def fail(*args, **kwargs):
        raise ValueError('no automation')
    monkeypatch.setattr(mac_agenda, '_run', fail)


def _calendar_db(path):
    conn = sqlite3.connect(path)
    conn.executescript('''
        CREATE TABLE CalendarItem (
            ROWID INTEGER PRIMARY KEY, summary TEXT, start_date REAL, end_date REAL,
            all_day INTEGER, start_tz TEXT, hidden INTEGER DEFAULT 0
        );
        CREATE TABLE Recurrence (
            owner_id INTEGER, frequency INTEGER, interval INTEGER, count INTEGER,
            cached_end_date REAL, end_date REAL, specifier TEXT
        );
        CREATE TABLE ExceptionDate (owner_id INTEGER, date REAL);
    ''')
    return conn


def test_calendar_sqlite_expands_window_recurrences_and_exceptions(monkeypatch, tmp_path, no_automation):
    db = tmp_path / 'calendar.sqlite'
    conn = _calendar_db(db)
    # Fixed window: 20 Dec 2026 00:00 UTC to 1 Jan 2027 00:00 UTC.
    start, end = cocoa(2026, 12, 20), cocoa(2027, 1, 1)
    monkeypatch.setattr(mac_agenda, '_window_cocoa', lambda days, offset: (start, end))
    monkeypatch.setenv('DESK_AGENT_CALENDAR_DB', str(db))
    items = [
        # Non-recurring inside/outside the window.
        (1, 'Inside timed', cocoa(2026, 12, 21, 15), cocoa(2026, 12, 21, 16), 0, 'UTC'),
        (2, 'All day', cocoa(2026, 12, 22), cocoa(2026, 12, 22) + 86399, 1, '_float'),
        (3, 'Outside', cocoa(2027, 1, 5), cocoa(2027, 1, 5, 1), 0, 'UTC'),
        (4, 'Hidden', cocoa(2026, 12, 23), cocoa(2026, 12, 23, 1), 0, 'UTC'),
        # Daily every 30 days.
        (5, 'Every thirty', cocoa(2026, 11, 29), cocoa(2026, 11, 29) + 86399, 1, '_float'),
        # Monthly, last available day at 29 (M=28,29;S=-1), starting Dec 2026.
        (6, 'Month end', cocoa(2026, 12, 29), cocoa(2026, 12, 29) + 86399, 1, '_float'),
        # Yearly last Sunday of March (D=-1SU;O=3).
        (7, 'Clocks', cocoa(2025, 3, 30), cocoa(2025, 3, 30) + 86399, 1, '_float'),
    ]
    for row in items:
        conn.execute('INSERT INTO CalendarItem (ROWID, summary, start_date, end_date, all_day, start_tz) VALUES (?,?,?,?,?,?)', row)
    conn.execute('UPDATE CalendarItem SET hidden = 1 WHERE ROWID = 4')
    recurrences = [
        (5, 1, 30, 0, 0, 0, None),            # every 30 days from 29 Nov -> 29 Dec
        (6, 3, 1, 0, 0, 0, 'M=28,29;S=-1'),
        (7, 4, 1, 6, 0, 0, 'D=-1SU;O=3'),     # 2025..2030, last Sunday March
    ]
    for row in recurrences:
        conn.execute('INSERT INTO Recurrence (owner_id, frequency, interval, count, cached_end_date, end_date, specifier) VALUES (?,?,?,?,?,?,?)', row)
    # Skip the Dec 29 repeated occurrence of item 5.
    conn.execute('INSERT INTO ExceptionDate (owner_id, date) VALUES (?, ?)', (5, cocoa(2026, 12, 29)))
    conn.commit()
    conn.close()
    output = mac_agenda.calendar(14)
    lines = output.splitlines()
    assert any(line.startswith('Inside timed\t') for line in lines)
    assert any(line.startswith('All day\t') for line in lines)
    assert any(line.startswith('Month end\t') for line in lines)
    assert not any(line.startswith('Outside\t') for line in lines)
    assert not any(line.startswith('Hidden\t') for line in lines)
    assert not any(line.startswith('Clocks\t') for line in lines)  # March is outside this window
    # Every thirty started 29 Nov; Dec 29 is excluded, so it should not appear in the 14-day window.
    assert not any(line.startswith('Every thirty\t') for line in lines)


def test_calendar_sqlite_yearly_rule_lands_on_last_sunday(monkeypatch, tmp_path, no_automation):
    db = tmp_path / 'calendar.sqlite'
    conn = _calendar_db(db)
    start, end = cocoa(2027, 3, 25), cocoa(2027, 4, 1)
    monkeypatch.setattr(mac_agenda, '_window_cocoa', lambda days, offset: (start, end))
    monkeypatch.setenv('DESK_AGENT_CALENDAR_DB', str(db))
    conn.execute('INSERT INTO CalendarItem (ROWID, summary, start_date, end_date, all_day, start_tz) VALUES (?,?,?,?,?,?)',
                 (1, 'Clocks', cocoa(2025, 3, 30), cocoa(2025, 3, 30) + 86399, 1, '_float'))
    conn.execute('INSERT INTO Recurrence (owner_id, frequency, interval, count, cached_end_date, end_date, specifier) VALUES (?,?,?,?,?,?,?)',
                 (1, 4, 1, 6, 0, 0, 'D=-1SU;O=3'))
    conn.commit()
    conn.close()
    output = mac_agenda.calendar(7)
    assert output.startswith('Clocks\t2027-03-28 (all day)')


def test_calendar_sqlite_caps_results(monkeypatch, tmp_path, no_automation):
    db = tmp_path / 'calendar.sqlite'
    conn = _calendar_db(db)
    start, end = cocoa(2026, 12, 20), cocoa(2026, 12, 21)
    monkeypatch.setattr(mac_agenda, '_window_cocoa', lambda days, offset: (start, end))
    monkeypatch.setenv('DESK_AGENT_CALENDAR_DB', str(db))
    for i in range(45):
        ts = cocoa(2026, 12, 20, 0) + i * 60
        conn.execute('INSERT INTO CalendarItem (ROWID, summary, start_date, end_date, all_day, start_tz) VALUES (?,?,?,?,?,?)',
                     (i + 1, f'Event {i}', ts, ts + 30, 0, 'UTC'))
    conn.commit()
    conn.close()
    assert len(mac_agenda.calendar(1).splitlines()) == 40


def test_reminders_sqlite_reads_incomplete_and_formats_due(monkeypatch, tmp_path, no_automation):
    directory = tmp_path / 'stores'
    directory.mkdir()
    db = directory / 'Data-test.sqlite'
    conn = sqlite3.connect(db)
    conn.executescript('''
        CREATE TABLE ZREMCDBASELIST (Z_PK INTEGER PRIMARY KEY, ZNAME TEXT, ZMARKEDFORDELETION INTEGER DEFAULT 0);
        CREATE TABLE ZREMCDREMINDER (
            Z_PK INTEGER PRIMARY KEY, ZTITLE TEXT, ZDUEDATE REAL, ZDISPLAYDATEDATE REAL,
            ZDISPLAYDATEISALLDAY INTEGER, ZCOMPLETED INTEGER, ZMARKEDFORDELETION INTEGER, ZLIST INTEGER
        );
    ''')
    conn.execute('INSERT INTO ZREMCDBASELIST (Z_PK, ZNAME) VALUES (1, "Reminders")')
    rows = [
        (1, 'Active timed', cocoa(2026, 12, 21, 9), cocoa(2026, 12, 21, 9), 0, 0, 0, 1),
        (2, 'Active all day', cocoa(2026, 12, 22), cocoa(2026, 12, 22), 1, 0, 0, 1),
        (3, 'No due date', 0, 0, 0, 0, 0, 1),
        (4, 'Completed', cocoa(2026, 12, 20, 9), cocoa(2026, 12, 20, 9), 0, 1, 0, 1),
        (5, 'Deleted', cocoa(2026, 12, 20, 9), cocoa(2026, 12, 20, 9), 0, 0, 1, 1),
    ]
    conn.executemany('INSERT INTO ZREMCDREMINDER (Z_PK, ZTITLE, ZDUEDATE, ZDISPLAYDATEDATE, ZDISPLAYDATEISALLDAY, ZCOMPLETED, ZMARKEDFORDELETION, ZLIST) VALUES (?,?,?,?,?,?,?,?)', rows)
    conn.commit()
    conn.close()
    monkeypatch.setenv('DESK_AGENT_REMINDERS_DIR', str(directory))
    output = mac_agenda.reminders()
    lines = output.splitlines()
    assert len(lines) == 3
    assert lines[0].startswith('Active timed\t') and '2026' in lines[0]
    assert lines[1] == 'Active all day\t2026-12-22'
    assert lines[2] == 'No due date\tNo due date'
    assert 'Completed' not in output and 'Deleted' not in output
