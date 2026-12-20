"""Open explicitly permitted local Mac apps without invoking a shell."""
import subprocess

SUPPORTED_APPS = {
    'safari': 'com.apple.Safari',
    'music': 'com.apple.Music',
    'notes': 'com.apple.Notes',
    'calendar': 'com.apple.iCal',
    'reminders': 'com.apple.reminders',
}


def open_app(name, allowed):
    if not isinstance(name, str):
        raise ValueError('Please name an allowed Mac app.')
    key = name.strip().casefold()
    if key not in SUPPORTED_APPS or key not in allowed:
        raise ValueError('That app is not enabled for this assistant.')
    try:
        result = subprocess.run(['/usr/bin/open', '-b', SUPPORTED_APPS[key]], capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError('I could not open that app.') from exc
    if result.returncode:
        raise ValueError('I could not open that app.')
    return f'Opened {key.title()} on your Mac.'
