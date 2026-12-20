"""Read-only Apple Notes access. Note contents are untrusted data."""
import json
from difflib import SequenceMatcher
import re
import subprocess
from html.parser import HTMLParser

MAX_NOTE_CHARS = 12000

class NotesError(ValueError):
    pass

SEARCH_SCRIPT = r'''
function run(argv) {
    var query = argv[0] || "";
    var app = Application("Notes");
    var matches = query ? app.notes.whose({name: {_contains: query}})() : app.notes();
    var result = [];
    for (var i=0; i<Math.min(matches.length, 20); i++) {
        var n = matches[i];
        result.push({id: n.id(), title: n.name(), folder: n.container().name()});
    }
    return JSON.stringify({notes: result, truncated: matches.length > 20});
}
'''
READ_SCRIPT = r'''
function run(argv) {
    var app = Application("Notes");
    var matches = app.notes.whose({id: argv[0]})();
    if (matches.length !== 1) return JSON.stringify({error:"Note not found."});
    var n = matches[0];
    var body = n.body();
    return JSON.stringify({title: n.name(), html: body.slice(0, 80000), truncated: body.length > 80000});
}
'''

class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0
    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'): self.hidden += 1
        if tag in ('p', 'div', 'br', 'li', 'h1', 'h2', 'h3'): self.parts.append('\n')
    def handle_endtag(self, tag):
        if tag in ('script', 'style') and self.hidden: self.hidden -= 1
    def handle_data(self, data):
        if not self.hidden: self.parts.append(data)


def _run(script, value):
    try:
        result = subprocess.run(['/usr/bin/osascript', '-l', 'JavaScript', '-e', script, value], capture_output=True, text=True, timeout=20, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise NotesError('Apple Notes is unavailable or timed out.') from exc
    if result.returncode:
        raise NotesError('Could not access Apple Notes. Check macOS Automation permission.')
    try:
        return json.loads(result.stdout)
    except (ValueError, TypeError) as exc:
        raise NotesError('Apple Notes returned an unexpected response.') from exc


def search_notes(query):
    if not isinstance(query, str) or len(query) > 100:
        raise NotesError('Please provide a short note-title search.')
    result = _run(SEARCH_SCRIPT, query)
    if not isinstance(result, dict) or not isinstance(result.get('notes'), list):
        raise NotesError('Apple Notes returned an unexpected response.')
    if result['notes'] or not query.strip():
        return result
    # Speech often adds words such as "note" or a missing middle word.
    # Search a few distinctive title words and require at least two matches
    # for multi-word queries, so an unrelated partial match is not read.
    terms = list(dict.fromkeys(word.casefold() for word in re.findall(r"[^\W_]+", query)
                               if len(word) >= 3 and word.casefold() not in {'note', 'notes', 'the', 'from', 'my', 'please'}))[:3]
    if not terms:
        return result
    candidates = {}
    incomplete = False
    for term in terms:
        partial = _run(SEARCH_SCRIPT, term)
        if not isinstance(partial, dict) or not isinstance(partial.get('notes'), list):
            raise NotesError('Apple Notes returned an unexpected response.')
        incomplete = incomplete or bool(partial.get('truncated'))
        for note in partial['notes']:
            if isinstance(note, dict) and isinstance(note.get('id'), str) and isinstance(note.get('title'), str):
                candidates[note['id']] = note
    ranked = []
    threshold = min(2, len(terms))
    for note in candidates.values():
        title_terms = set(re.findall(r"[^\W_]+", note['title'].casefold()))
        # A spoken title can contain a misspelled name (e.g. Lily/Lady).
        # Only score similarity against titles found by another exact word;
        # low-confidence candidates still require user clarification.
        unmatched = title_terms.copy()
        score = 0.0
        for term in terms:
            if term in unmatched:
                score += 1
                unmatched.remove(term)
        for term in terms:
            if term in title_terms or not unmatched or len(term) < 4:
                continue
            word = max(unmatched, key=lambda candidate: SequenceMatcher(None, term, candidate).ratio())
            similarity = SequenceMatcher(None, term, word).ratio() if len(word) >= 4 else 0
            if similarity >= 0.5 and term[0] == word[0] and term[-1] == word[-1] and abs(len(term) - len(word)) <= 2:
                score += similarity
                unmatched.remove(word)
        if score >= (1.5 if threshold == 2 else 1):
            exact_count = sum(term in title_terms for term in terms)
            ranked.append((score, note, exact_count < threshold))
    ranked.sort(key=lambda pair: (-pair[0], pair[1]['title'].casefold()))
    return {'notes': [note for _, note, _ in ranked[:20]], 'truncated': incomplete or len(ranked) > 20,
            'match_type': ('fuzzy' if any(item[2] for item in ranked) else 'partial') if ranked else 'none'}


def read_note(note_id):
    if not isinstance(note_id, str) or not note_id or len(note_id) > 1000:
        raise NotesError('Please choose a valid note.')
    result = _run(READ_SCRIPT, note_id)
    if not isinstance(result, dict) or result.get('error'):
        raise NotesError('The note could not be found.')
    if not isinstance(result.get('html'), str) or not isinstance(result.get('title'), str):
        raise NotesError('Apple Notes returned an unexpected response.')
    parser = TextExtractor()
    parser.feed(result['html'])
    text = '\n'.join(line.strip() for line in ''.join(parser.parts).splitlines() if line.strip())
    truncated = len(text) > MAX_NOTE_CHARS or bool(result.get('truncated'))
    return {'title': result['title'], 'content': text[:MAX_NOTE_CHARS], 'truncated': truncated}
