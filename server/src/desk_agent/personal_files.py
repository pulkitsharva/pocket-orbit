"""Bounded, read-only text access to a user-authorized directory."""
import os
import time
from pathlib import Path

MAX_BYTES = 64 * 1024
MAX_RESULTS = 15
MAX_VISITED = 100000
SEARCH_SECONDS = 3

# Skip dependency/build caches and hidden folders (including credential stores).
PRUNED_DIRS = {
    'node_modules', '__pycache__', '.git', '.hg', '.svn', '.venv', 'venv', 'env',
    '.tox', '.mypy_cache', '.pytest_cache', '.ruff_cache', 'site-packages',
    '.next', '.nuxt', '.cache', '.npm', '.yarn', '.pnpm-store', '.rustup', '.cargo',
    '.gradle', '.m2', '.nvm', '.pyenv', '.rbenv', '.sdkman', '.Trash',
    '.Spotlight-V100', '.fseventsd', 'DerivedData', 'Caches',
}
PRIORITY_DIRS = {'documents': 0, 'desktop': 1, 'downloads': 2}
# Inside ~/Library only document locations are searched; caches, containers and
# app databases are skipped.
LIBRARY_ALLOWED = ('Mobile Documents', 'CloudStorage')


def _root():
    value = os.getenv('DESK_AGENT_FILES_ROOT', '')
    if not value:
        raise ValueError('Personal file access is not configured.')
    root = Path(value).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError('The allowed file folder is unavailable.')
    return root


def _walk_root(root, search_root, state, query):
    """Visit one subtree, respecting shared bounds in state."""
    for directory, dirs, files in os.walk(search_root, topdown=True, onerror=lambda error: None, followlinks=False):
        if state['done']:
            return
        current = Path(directory)
        filtered = []
        for name in dirs:
            if name.startswith('.') or name in PRUNED_DIRS:
                continue
            # Do not descend into symlinked directories.
            candidate = current / name
            try:
                if candidate.is_symlink():
                    continue
            except OSError:
                continue
            filtered.append(name)
        # Put Library last at the home root, and within Library only search the
        # document providers (iCloud Drive and cloud storage folders).
        if current == root:
            filtered = [name for name in filtered if name != 'Library']
            has_library = 'Library' in dirs and (root / 'Library').is_dir()
        else:
            has_library = False
        if current == root / 'Library':
            filtered = [name for name in filtered if name in LIBRARY_ALLOWED]
        filtered.sort(key=lambda name: (PRIORITY_DIRS.get(name.casefold(), 3), name.casefold()))
        if has_library and not state['done']:
            # handled by caller through the separate library queue
            state['library_pending'] = True
        dirs[:] = filtered
        for filename in sorted(files, key=str.casefold):
            if filename.startswith('.'):
                continue
            if state['visited'] >= MAX_VISITED or time.monotonic() >= state['deadline']:
                state['truncated'] = True
                state['done'] = True
                return
            state['visited'] += 1
            if query.casefold() not in filename.casefold():
                continue
            path = current / filename
            try:
                resolved = path.resolve(strict=True)
                relative = resolved.relative_to(root)
                if not resolved.is_file():
                    continue
            except (OSError, ValueError):
                continue
            key = str(relative)
            if key in state['seen']:
                continue
            state['seen'].add(key)
            state['files'].append(key)
            if len(state['files']) >= MAX_RESULTS:
                state['truncated'] = True
                state['done'] = True
                return


def search(query):
    if (not isinstance(query, str) or not query.strip() or len(query) > 100 or
            '/' in query or '\\' in query or query.startswith('.')):
        raise ValueError('Please provide a short file-name search.')
    root = _root()
    state = {'deadline': time.monotonic() + SEARCH_SECONDS, 'visited': 0, 'truncated': False,
             'done': False, 'files': [], 'seen': set(), 'library_pending': False}
    _walk_root(root, root, state, query)
    if state['library_pending'] and not state['done']:
        library = root / 'Library'
        for name in LIBRARY_ALLOWED:
            candidate = library / name
            if candidate.is_dir() and not candidate.is_symlink() and not state['done']:
                _walk_root(root, candidate, state, query)
    if len(state['files']) >= MAX_RESULTS:
        state['truncated'] = True
    return {'files': state['files'], 'truncated': state['truncated']}


def read(path):
    if not isinstance(path, str) or not path or len(path) > 1024 or '\0' in path:
        raise ValueError('Please choose a valid file.')
    root = _root()
    try:
        resolved = (root / path).resolve(strict=True)
        resolved.relative_to(root)
        fd = os.open(resolved, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
        try:
            import stat
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError('Only regular text files can be read.')
            with os.fdopen(fd, 'rb') as stream:
                fd = -1
                data = stream.read(MAX_BYTES + 1)
        finally:
            if fd >= 0:
                os.close(fd)
        if b'\0' in data:
            raise ValueError('Only text files are supported.')
        content = data[:MAX_BYTES].decode('utf-8')
        return {'path': str(resolved.relative_to(root)), 'content': content, 'truncated': len(data) > MAX_BYTES}
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise ValueError('The file is unavailable, outside the allowed folder, or is not UTF-8 text.') from exc
