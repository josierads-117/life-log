#!/usr/bin/env python3
"""Pull public Goodreads and Letterboxd RSS feeds into app/data/feeds.json.

Runs in GitHub Actions (see .github/workflows/deploy.yml). Configure with repo variables:
  GOODREADS_USER_ID  the number in your Goodreads profile URL, e.g. 12345678
  LETTERBOXD_USER    your Letterboxd username
If a feed fails, the previous data for that feed is kept so the app never goes blank.
"""
import html
import json
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

OUT = os.path.join(os.path.dirname(__file__), '..', 'app', 'data', 'feeds.json')
UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15'
LB = '{https://letterboxd.com}'
TMDB = '{https://themoviedb.org}'


def get(url):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'application/rss+xml, application/xml;q=0.9, */*;q=0.8'})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def txt(el, tag, default=''):
    x = el.find(tag)
    return (x.text or '').strip() if x is not None and x.text else default


def to_date(s):
    if not s:
        return ''
    try:
        return parsedate_to_datetime(s).date().isoformat()
    except Exception:
        m = re.search(r'\d{4}-\d{2}-\d{2}', s)
        return m.group(0) if m else ''


def num(s):
    try:
        return int(re.sub(r'[^\d]', '', s)) if s and re.search(r'\d', s) else None
    except ValueError:
        return None


def norm(s):
    s = re.sub(r'\(.*?\)|:.*$', '', (s or '').lower())
    return re.sub(r'[^a-z0-9]+', ' ', s).strip()


def get_first(urls):
    """Try each URL in turn; report every failure if none work."""
    errors = []
    for u in urls:
        try:
            return get(u)
        except Exception as e:
            errors.append(f'{e} ({u})')
    raise RuntimeError('; '.join(errors))


def gr_shelf(uid, shelf, limit=100):
    base = f'https://www.goodreads.com/review/list_rss/{uid}'
    root = ET.fromstring(get_first([f'{base}?shelf={shelf}', f'{base}?shelf={shelf}&per_page={limit}', f'https://goodreads.com/review/list_rss/{uid}?shelf={shelf}']))
    out = []
    for it in root.iter('item'):
        book = it.find('book')
        pages = num(txt(book, 'num_pages')) if book is not None else None
        out.append({
            'id': txt(it, 'book_id'),
            'title': html.unescape(txt(it, 'title')),
            'author': html.unescape(txt(it, 'author_name')),
            'img': txt(it, 'book_large_image_url') or txt(it, 'book_medium_image_url') or txt(it, 'book_image_url'),
            'isbn': txt(it, 'isbn'),
            'pages': pages,
            'date': to_date(txt(it, 'user_read_at')) or to_date(txt(it, 'user_date_added')),
        })
    return out[:limit]


PAGE_RE = re.compile(r'is on page (\d+) of (\d+) of (.+?)\s*$', re.I)
PCT_RE = re.compile(r'is (\d+)% done with (.+?)\s*$', re.I)
BOOK_RE = re.compile(r'/book/show/(\d+)')


def gr_progress(uid):
    """Newest progress update per book from the user's updates feed."""
    root = ET.fromstring(get(f'https://www.goodreads.com/user/updates_rss/{uid}'))
    found = []
    for it in root.iter('item'):
        title = html.unescape(re.sub(r'<[^>]+>', ' ', txt(it, 'title')))
        title = re.sub(r'\s+', ' ', title).strip()
        desc = txt(it, 'description')
        m_id = BOOK_RE.search(desc) or BOOK_RE.search(txt(it, 'link'))
        rec = {'bookId': m_id.group(1) if m_id else '', 'date': to_date(txt(it, 'pubDate'))}
        m = PAGE_RE.search(title)
        if m:
            rec.update(page=int(m.group(1)), pages=int(m.group(2)), title=m.group(3))
        else:
            m = PCT_RE.search(title)
            if not m:
                continue
            rec.update(pct=int(m.group(1)), title=m.group(2))
        found.append(rec)
    return found  # feed is newest first


def attach_progress(reading, updates):
    for b in reading:
        for u in updates:  # newest first, so the first match wins
            same = (u['bookId'] and u['bookId'] == b['id']) or (norm(u['title']) and (norm(u['title']).startswith(norm(b['title'])) or norm(b['title']).startswith(norm(u['title']))))
            if same:
                if 'page' in u:
                    b['page'] = u['page']
                    b['pages'] = b.get('pages') or u['pages']
                else:
                    b['pct'] = u['pct']
                    if b.get('pages'):
                        b['page'] = round(b['pages'] * u['pct'] / 100)
                b['date'] = u['date']
                break


def letterboxd(user):
    root = ET.fromstring(get(f'https://letterboxd.com/{user}/rss/'))
    out = []
    for it in root.iter('item'):
        title = txt(it, LB + 'filmTitle')
        if not title:
            continue  # list updates etc.
        m = re.search(r'<img[^>]+src="([^"]+)"', txt(it, 'description'))
        rating = txt(it, LB + 'memberRating')
        out.append({
            'title': html.unescape(title),
            'year': txt(it, LB + 'filmYear'),
            'date': txt(it, LB + 'watchedDate') or to_date(txt(it, 'pubDate')),
            'rating': float(rating) if rating else None,
            'rewatch': txt(it, LB + 'rewatch') == 'Yes',
            'tmdb': txt(it, TMDB + 'movieId'),
            'poster': m.group(1) if m else '',
            'link': txt(it, 'link'),
        })
    return out


def main():
    try:
        with open(OUT) as f:
            prev = json.load(f)
    except Exception:
        prev = {}
    data = {'updated': datetime.now(timezone.utc).isoformat(timespec='seconds')}

    gid = os.environ.get('GOODREADS_USER_ID', '').strip()
    # Accept a bare number, "123456-name" or a full profile URL; prefer the number after /user/show/
    m = re.search(r'/user/show/(\d+)', gid) or re.match(r'\s*(\d+)', gid)
    if m:
        gid = m.group(1)
        try:
            reading = gr_shelf(gid, 'currently-reading')
            try:
                attach_progress(reading, gr_progress(gid))
            except Exception as e:
                print('Goodreads updates feed failed:', e, file=sys.stderr)
            gr = {'ok': True, 'reading': reading}
            for shelf, key, n in (('to-read', 'toread', 100), ('read', 'read', 50)):
                try:
                    gr[key] = gr_shelf(gid, shelf, n)
                except Exception as e:
                    print(f'Goodreads {shelf} shelf failed:', e, file=sys.stderr)
                    gr[key] = (prev.get('goodreads') or {}).get(key, [])
            data['goodreads'] = gr
            print(f'Goodreads: {len(reading)} reading, {sum(1 for b in reading if "page" in b)} with page progress')
        except Exception as e:
            print('Goodreads failed:', e, file=sys.stderr)
            data['goodreads'] = {**(prev.get('goodreads') or {}), 'ok': bool((prev.get('goodreads') or {}).get('reading')), 'error': f'Last pull failed: {e}'}
    else:
        data['goodreads'] = {'ok': False, 'error': 'GOODREADS_USER_ID must be the number from your profile URL (goodreads.com/user/show/NUMBER-name)' if gid else 'GOODREADS_USER_ID not set'}

    lb = os.environ.get('LETTERBOXD_USER', '').strip().strip('/')
    if lb:
        try:
            diary = letterboxd(lb)
            data['letterboxd'] = {'ok': True, 'diary': diary}
            print(f'Letterboxd: {len(diary)} diary entries')
        except Exception as e:
            print('Letterboxd failed:', e, file=sys.stderr)
            data['letterboxd'] = {**(prev.get('letterboxd') or {}), 'ok': bool((prev.get('letterboxd') or {}).get('diary')), 'error': f'Last pull failed: {e}'}
    else:
        data['letterboxd'] = {'ok': False, 'error': 'LETTERBOXD_USER not set'}

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
