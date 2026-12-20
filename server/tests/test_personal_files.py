import os
from pathlib import Path

import pytest

from desk_agent import personal_files


def test_file_access_stays_within_authorized_folder(monkeypatch, tmp_path):
    root = tmp_path / 'home'
    root.mkdir()
    (root / 'plan.txt').write_text('A personal plan')
    (tmp_path / 'outside.txt').write_text('not allowed')
    (root / 'link.txt').symlink_to(tmp_path / 'outside.txt')
    (root / 'linkdir').symlink_to(tmp_path)
    monkeypatch.setenv('DESK_AGENT_FILES_ROOT', str(root))
    assert personal_files.read('plan.txt')['content'] == 'A personal plan'
    assert personal_files.search('plan')['files'] == ['plan.txt']
    with pytest.raises(ValueError):
        personal_files.read('../outside.txt')
    with pytest.raises(ValueError):
        personal_files.read('link.txt')
    assert not personal_files.search('link')['files']
    assert not personal_files.search('outside')['files']


def test_search_skips_hidden_and_dependency_folders(monkeypatch, tmp_path):
    root = tmp_path / 'home'
    root.mkdir()
    (root / 'Documents').mkdir()
    (root / 'Documents' / 'recipe.txt').write_text('visible')
    (root / 'node_modules').mkdir()
    (root / 'node_modules' / 'recipe-cache.txt').write_text('hidden from search')
    (root / '.ssh').mkdir()
    (root / '.ssh' / 'recipe-key.txt').write_text('secret')
    (root / '.secret-recipe').write_text('secret')
    (root / 'Library' / 'Caches').mkdir(parents=True)
    (root / 'Library' / 'Caches' / 'recipe.db').write_text('cache')
    monkeypatch.setenv('DESK_AGENT_FILES_ROOT', str(root))
    result = personal_files.search('recipe')
    assert result['files'] == ['Documents/recipe.txt']
    assert result['truncated'] is False
    with pytest.raises(ValueError):
        personal_files.search('.secret')


def test_search_result_limit_sets_truncated(monkeypatch, tmp_path):
    root = tmp_path / 'home'
    root.mkdir()
    for i in range(4):
        (root / f'note-{i}.txt').write_text('x')
    monkeypatch.setenv('DESK_AGENT_FILES_ROOT', str(root))
    monkeypatch.setattr(personal_files, 'MAX_RESULTS', 2)
    result = personal_files.search('note')
    assert result['files'] == ['note-0.txt', 'note-1.txt']
    assert result['truncated'] is True


def test_read_limits_binary_and_utf8(monkeypatch, tmp_path):
    root = tmp_path / 'home'
    root.mkdir()
    (root / 'big.txt').write_text('a' * (personal_files.MAX_BYTES + 20))
    (root / 'binary.dat').write_bytes(b'abc\x00def')
    (root / 'latin1.txt').write_bytes(b'caf\xe9')
    (root / 'folder').mkdir()
    monkeypatch.setenv('DESK_AGENT_FILES_ROOT', str(root))
    result = personal_files.read('big.txt')
    assert result['truncated'] is True
    assert len(result['content']) == personal_files.MAX_BYTES
    with pytest.raises(ValueError):
        personal_files.read('binary.dat')
    with pytest.raises(ValueError):
        personal_files.read('latin1.txt')
    with pytest.raises(ValueError):
        personal_files.read('folder')
    if os.geteuid() != 0:
        locked = root / 'locked.txt'
        locked.write_text('x')
        locked.chmod(0)
        try:
            with pytest.raises(ValueError):
                personal_files.read('locked.txt')
        finally:
            locked.chmod(0o600)


def test_file_tool_disabled_without_configured_root(monkeypatch):
    monkeypatch.delenv('DESK_AGENT_FILES_ROOT', raising=False)
    with pytest.raises(ValueError):
        personal_files.search('anything')
    with pytest.raises(ValueError):
        personal_files.read('anything')
