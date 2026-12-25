"""Curated strategy packs; data only. Article URLs are never fetched during play."""
from collections import Counter
from pathlib import Path
import json
import re
from urllib.parse import urlsplit

from .cards import CARDS, TOPICS


def read_pack(path):
    obj = json.loads(path.read_text(encoding='utf-8-sig'))
    sources = obj['sources']
    for source in sources.values():
        u=urlsplit(source['url'])
        if (u.scheme not in ('https','http') or not u.hostname or u.username or u.password
                or not source['title'].strip() or not source['lang'].strip()):
            raise ValueError(f'Invalid reference in {path.name}')
    for raw in obj['cards']:
        key=raw['id']
        if not re.fullmatch('[a-z][a-z0-9-]{1,95}',key) or raw['topic'] not in TOPICS:
            raise ValueError(f'Invalid guide ID or topic: {key}')
        card={'id':key, 'topic':raw['topic']}
        for field in ('title','advice','stop','rules'):
            s=raw[field]
            if not isinstance(s,str) or not s.strip():raise ValueError(f'{key}: missing {field}')
            card[field]=s.strip()
        for field in ('signals','tools','refs'):
            values=raw[field]
            if not isinstance(values,list) or not values or not all(isinstance(x,str) and x.strip() for x in values):
                raise ValueError(f'{key}: bad {field}')
            card[field]=list(dict.fromkeys(values))
        card['sources']=[{k:sources[r][k] for k in ('title','url','lang')} for r in card.pop('refs')]
        card['pack']=path.stem
        tier=raw.get('tier','strategy')
        card['tier']=tier if tier in ('strategy','reference') else 'strategy'
        yield card


def load(directory):
    library=list(CARDS)
    seen={c['id'] for c in library}
    for p in sorted(directory.glob('*.json')):
        for card in read_pack(p):
            if card['id'] in seen:raise ValueError('Duplicate guide '+card['id'])
            seen.add(card['id'])
            library.append(card)
    return library


LIBRARY=load(Path(__file__).with_name('guides'))
LOOKUP={c['id']:c for c in LIBRARY}
SOURCES={s['url']:s for c in LIBRARY for s in c.get('sources',())}
STATS={'core_cards':len(CARDS),'guide_cards':len(LIBRARY)-len(CARDS),'unique_urls':len(SOURCES),
       'domains':len({urlsplit(u).hostname for u in SOURCES}),'languages':dict(Counter(s['lang'] for s in SOURCES.values())),
       'topic_counts':dict(Counter(c['topic'] for c in LIBRARY)),
       'tier_counts':dict(Counter(c.get('tier','strategy') for c in LIBRARY))}


def related(kit):
    leader=kit['leader']['type'];civ=kit['civilization']['type']
    return [c['id'] for c in LIBRARY if c['topic']=='heritage' and leader in c['signals'] and civ in c['signals']]
