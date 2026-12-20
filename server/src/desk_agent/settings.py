"""Small, local-only preferences. Store a city only on explicit user request."""
import json
import os
import tempfile
from pathlib import Path

DEFAULT_LOCATION = {'city': 'London', 'country': 'United Kingdom', 'latitude': 51.50853, 'longitude': -0.12574}
STATE_DIR = Path(os.getenv('DESK_AGENT_STATE_DIR', Path(__file__).resolve().parents[2] / '.state'))
LOCATION_FILE = STATE_DIR / 'weather-location.json'


def get_location():
    try:
        data = json.loads(LOCATION_FILE.read_text())
        if not isinstance(data, dict) or not isinstance(data.get('city'), str) or not isinstance(data.get('country'), str): raise ValueError()
        lat, lon = float(data['latitude']), float(data['longitude'])
        if not (-90 <= lat <= 90 and -180 <= lon <= 180): raise ValueError()
        return {'city': data['city'], 'country': data['country'], 'latitude': lat, 'longitude': lon}
    except FileNotFoundError:
        return DEFAULT_LOCATION.copy()
    except (ValueError, TypeError, KeyError, OSError):
        raise ValueError('The saved weather location could not be read; please set it again.')


def save_location(location):
    STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(prefix='.location-', dir=STATE_DIR)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(location, stream)
        os.replace(name, LOCATION_FILE)
    finally:
        if os.path.exists(name): os.unlink(name)


def forget_location():
    LOCATION_FILE.unlink(missing_ok=True)
