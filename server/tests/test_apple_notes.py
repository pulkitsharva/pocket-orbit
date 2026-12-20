from desk_agent import apple_notes


def test_search_falls_back_to_distinct_title_words(monkeypatch):
    def fake_run(script, value):
        items = {'lily': [{'id':'1','title':'Lily Checklist'}, {'id':'2','title':'Lily Recipes'}],
                 'travel': [], 'checklist': [{'id':'1','title':'Lily Checklist'}]}
        return {'notes': items.get(value, []), 'truncated': False}
    monkeypatch.setattr(apple_notes, '_run', fake_run)
    result = apple_notes.search_notes('Lily Travel Checklist Note')
    assert [n['id'] for n in result['notes']] == ['1']
    assert result['match_type'] == 'partial'


def test_exact_results_take_precedence(monkeypatch):
    calls=[]
    def fake_run(script, value):
        calls.append(value)
        return {'notes':[{'id':'1','title':'Exact title'}], 'truncated':False}
    monkeypatch.setattr(apple_notes, '_run', fake_run)
    assert apple_notes.search_notes('Exact title')['notes'][0]['id'] == '1'
    assert calls == ['Exact title']


def test_partial_search_does_not_return_unrelated_single_word_match(monkeypatch):
    def fake_run(script, value):
        return {'notes':[{'id':'1','title':'Lily Recipes'}] if value == 'lily' else [], 'truncated':False}
    monkeypatch.setattr(apple_notes, '_run', fake_run)
    assert apple_notes.search_notes('Lily Travel Checklist')['notes'] == []


def test_fuzzy_title_word_with_exact_anchor(monkeypatch):
    def fake_run(script, value):
        return {'notes':[{'id':'1','title':'Lily Checklist'}] if value == 'checklist' else [], 'truncated':False}
    monkeypatch.setattr(apple_notes, '_run', fake_run)
    assert apple_notes.search_notes('Lady Checklist')['notes'][0]['title'] == 'Lily Checklist'
