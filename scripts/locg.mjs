// Pull your League of Comic Geeks pull list, collection and wish list into app/data/locg.json.
//
// League of Comic Geeks has no public API, so this uses the unofficial "comicgeeks" library,
// which reads the same pages your browser does. It can stop working if their site changes;
// when it fails, the last good data is kept and the error shows in Life Log's Setup page.
//
// Configure with the repo variable LOCG_USER (your League of Comic Geeks username).
import { writeFile, readFile, mkdir } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const OUT = join(dirname(fileURLToPath(import.meta.url)), '..', 'app', 'data', 'locg.json');
const user = (process.env.LOCG_USER || '').trim().replace(/^https?:\/\/(www\.)?leagueofcomicgeeks\.com\/profile\//, '').split(/[/?#]/)[0].replace(/^@/, '');
const BASE = 'https://leagueofcomicgeeks.com';

/* Find the numeric account id. LOCG_USER can be the id itself; otherwise read it from the profile
   pages, and explain clearly what went wrong if it can't be found. */
async function findUserId(cg, name) {
  if (/^\d+$/.test(name)) return { id: Number(name), url: `${BASE}/profile/${name}` };
  try { const u = await cg.fetchUser(name); if (u && u.id) return u; } catch (e) { /* fall through to our own check */ }
  let Impit;
  try { ({ Impit } = await import('impit')); } catch { throw new Error(`User '${name}' not found`); }
  const http = new Impit({ browser: 'chrome' });
  const tried = [];
  for (const path of [`/profile/${name.toLowerCase()}`, `/profile/${name.toLowerCase()}/pull-list`, `/profile/${name}`]) {
    const res = await http.fetch(BASE + path).catch(e => ({ status: 0, text: async () => String(e.message) }));
    const html = await res.text();
    const title = ((html.match(/<title>([^<]*)<\/title>/i) || [])[1] || '').trim();
    tried.push(`${path} → ${res.status}${title ? ` "${title.slice(0, 60)}"` : ''}`);
    if (/just a moment|attention required|cf-chl|challenge-platform/i.test(html))
      throw new Error('League of Comic Geeks showed a bot check to the GitHub server (Cloudflare), so the pull list can\'t be read this way right now');
    const m = html.match(/data-user="(\d+)"/) || html.match(/avatars\/(?:large|medium|small)-(\d+)\./) || html.match(/[?&]user_id=(\d+)/) || html.match(/"user_id"\s*:\s*"?(\d+)/);
    if (m) return { id: Number(m[1]), url: BASE + `/profile/${name.toLowerCase()}` };
    if (res.status === 404) continue;
  }
  throw new Error(`Couldn't find the League of Comic Geeks account '${name}'. Check it matches the part after /profile/ in your profile link, and that your profile is public. (Tried: ${tried.join('; ')})`);
}

async function previous() {
  try { return JSON.parse(await readFile(OUT, 'utf8')); } catch {}
  const repo = process.env.GITHUB_REPOSITORY || '';
  if (repo.includes('/')) {
    const [owner, name] = repo.split('/');
    try {
      const r = await fetch(`https://${owner.toLowerCase()}.github.io/${name}/data/locg.json`);
      if (r.ok) return await r.json();
    } catch {}
  }
  return {};
}

// Comics come out on Wednesdays
function wednesdayOf(d) {
  const x = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate()));
  const shift = (3 - x.getUTCDay() + 7) % 7;
  x.setUTCDate(x.getUTCDate() + (shift > 3 ? shift - 7 : shift));
  return x.toISOString().slice(0, 10);
}

function splitIssue(name) {
  const m = String(name || '').match(/^(.*?)\s*#\s*([\w.½-]+)\b(.*)$/);
  return m ? { series: m[1].trim(), num: m[2] } : { series: String(name || '').trim(), num: '' };
}

/* Everything coming out in the next couple of months, from League of Comic Geeks' public
   new-releases lists (no account needed). Only regular issues and annuals, not variants. */
async function upcomingReleases(cg, prev) {
  const rel = [];
  const now = new Date();
  let failed = 0, lastErr = '';
  for (let w = -1; w <= 9; w++) {
    const week = wednesdayOf(new Date(now.getTime() + w * 7 * 864e5));
    try {
      const list = await cg.fetchReleases(week, { filter: [cg.FilterTypes.Regular, cg.FilterTypes.Annual] });
      for (const c of list) { const { series, num } = splitIssue(c.name); if (num) rel.push([series, num, week]); }
    } catch (e) { failed++; lastErr = e.message; }
  }
  if (!rel.length && failed) return { ok: false, error: `Release lists failed: ${lastErr}`, list: prev.releases || [] };
  return { ok: true, list: rel };
}

async function main() {
  const prev = await previous();
  const out = { updated: new Date().toISOString().slice(0, 19) + 'Z' };
  try {
    const cg = await import('comicgeeks');
    const r = await upcomingReleases(cg, prev);
    out.releases = r.list; out.releasesOk = r.ok; if (!r.ok) out.releasesError = r.error;
    console.log(`League of Comic Geeks releases: ${r.list.length} issues over the next ten weeks${r.ok ? '' : ' (' + r.error + ')'}`);
  } catch (e) { out.releases = prev.releases || []; out.releasesOk = false; out.releasesError = e.message; }
  if (!user) {
    out.ok = false; out.error = 'LOCG_USER not set';
  } else {
    try {
      const cg = await import('comicgeeks');
      const me = await findUserId(cg, user);
      const pulls = [];
      const now = new Date();
      // last week to four weeks ahead
      for (let w = -1; w <= 4; w++) {
        const d = new Date(now.getTime() + w * 7 * 864e5);
        const week = wednesdayOf(d);
        try {
          for (const c of await cg.fetchPulls(me.id, week)) {
            const { series, num } = splitIssue(c.name);
            pulls.push({ name: c.name, series, num, date: week, url: c.url, cover: c.cover, publisher: c.publisher });
          }
        } catch (e) { console.error(`Pull list for ${week} failed:`, e.message); }
      }
      const series = (await cg.fetchCollection(me.id, cg.CollectionTypes.Series).catch(e => { console.error('Collection failed:', e.message); return null; }));
      const wish = (await cg.fetchWishList(me.id, cg.CollectionTypes.Series).catch(e => { console.error('Wish list failed:', e.message); return null; }));
      const tidy = l => (l || []).map(c => ({ name: c.name, url: c.url, cover: c.cover, publisher: c.publisher }));
      Object.assign(out, {
        ok: true,
        profile: me.url,
        pulls,
        series: series ? tidy(series) : (prev.series || []),
        wish: wish ? tidy(wish) : (prev.wish || []),
      });
      console.log(`League of Comic Geeks: ${pulls.length} pulls, ${out.series.length} series in collection, ${out.wish.length} on wish list`);
    } catch (e) {
      console.error('League of Comic Geeks failed:', e.message);
      const keep = { releases: out.releases, releasesOk: out.releasesOk, releasesError: out.releasesError };
      Object.assign(out, prev, keep, { ok: !!(prev.pulls || prev.series), error: `Last pull failed: ${e.message}`, updated: out.updated });
    }
  }
  await mkdir(dirname(OUT), { recursive: true });
  await writeFile(OUT, JSON.stringify(out, null, 1));
}

main().catch(e => { console.error(e); process.exitCode = 0; });
