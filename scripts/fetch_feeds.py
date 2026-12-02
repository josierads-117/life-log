#!/usr/bin/env python3
"""Pull public Goodreads and Letterboxd data into app/data/feeds.json.

Runs in GitHub Actions (see .github/workflows/deploy.yml). Configure with repo variables:
  GOODREADS_USER_ID  the number in your Goodreads profile URL, e.g. 12345678
  LETTERBOXD_USER    your Letterboxd username

Goodreads retired its shelf RSS feeds in late October 2026, so shelves are read from the
public embeddable shelf widget instead. Reading progress ("on page X of Y") is looked for on
the public updates widget and the profile page; if Goodreads doesn't show it there, books
still sync, just without the page number.

If a source fails, the previous data for it is kept so the app never goes blank.
"""
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime

OUT = os.path.join(os.path.dirname(__file__), '..', 'app', 'data', 'feeds.json')
UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15'
LB = '{https://letterboxd.com}'
TMDB = '{https://themoviedb.org}'
GR = 'https://www.goodreads.com'


def get(url):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': '*/*'})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def get_text(url):
    return get(url).decode('utf-8', 'replace')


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


def norm(s):
    s = re.sub(r'\(.*?\)|:.*$', '', (s or '').lower())
    return re.sub(r'[^a-z0-9]+', ' ', s).strip()


def strip_tags(s):
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', s or ''))).strip()


# ---------- Goodreads: shelf widget ----------

def unescape_js(s):
    """Decode a single-quoted JavaScript string literal body."""
    out, i = [], 0
    simple = {'n': '\n', 't': '\t', 'r': '\r', 'b': '\b', 'f': '\f', 'v': '\v', '0': '\0'}
    while i < len(s):
        c = s[i]
        if c != '\\' or i + 1 >= len(s):
            out.append(c); i += 1; continue
        n = s[i + 1]
        if n == 'u' and re.match(r'[0-9a-fA-F]{4}', s[i + 2:i + 6]):
            out.append(chr(int(s[i + 2:i + 6], 16))); i += 6
        elif n == 'x' and re.match(r'[0-9a-fA-F]{2}', s[i + 2:i + 4]):
            out.append(chr(int(s[i + 2:i + 4], 16))); i += 4
        else:
            out.append(simple.get(n, n)); i += 2
    # join UTF-16 surrogate pairs produced by \\uD83D\\uDE00-style escapes
    return ''.join(out).encode('utf-16', 'surrogatepass').decode('utf-16', 'replace')


def widget_html(script):
    m = re.search(r"widget_code\s*=\s*'((?:[^'\\]|\\.)*)'", script)
    if not m:
        raise ValueError('Goodreads widget had no widget_code')
    code = unescape_js(m.group(1))
    if 'widget is not correct' in code:
        raise ValueError('Goodreads says this widget is not correct: check GOODREADS_USER_ID, and that your profile is public')
    return code


def book_id_from_cover(src):
    m = re.search(r'/books/\d+[a-z]/(\d+)[._]', src or '') or re.search(r'/(\d+)(?:\._[^/]*)?\.\w+$', src or '')
    return m.group(1) if m and 'nophoto' not in src else ''


def parse_shelf_widget(code):
    books = []
    for chunk in re.split(r'<div class="gr_custom_each_container_', code)[1:]:
        book_a = re.search(r'gr_custom_book_container_[^>]*>\s*<a([^>]*)>(.*?)</a>', chunk, re.S)
        attrs = book_a.group(1) if book_a else ''
        title = re.search(r'title="([^"]*)"', attrs)
        img = re.search(r'<img[^>]*src="([^"]+)"', book_a.group(2) if book_a else chunk)
        title_a = re.search(r'gr_custom_title_[^>]*>\s*<a[^>]*>(.*?)</a>', chunk, re.S)
        author = re.search(r'gr_custom_author_[^>]*>.*?<a[^>]*>(.*?)</a>', chunk, re.S)
        t = html.unescape(title.group(1)) if title else strip_tags(title_a.group(1)) if title_a else ''
        t = re.sub(r'\s+\'s\b', "'s", t).strip()
        if not t:
            continue
        cover = img.group(1) if img else ''
        bid = book_id_from_cover(cover)
        books.append({
            'id': bid,
            'title': t,
            'author': strip_tags(author.group(1)) if author else '',
            'img': re.sub(r'\._S[XY]\d+_', '', cover) if cover and 'nophoto' not in cover else '',
            'isbn': '',
            'pages': None,
            'date': '',
        })
    return books


def gr_shelf(uid, shelf, limit=100, sort='date_added'):
    q = urllib.parse.urlencode({'shelf': shelf, 'num_books': limit, 'sort': sort, 'order': 'd',
                                'show_author': 1, 'show_cover': 1, 'show_title': 1,
                                'widget_id': f'lifelog{int(time.time())}{shelf[:4]}'})
    return parse_shelf_widget(widget_html(get_text(f'{GR}/review/custom_widget/{uid}?{q}')))


# ---------- Goodreads: dates read (best effort, from your public Read shelf page) ----------

def parse_gr_date(v):
    v = re.sub(r'\s+', ' ', html.unescape(v or '')).strip()
    for fmt, out in (('%b %d, %Y', '%Y-%m-%d'), ('%b %Y', '%Y-%m'), ('%Y', '%Y')):
        try:
            return datetime.strptime(v, fmt).strftime(out)
        except ValueError:
            pass
    return ''


def gr_read_dates(uid, n=100):
    """Book id -> latest date read, from the table view of the Read shelf."""
    q = urllib.parse.urlencode({'shelf': 'read', 'sort': 'date_read', 'order': 'd', 'per_page': n, 'view': 'table'})
    page = get_text(f'{GR}/review/list/{uid}?{q}')
    out = {}
    for row in re.split(r'<tr[^>]+id="review_\d+"', page)[1:]:
        m = BOOK_RE.search(row)
        cell = re.search(r'class="field date_read".*?</td>', row, re.S)
        if not m or not cell:
            continue
        dates = [parse_gr_date(x) for x in re.findall(r'class="date_read_value">([^<]+)<', cell.group(0))]
        dates = sorted((d for d in dates if d), reverse=True)
        if dates:
            out.setdefault(m.group(1), dates[0])
    return out


# ---------- Goodreads: reading progress (best effort) ----------

PAGE_RE = re.compile(r'(?:is )?on page (\d+) of (\d+)', re.I)
PCT_RE = re.compile(r'(\d{1,3})% (?:done|complete)', re.I)
BOOK_RE = re.compile(r'/book/show/(\d+)')


def progress_from_text(text):
    m = PAGE_RE.search(text)
    if m:
        return {'page': int(m.group(1)), 'pages': int(m.group(2))}
    m = PCT_RE.search(text)
    if m:
        return {'pct': int(m.group(1))}
    return None


def update_date(text, today=None):
    today = today or date.today()
    text = re.sub(r'\s+', ' ', text or '').strip()
    for fmt in ('%B %d, %Y', '%b %d, %Y', '%B %d %Y', '%b %d %Y'):
        try:
            d = datetime.strptime(text if '%Y' in fmt and ',' in fmt else f'{text} {today.year}', fmt).date()
        except ValueError:
            continue
        if ',' not in fmt:
            if d > today:
                d = d.replace(year=today.year - 1)
        return d.isoformat()
    return ''


def gr_updates(uid):
    """Progress updates from the public updates widget, newest first."""
    page = get_text(f'{GR}/widgets/user_update_widget?' + urllib.parse.urlencode({'user': uid, 'num_updates': 30}))
    found, current = [], ''
    for chunk in re.split(r'<div class="update[ "]', page)[1:]:
        p = re.match(r'[^>]*>\s*<p[^>]*>(.*?)</p>', chunk, re.S)
        if p:
            current = update_date(strip_tags(p.group(1))) or current
        prog = progress_from_text(strip_tags(chunk))
        if not prog:
            continue
        img = re.search(r'<img[^>]*src="([^"]+)"', chunk)
        link = BOOK_RE.search(chunk)
        title = re.search(r'(?:of|with)\s+<a[^>]*>(.*?)</a>', chunk, re.S)
        found.append({**prog, 'bookId': (link.group(1) if link else '') or book_id_from_cover(img.group(1) if img else ''),
                      'title': strip_tags(title.group(1)) if title else '', 'date': current})
    return found


def gr_profile_progress(uid):
    """Progress shown in the 'currently reading' block of the public profile page."""
    page = get_text(f'{GR}/user/show/{uid}')
    start = page.find('currentlyReadingReviews')
    if start < 0:
        return []
    section = page[start:start + 60000]
    found = []
    for chunk in re.split(r'class="Updates', section)[1:]:
        prog = progress_from_text(strip_tags(chunk))
        link = BOOK_RE.search(chunk)
        title = re.search(r'class="bookTitle"[^>]*>(.*?)</a>', chunk, re.S)
        if prog:
            found.append({**prog, 'bookId': link.group(1) if link else '', 'title': strip_tags(title.group(1)) if title else '', 'date': ''})
    return found


def attach_progress(reading, updates, run_date):
    for b in reading:
        for u in updates:  # newest first, so the first match wins
            ut, bt = norm(u.get('title')), norm(b['title'])
            same = (u.get('bookId') and u['bookId'] == b['id']) or (ut and bt and (ut.startswith(bt) or bt.startswith(ut)))
            if not same:
                continue
            if 'page' in u:
                b['page'], b['pages'] = u['page'], b.get('pages') or u['pages']
            else:
                b['pct'] = u['pct']
            b['date'] = u.get('date') or run_date
            break


# ---------- Letterboxd ----------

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


# ---------- Metron: upcoming comic issues ----------

METRON = 'https://metron.cloud/api/issue/'
RELEASES_OUT = os.path.join(os.path.dirname(__file__), '..', 'app', 'data', 'releases.json')


def metron_upcoming(token, weeks=10):
    """Every issue Metron lists from last week to `weeks` ahead, as [series, number, store date, year began]."""
    start = date.fromordinal(date.today().toordinal() - 8)
    end = date.fromordinal(date.today().toordinal() + weeks * 7)
    url = METRON + '?' + urllib.parse.urlencode({'store_date_range_after': start.isoformat(), 'store_date_range_before': end.isoformat()})
    out, pages = [], 0
    while url and pages < 80:
        req = urllib.request.Request(url, headers={'Authorization': f'Bearer {token}', 'Accept': 'application/json', 'User-Agent': 'LifeLog/1.0 (personal reading tracker)'})
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                d = json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 429 and pages < 79:
                time.sleep(int(e.headers.get('Retry-After') or 20)); continue
            if e.code in (401, 403):
                raise RuntimeError('Metron rejected the token (check the METRON_TOKEN secret)')
            raise
        for it in d.get('results') or []:
            ser = it.get('series') or {}
            name = ser.get('name') if isinstance(ser, dict) else str(ser)
            if name and it.get('number') and it.get('store_date'):
                out.append([name, str(it['number']), it['store_date'], (ser.get('year_began') if isinstance(ser, dict) else None)])
        url = d.get('next'); pages += 1
        time.sleep(3.2)  # stay under 20 requests a minute
    return out


def write_releases(prev_path=RELEASES_OUT):
    token = os.environ.get('METRON_TOKEN', '').strip()
    try:
        with open(prev_path) as f:
            prev = json.load(f)
    except Exception:
        prev = {}
    data = {'updated': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'source': 'Metron'}
    if not token:
        data.update(ok=False, error='METRON_TOKEN not set', list=prev.get('list', []))
        print('Metron: skipped, no METRON_TOKEN (add it under Settings → Secrets and variables → Actions)')
    else:
        try:
            lst = metron_upcoming(token)
            data.update(ok=True, list=lst)
            print(f'Metron: {len(lst)} upcoming issues')
        except Exception as e:
            print('Metron failed:', e, file=sys.stderr)
            data.update(ok=False, error=f'Last pull failed: {e}', list=prev.get('list', []))
    with open(prev_path, 'w') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))


# ---------- main ----------

def previous():
    """Last published feeds.json: the local copy, else the live site's."""
    try:
        with open(OUT) as f:
            return json.load(f)
    except Exception:
        pass
    repo = os.environ.get('GITHUB_REPOSITORY', '')
    if '/' in repo:
        owner, name = repo.split('/', 1)
        try:
            return json.loads(get(f'https://{owner.lower()}.github.io/{name}/data/feeds.json'))
        except Exception:
            pass
    return {}


def main():
    prev = previous()
    run_date = date.today().isoformat()
    data = {'updated': datetime.now(timezone.utc).isoformat(timespec='seconds')}

    raw = os.environ.get('GOODREADS_USER_ID', '').strip()
    # Accept a bare number, "123456-name" or a full profile URL
    m = re.search(r'/user/show/(\d+)', raw) or re.match(r'\s*(\d+)', raw)
    if m:
        gid = m.group(1)
        old = prev.get('goodreads') or {}
        try:
            reading = gr_shelf(gid, 'currently-reading', 50)
            updates, notes = [], []
            for name, fn in (('updates widget', gr_updates), ('profile page', gr_profile_progress)):
                try:
                    found = fn(gid)
                    updates += found
                    notes.append(f'{name}: {len(found)} progress updates')
                except Exception as e:
                    notes.append(f'{name} failed: {e}')
                    print(f'Goodreads {name} failed:', e, file=sys.stderr)
            attach_progress(reading, updates, run_date)
            gr = {'ok': True, 'reading': reading, 'progressNote': '; '.join(notes)}
            for shelf, key, n, sort in (('to-read', 'toread', 100, 'date_added'), ('read', 'read', 50, 'date_read')):
                try:
                    gr[key] = gr_shelf(gid, shelf, n, sort)
                except Exception as e:
                    print(f'Goodreads {shelf} shelf failed:', e, file=sys.stderr)
                    gr[key] = old.get(key, [])
            try:
                dr = gr_read_dates(gid)
                for b in gr.get('read') or []:
                    if b.get('id') in dr:
                        b['date'] = dr[b['id']]
                gr['readDatesNote'] = f'{sum(1 for b in gr.get("read") or [] if b.get("date"))} of {len(gr.get("read") or [])} with a date read'
            except Exception as e:
                gr['readDatesNote'] = f'dates read failed: {e}'
                print('Goodreads dates read failed:', e, file=sys.stderr)
            data['goodreads'] = gr
            print('Goodreads read dates:', gr['readDatesNote'])
            print(f'Goodreads: {len(reading)} reading, {sum(1 for b in reading if "page" in b or "pct" in b)} with progress ({gr["progressNote"]}); '
                  f'{len(gr["toread"])} to-read, {len(gr["read"])} read')
        except Exception as e:
            print('Goodreads failed:', e, file=sys.stderr)
            data['goodreads'] = {**old, 'ok': bool(old.get('reading')), 'error': f'Last pull failed: {e}'}
    else:
        data['goodreads'] = {'ok': False, 'error': 'GOODREADS_USER_ID must be the number from your profile URL (goodreads.com/user/show/NUMBER-name)' if raw else 'GOODREADS_USER_ID not set'}

    lb = os.environ.get('LETTERBOXD_USER', '').strip().strip('/')
    lb = re.sub(r'^https?://(www\.)?letterboxd\.com/', '', lb).split('/')[0]
    if lb:
        try:
            diary = letterboxd(lb)
            data['letterboxd'] = {'ok': True, 'diary': diary}
            print(f'Letterboxd: {len(diary)} diary entries')
        except Exception as e:
            print('Letterboxd failed:', e, file=sys.stderr)
            old = prev.get('letterboxd') or {}
            data['letterboxd'] = {**old, 'ok': bool(old.get('diary')), 'error': f'Last pull failed: {e}'}
    else:
        data['letterboxd'] = {'ok': False, 'error': 'LETTERBOXD_USER not set'}

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
    write_releases()
