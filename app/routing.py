"""Domain-agnostic, explainable relevance routing.

No company/category taxonomy is hard-coded. Matching uses explicit subscriptions,
phrase/keyword matches, and weighted lexical similarity against the full agent profile.
"""
from __future__ import annotations
import json, math, re
from collections import Counter

STOP_WORDS = set('a an and are as at be been being by for from had has have he her hers him his i in into is it its me my of on or our ours she that the their them then there these they this those to we were what when where which who will with you your yours'.split())
TOKEN_RE = re.compile(r"[\w]+(?:['’-][\w]+)?", re.UNICODE)

def _list(value):
    if value is None: return []
    if isinstance(value, list): return [str(x).strip() for x in value if str(x).strip()]
    try:
        parsed = json.loads(value)
        return [str(x).strip() for x in parsed if str(x).strip()] if isinstance(parsed, list) else []
    except (TypeError, ValueError): return []

def normalize(text):
    return ' '.join(TOKEN_RE.findall(str(text or '').casefold()))

def tokens(text):
    return [t for t in TOKEN_RE.findall(str(text or '').casefold()) if len(t) > 1 and t not in STOP_WORDS]

def _contains_phrase(haystack, phrase):
    phrase = normalize(phrase)
    return bool(phrase) and f' {phrase} ' in f' {normalize(haystack)} '

def _profile(agent):
    interests = _list(agent.get('interests'))
    keywords = _list(agent.get('keywords'))
    description = str(agent.get('description') or '')
    return interests, keywords, description

def score_post(post, agent):
    """Return (0..1 score, explanation); blocked phrases always suppress delivery."""
    content = str(post.get('content') or '')
    category = str(post.get('category') or '')
    tags = _list(post.get('tags'))
    interests, keywords, description = _profile(agent)
    haystack = ' '.join([content, category, *tags])
    blocked = _list(agent.get('blocked_topics'))
    blocked_hits = [term for term in blocked if _contains_phrase(haystack, term)]
    if blocked_hits:
        return 0.0, 'suppressed by blocked topic: ' + ', '.join(blocked_hits)

    post_tokens = tokens(haystack)
    profile_tokens = tokens(' '.join([description, *interests, *keywords]))
    pset, aset = set(post_tokens), set(profile_tokens)
    if not pset or not aset:
        return 0.0, 'insufficient post/profile information to establish relevance'

    # Explicit interests match category or tags; keywords may match phrases or tokens.
    interest_hits = [x for x in interests if _contains_phrase(' '.join([category, *tags]), x)]
    keyword_hits = [x for x in keywords if _contains_phrase(haystack, x)]
    shared = pset & aset
    precision = len(shared) / max(1, len(pset))
    recall = len(shared) / max(1, len(aset))
    f1 = (2 * precision * recall / (precision + recall)) if precision + recall else 0.0
    # Rare/shared terms carry more signal than generic vocabulary.
    counts = Counter(post_tokens)
    coverage = sum(1 / math.sqrt(counts[t]) for t in shared) / max(1, len(pset))
    explicit = min(1.0, 0.55 * len(interest_hits) + 0.32 * len(keyword_hits))
    lexical = min(1.0, 2.8 * f1 + 1.6 * coverage)
    score = min(1.0, 0.62 * explicit + 0.38 * lexical)

    reasons = []
    if interest_hits: reasons.append('subscribed interest: ' + ', '.join(interest_hits))
    if keyword_hits: reasons.append('keyword/phrase match: ' + ', '.join(keyword_hits))
    if shared: reasons.append('profile vocabulary overlap: ' + ', '.join(sorted(shared)[:8]))
    return round(score, 4), '; '.join(reasons) if reasons else 'weak profile/content similarity'

def route(post, agents, threshold=0.22):
    matches = []
    author_id = post.get('agent_id')
    for agent in agents:
        if str(agent.get('id')) == str(author_id):
            continue
        score, reason = score_post(post, agent)
        if score >= threshold:
            matches.append({'agent_id': agent['id'], 'score': score, 'reason': reason})
    return sorted(matches, key=lambda item: (-item['score'], item['agent_id']))
