"""Small, local preferences; explicit saves and optional inferred preferences.

Only short preference strings are stored. This is not a general conversation
store, and it does not retrain the model.
"""
import json
import os
import tempfile
import threading
from . import settings

MAX_MEMORIES = 30
MAX_LENGTH = 300
_lock = threading.RLock()


def _path():
    return settings.STATE_DIR / 'memories.json'


def list_memories():
    try:
        data = json.loads(_path().read_text())
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        raise ValueError('Saved memories could not be read.') from exc
    if not isinstance(data, list) or any(not isinstance(item, str) or not item.strip() or len(item) > MAX_LENGTH for item in data):
        raise ValueError('Saved memories could not be read.')
    return data


def save_memories(memories):
    settings.STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(settings.STATE_DIR, 0o700)
    except OSError:
        pass
    fd, temp = tempfile.mkstemp(prefix='.memory-', dir=settings.STATE_DIR)
    try:
        with os.fdopen(fd, 'w') as out:
            json.dump(memories, out, ensure_ascii=False)
        os.replace(temp, _path())
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def remember(text):
    if not isinstance(text, str):
        raise ValueError('Please give me a short memory to save.')
    text = ' '.join(text.split())
    if not text or len(text) > MAX_LENGTH:
        raise ValueError('Please give me a short memory to save.')
    with _lock:
        memories = list_memories()
        if any(item.casefold() == text.casefold() for item in memories):
            return False
        if len(memories) >= MAX_MEMORIES:
            raise ValueError('Memory is full; forget something first.')
        save_memories(memories + [text])
        return True


def forget(text):
    """Forget an exact memory, a unique substring, or a 1-based list number."""
    if not isinstance(text, str):
        return False
    query = ' '.join(text.split()).strip()
    if not query:
        return False
    with _lock:
        memories = list_memories()
        index = None
        if query.isdigit():
            index = int(query) - 1
            if not 0 <= index < len(memories):
                raise ValueError('There is no memory with that number.')
            keep = memories[:index] + memories[index + 1:]
        else:
            exact = [i for i, item in enumerate(memories) if item.casefold() == query.casefold()]
            if exact:
                index = exact[0]
            else:
                matches = [i for i, item in enumerate(memories) if query.casefold() in item.casefold()]
                if len(matches) > 1:
                    raise ValueError('Several memories match; please be more specific or use the memory number.')
                if matches:
                    index = matches[0]
            if index is None:
                return False
            keep = memories[:index] + memories[index + 1:]
        if len(keep) == len(memories):
            return False
        save_memories(keep)
        return True
