#!/usr/bin/env python3
"""Pull UK theatre and exhibition listings from Data Thistle into app/data/listings.json.

Runs in GitHub Actions. Configure with:
  DATATHISTLE_TOKEN  (repo secret) access token from api.datathistle.com/account
  DATATHISTLE_TOWN   (optional variable) town or towns to cover, comma separated. Default: London
  DATATHISTLE_TAGS_THEATRE / DATATHISTLE_TAGS_EXHIBITION  (optional variables) tags to search,
                     comma separated, if the defaults find nothing

The app uses the file offline: to search when adding a show or exhibition, to fill in
pictures, venues, run dates and booking links on things you already track, and to list
what's on at your venues.

The whole list is fetched at most once a day; in between, the last copy is reused.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone

API = 'https://api.datathistle.com/v1'
OUT = os.path.join(os.path.dirname(__file__), '..', 'app', 'data', 'listings.json')
DAYS_AHEAD = 180
DAYS_BACK = 240         # look back so long runs keep their real opening night, not today's date
MAX_PAGES = 60          # per tag and town: 60 x 20 = 1,200 events
MAX_PLACE_LOOKUPS = 200
FIELDS = ['event_id', 'name', 'schedules', 'website', 'tags', 'links', 'images']
DEFAULT_TAGS = {
    'theatre': ['theatre', 'play', 'musical'],
    'exhibition': ['exhibition'],
}
IMG_RE = re.compile(r'^https?://\S+', re.I)


def iso(dt):
    return dt.strftime('%Y-%m-%dT%H:%M:%S.000Z')


class DT:
    def __init__(self, token):
        self.token = token
        self.calls = 0

    def get(self, path, params=None):
        url = API + path + ('?' + urllib.parse.urlencode(params, doseq=True) if params else '')
        for attempt in range(4):
            req = urllib.request.Request(url, headers={'Authorization': f'Bearer {self.token}', 'Accept': 'application/json',
                                                       'User-Agent': 'LifeLog/1.0 (personal tracker)'})
            try:
                self.calls += 1
                with urllib.request.urlopen(req, timeout=60) as r:
                    return json.loads(r.read())
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < 3:
                    time.sleep(int(e.headers.get('Retry-After') or 15)); continue
                if e.code in (401, 403):
                    body = e.read()[:300].decode('utf-8', 'replace').strip()
                    self.last_refusal = f'HTTP {e.code}' + (f': {body}' if body else '') + (f' [{e.headers.get("WWW-Authenticate")}]' if e.headers.get('WWW-Authenticate') else '')
                    raise RuntimeError(f'Data Thistle rejected the token (HTTP {e.code}). Check the DATATHISTLE_TOKEN secret')
                if e.code >= 500 and attempt < 3:
                    time.sleep(5); continue
                body = e.read()[:300].decode('utf-8', 'replace')
                raise RuntimeError(f'HTTP {e.code} for {path}: {body}')
        raise RuntimeError('Data Thistle kept rate limiting')


def clean_token(t):
    """Accept the token however it was pasted: with 'Bearer ', quotes or stray spaces."""
    t = (t or '').strip().strip('"').strip("'").strip()
    if t.lower().startswith('bearer '):
        t = t[7:].strip()
    return t


def token_report(t):
    """Explain a rejected token without printing it: its shape, and expiry if it carries one."""
    import base64
    bits = [f'{len(t)} characters']
    if any(c.isspace() for c in t):
        bits.append('contains spaces or line breaks')
    parts = t.split('.')
    if len(parts) == 3:
        try:
            pad = parts[1] + '=' * (-len(parts[1]) % 4)
            claims = json.loads(base64.urlsafe_b64decode(pad))
            safe = {k: claims[k] for k in ('iss', 'aud', 'scope', 'scopes', 'type', 'token_type', 'typ') if k in claims}
            bits.append('claims: ' + ', '.join(sorted(claims)) + (f' {json.dumps(safe)}' if safe else ''))
            if 'iat' in claims:
                bits.append(f'issued {datetime.fromtimestamp(int(claims["iat"]), timezone.utc):%d %b %Y %H:%M} UTC')
            if 'exp' in claims:
                exp = datetime.fromtimestamp(int(claims['exp']), timezone.utc)
                bits.append(f'expires {exp:%d %b %Y %H:%M} UTC' + (' (already expired)' if exp < datetime.now(timezone.utc) else ''))
        except Exception:
            pass
    return ', '.join(bits)


def check_token(api, token):
    """Ping first, so a bad token gives one clear message instead of failures everywhere."""
    try:
        r = api.get('/ping')
        return True, ''
    except RuntimeError as e:
        if 'token' in str(e):
            return False, f'Data Thistle rejected the token ({token_report(token)}). Server said: {getattr(api, "last_refusal", "nothing")}. Copy a fresh access token from api.datathistle.com/account and paste only the token into the DATATHISTLE_TOKEN secret'
        return True, ''     # ping itself unavailable: carry on and let the real requests decide


def rows(d):
    """The API may return a bare list or wrap it."""
    if isinstance(d, list):
        return d
    if isinstance(d, dict):
        for k in ('data', 'results', 'events', 'items', 'places'):
            if isinstance(d.get(k), list):
                return d[k]
    return []


def urls_in(x, depth=0):
    """Every https URL inside an images structure, largest-sounding first."""
    found = []
    if depth > 4:
        return found
    if isinstance(x, str):
        if IMG_RE.match(x):
            found.append((0, x))
    elif isinstance(x, dict):
        for k, v in x.items():
            for score, u in urls_in(v, depth + 1):
                kl = str(k).lower()
                bonus = 3 if any(w in kl for w in ('original', 'large', 'full')) else 1 if kl in ('url', 'src', 'href') else -2 if any(w in kl for w in ('thumb', 'small', 'tiny')) else 0
                found.append((score + bonus, u))
    elif isinstance(x, list):
        for i, v in enumerate(x):
            found += [(s - i * 0.01, u) for s, u in urls_in(v, depth + 1)]
    return found


def best_image(images):
    c = sorted(urls_in(images), key=lambda p: -p[0])
    return c[0][1] if c else ''


def day(ts):
    return str(ts or '')[:10] if re.match(r'\d{4}-\d{2}-\d{2}', str(ts or '')) else ''


def link_of(links, kind):
    for l in links or []:
        if isinstance(l, dict) and kind in str(l.get('type', '')).lower() and IMG_RE.match(str(l.get('url', ''))):
            return l['url']
    return ''


def place_of(s):
    p = s.get('place') if isinstance(s.get('place'), dict) else {}
    pid = s.get('place_id') or p.get('place_id') or p.get('id') or ''
    addr = p.get('address') if isinstance(p.get('address'), dict) else {}
    return pid, p.get('name') or '', p.get('town') or addr.get('town') or ''


def compact(ev, kind):
    """One event as a short record: the app only needs this much."""
    scheds = []
    for s in ev.get('schedules') or []:
        if not isinstance(s, dict):
            continue
        perfs = [p for p in (s.get('performances') or []) if isinstance(p, dict)]
        dates = sorted(d for d in [day(p.get('ts')) for p in perfs] + [day(s.get('start_ts')), day(s.get('end_ts'))] if d)
        book = ''
        for p in perfs:
            book = link_of(p.get('links'), 'booking')
            if book:
                break
        pid, pname, town = place_of(s)
        durs = []
        for p in perfs:
            try:
                d = float(p.get('duration') or 0)
            except (TypeError, ValueError):
                d = 0
            if d > 600:
                d /= 60          # seconds, not minutes
            if 20 <= d <= 400:
                durs.append(round(d))
        rt = Counter(durs).most_common(1)[0][0] if durs else 0
        scheds.append({'r': rt, 'p': pid, 'v': pname, 't': town, 's': dates[0] if dates else '', 'e': dates[-1] if dates else '',
                       'b': book or link_of(s.get('links'), 'booking'), 'n': len(perfs)})
    return {'i': ev.get('event_id') or ev.get('id') or '', 'n': (ev.get('name') or '').strip(), 'k': kind,
            'img': best_image(ev.get('images')), 'w': ev.get('website') or link_of(ev.get('links'), 'website') or '',
            'g': [t for t in (ev.get('tags') or []) if isinstance(t, str)][:8], 'sc': scheds}


def shape(x, depth=0):
    """Field names only (no values), printed so a format change is easy to spot in the log."""
    if depth > 4:
        return '…'
    if isinstance(x, dict):
        return {k: shape(v, depth + 1) for k, v in list(x.items())[:25]}
    if isinstance(x, list):
        return [shape(x[0], depth + 1)] if x else []
    return type(x).__name__


def fetch_kind(api, kind, tags, towns, start, end, log):
    out = {}
    for tag in tags:
        got = 0
        for town in towns:
            for page in range(1, MAX_PAGES + 1):
                params = {'tags': [tag], 'min_date': iso(start), 'max_date': iso(end), 'limit': 20, 'page': page, 'order': 'name'}
                if town:
                    params['town'] = town
                batch = rows(api.get('/events', params))
                if page == 1 and batch and 'shape' not in log:
                    log['shape'] = shape(batch[0])
                log['seen'] = log.get('seen', 0) + len(batch)
                for ev in batch:
                    if isinstance(ev, dict):
                        c = compact(ev, kind)
                        if c['i'] and c['n'] and c['i'] not in out:
                            out[c['i']] = c
                            got += 1
                if len(batch) < 20:
                    break
                time.sleep(0.4)
        log['tags'].append(f'{kind} "{tag}": {got}')
    return out


def common_tags(api, towns, start, end):
    """When a tag finds nothing, show which tags are in use so the right ones can be set."""
    c = Counter()
    params = {'min_date': iso(start), 'max_date': iso(end), 'limit': 20}
    if towns and towns[0]:
        params['town'] = towns[0]
    for page in (1, 2, 3):
        for ev in rows(api.get('/events', {**params, 'page': page})):
            c.update(t for t in (ev.get('tags') or []) if isinstance(t, str))
    return ', '.join(t for t, _ in c.most_common(40))


def fill_places(api, events, places, log):
    need = {s['p'] for e in events for s in e['sc'] if s['p'] and not s['v'] and s['p'] not in places}
    looked = 0
    for pid in list(need)[:MAX_PLACE_LOOKUPS]:
        for path in (f'/place/{pid}', f'/places/{pid}'):
            try:
                d = api.get(path)
                d = d[0] if isinstance(d, list) and d else d
                if isinstance(d, dict):
                    addr = d.get('address') if isinstance(d.get('address'), dict) else {}
                    places[pid] = [d.get('name') or '', d.get('town') or addr.get('town') or '']
                    looked += 1
                    break
            except RuntimeError as e:
                if 'token' in str(e):
                    raise
        time.sleep(0.3)
    for e in events:
        for s in e['sc']:
            if s['p'] in places and not s['v']:
                s['v'], s['t'] = places[s['p']][0], s['t'] or places[s['p']][1]
    if need:
        log['places'] = f'{looked} of {len(need)} venues looked up'


def previous():
    try:
        with open(OUT) as f:
            return json.load(f)
    except Exception:
        pass
    repo = os.environ.get('GITHUB_REPOSITORY', '')
    if '/' in repo:
        owner, name = repo.split('/', 1)
        try:
            req = urllib.request.Request(f'https://{owner.lower()}.github.io/{name}/data/listings.json', headers={'User-Agent': 'LifeLog/1.0'})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except Exception:
            pass
    return {}


def split(v):
    return [x.strip() for x in (v or '').split(',') if x.strip()]


def main():
    token = clean_token(os.environ.get('DATATHISTLE_TOKEN'))
    towns = split(os.environ.get('DATATHISTLE_TOWN')) or ['London']
    tags = {k: split(os.environ.get(f'DATATHISTLE_TAGS_{k.upper()}')) or v for k, v in DEFAULT_TAGS.items()}
    prev = previous()
    now = datetime.now(timezone.utc)
    cfgsig = json.dumps([towns, tags, DAYS_BACK, 2], sort_keys=True)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)

    def write(d):
        with open(OUT, 'w') as f:
            json.dump(d, f, ensure_ascii=False, separators=(',', ':'))

    if not token:
        write({**prev, 'ok': False, 'error': 'DATATHISTLE_TOKEN not set'})
        print('Data Thistle: skipped, no DATATHISTLE_TOKEN (add it under Settings → Secrets and variables → Actions)')
        return
    try:
        age = now - datetime.fromisoformat(prev['fetched'])
    except Exception:
        age = timedelta(days=99)
    if prev.get('ok') and prev.get('cfg') == cfgsig and age < timedelta(hours=20) and os.environ.get('GITHUB_EVENT_NAME') != 'push':
        write(prev)
        print(f'Data Thistle: reusing today\'s list ({len(prev.get("events", []))} events, refreshed daily)')
        return

    api = DT(token)
    ok, why = check_token(api, token)
    if not ok:
        print('Data Thistle:', why)
        write({**prev, 'ok': bool(prev.get('events')), 'error': why})
        os.environ['DT_TOKEN_BAD'] = why
        return
    log = {'tags': []}
    start, end = now - timedelta(days=DAYS_BACK), now + timedelta(days=DAYS_AHEAD)
    try:
        events = {}
        for kind in ('theatre', 'exhibition'):
            for k, v in fetch_kind(api, kind, tags[kind], towns, start, end, log).items():
                events.setdefault(k, v)
        # drop runs that finished more than a week ago (they were only fetched to get true opening dates)
        cutoff = (now - timedelta(days=7)).strftime('%Y-%m-%d')
        def current(e):
            ends = [s['e'] or s['s'] for s in e['sc'] if s['e'] or s['s']]
            return not ends or max(ends) >= cutoff
        events = [e for e in events.values() if current(e)]
        places = dict(prev.get('places') or {})
        fill_places(api, events, places, log)
        events.sort(key=lambda e: e['n'].lower())
        data = {'ok': True, 'source': 'Data Thistle', 'fetched': now.isoformat(timespec='seconds'), 'cfg': cfgsig,
                'towns': towns, 'events': events, 'places': places, 'note': '; '.join(log['tags'] + ([log['places']] if 'places' in log else []))}
        print(f'Data Thistle: {sum(e["k"] == "theatre" for e in events)} theatre, {sum(e["k"] == "exhibition" for e in events)} exhibitions '
              f'in {", ".join(towns)} ({api.calls} requests). {data["note"]}')
        print('Data Thistle: with pictures', sum(1 for e in events if e['img']), '· with venue', sum(1 for e in events if any(s['v'] for s in e['sc'])),
              '· with dates', sum(1 for e in events if any(s['s'] for s in e['sc'])))
        if log.get('seen') and not events:
            print(f'Data Thistle: {log["seen"]} events came back but none had an id and name')
        if 'shape' in log:
            print('Data Thistle event fields:', json.dumps(log['shape'])[:1500])
        if any(': 0' in t for t in log['tags']):
            try:
                print('Data Thistle tags in use:', common_tags(api, towns, start, end))
            except Exception as e:
                print('Data Thistle tag check failed:', e)
        write(data)
    except Exception as e:
        print('Data Thistle failed:', e, file=sys.stderr)
        write({**prev, 'ok': bool(prev.get('events')), 'error': f'Last pull failed: {e}'})


# ---------- Cinema listings: every film showing in your town over the next 10 days ----------
CINEMA_OUT = os.path.join(os.path.dirname(__file__), '..', 'app', 'data', 'cinema.json')
CINEMA_DAYS = 10


def prev_file(path, name):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        pass
    repo = os.environ.get('GITHUB_REPOSITORY', '')
    if '/' in repo:
        owner, rname = repo.split('/', 1)
        try:
            req = urllib.request.Request(f'https://{owner.lower()}.github.io/{rname}/data/{name}', headers={'User-Agent': 'LifeLog/1.0'})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except Exception:
            pass
    return {}


def local_time(ts):
    """'2026-12-10T19:30:00Z' -> '2026-12-10T19:30' in UK time."""
    try:
        from zoneinfo import ZoneInfo
        d = datetime.fromisoformat(str(ts).replace('Z', '+00:00'))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(ZoneInfo('Europe/London')).strftime('%Y-%m-%dT%H:%M')
    except Exception:
        return str(ts)[:16]


def cinema_main():
    token = clean_token(os.environ.get('DATATHISTLE_TOKEN'))
    towns = split(os.environ.get('DATATHISTLE_CINEMA_TOWN')) or split(os.environ.get('DATATHISTLE_TOWN')) or ['London']
    tags = split(os.environ.get('DATATHISTLE_TAGS_FILM')) or ['film']
    prev = prev_file(CINEMA_OUT, 'cinema.json')
    now = datetime.now(timezone.utc)
    cfgsig = json.dumps([towns, tags, CINEMA_DAYS, 1])

    def write(d):
        with open(CINEMA_OUT, 'w') as f:
            json.dump(d, f, ensure_ascii=False, separators=(',', ':'))

    if not token:
        write({**prev, 'ok': False, 'error': 'DATATHISTLE_TOKEN not set'})
        return
    try:
        age = now - datetime.fromisoformat(prev['fetched'])
    except Exception:
        age = timedelta(days=99)
    if prev.get('ok') and prev.get('cfg') == cfgsig and age < timedelta(hours=6) and os.environ.get('GITHUB_EVENT_NAME') != 'push':
        write(prev)
        print(f'Cinema listings: reusing the list from {int(age.total_seconds() // 3600)}h ago ({len(prev.get("films", []))} films)')
        return
    if os.environ.get('DT_TOKEN_BAD'):
        write({**prev, 'ok': bool(prev.get('films')), 'error': os.environ['DT_TOKEN_BAD']})
        print('Cinema listings: skipped, the token was rejected (see above)')
        return
    api = DT(token)
    start, end = now, now + timedelta(days=CINEMA_DAYS)
    lo, hi = local_time(iso(start)), local_time(iso(end))
    films, places, log = {}, dict(prev.get('places') or {}), {'tags': []}
    try:
        for tag in tags:
            got = 0
            for town in towns:
                for page in range(1, MAX_PAGES + 1):
                    params = {'tags': [tag], 'min_date': iso(start), 'max_date': iso(end), 'limit': 20, 'page': page, 'order': 'name'}
                    if town:
                        params['town'] = town
                    batch = rows(api.get('/events', params))
                    for ev in batch:
                        if not isinstance(ev, dict):
                            continue
                        eid, name = ev.get('event_id') or '', (ev.get('name') or '').strip()
                        if not eid or not name:
                            continue
                        f = films.setdefault(eid, {'i': eid, 'n': name, 'img': best_image(ev.get('images')),
                                                   'w': ev.get('website') or link_of(ev.get('links'), 'website') or '', 'c': {}})
                        for sc in ev.get('schedules') or []:
                            if not isinstance(sc, dict):
                                continue
                            pid, pname, ptown = place_of(sc)
                            times = sorted({local_time(p.get('ts')) for p in sc.get('performances') or [] if isinstance(p, dict) and p.get('ts')})
                            times = [t for t in times if lo <= t <= hi]
                            if not times:
                                continue
                            book = ''
                            for p in sc.get('performances') or []:
                                if isinstance(p, dict):
                                    book = link_of(p.get('links'), 'booking')
                                    if book:
                                        break
                            key = pid or pname
                            c = f['c'].setdefault(key, {'p': pid, 'v': pname, 't': ptown, 'b': book or link_of(sc.get('links'), 'booking'), 'x': []})
                            c['x'] = sorted(set(c['x']) | set(times))
                        got += 1
                    if len(batch) < 20:
                        break
                    time.sleep(0.4)
            log['tags'].append(f'"{tag}": {got}')
        flist = []
        for f in films.values():
            f['c'] = [c for c in f['c'].values() if c['x']]
            if f['c']:
                flist.append(f)
        fill_places(api, [{'sc': [{'p': c['p'], 'v': c['v'], 't': c['t']} for c in f['c']]} for f in flist], places, log)
        for f in flist:
            for c in f['c']:
                if not c['v'] and c['p'] in places:
                    c['v'], c['t'] = places[c['p']][0], c['t'] or places[c['p']][1]
        flist.sort(key=lambda f: -sum(len(c['x']) for c in f['c']))
        shows = sum(len(c['x']) for f in flist for c in f['c'])
        data = {'ok': True, 'source': 'Data Thistle', 'fetched': now.isoformat(timespec='seconds'), 'cfg': cfgsig, 'towns': towns,
                'days': CINEMA_DAYS, 'films': flist, 'places': places}
        write(data)
        print(f'Cinema listings: {len(flist)} films, {shows} screenings at {len({c["v"] or c["p"] for f in flist for c in f["c"]})} cinemas in {", ".join(towns)} '
              f'({api.calls} requests; tags {"; ".join(log["tags"])})')
        if not flist:
            try:
                print('Cinema listings found nothing. Tags in use:', common_tags(api, towns, start, end))
            except Exception:
                pass
    except Exception as e:
        print('Cinema listings failed:', e, file=sys.stderr)
        write({**prev, 'ok': bool(prev.get('films')), 'error': f'Last pull failed: {e}'})


if __name__ == '__main__':
    main()
    cinema_main()
