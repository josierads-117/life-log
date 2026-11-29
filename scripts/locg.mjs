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
const user = (process.env.LOCG_USER || '').trim().replace(/^https?:\/\/(www\.)?leagueofcomicgeeks\.com\/profile\//, '').split('/')[0];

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

async function main() {
  const prev = await previous();
  const out = { updated: new Date().toISOString().slice(0, 19) + 'Z' };
  if (!user) {
    out.ok = false; out.error = 'LOCG_USER not set';
  } else {
    try {
      const cg = await import('comicgeeks');
      const me = await cg.fetchUser(user);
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
      Object.assign(out, prev, { ok: !!(prev.pulls || prev.series), error: `Last pull failed: ${e.message}`, updated: out.updated });
    }
  }
  await mkdir(dirname(OUT), { recursive: true });
  await writeFile(OUT, JSON.stringify(out, null, 1));
}

main().catch(e => { console.error(e); process.exitCode = 0; });
