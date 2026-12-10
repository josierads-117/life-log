// Life Log widget for Scriptable (iPhone, iPad, and Mac via iPhone widgets).
// Shows what's coming up, what you're in the middle of, tasks and friends to see.
// Widget parameter (optional): "coming", "carry", "tasks" or "friends" to show just that.
const DATA_URL = '__DATA_URL__';
const APP_URL = '__APP_URL__';

const C = {
  tv: '#e0533d', film: '#2b44e6', book: '#0f7f8c', comic: '#d6427f',
  game: '#7a4fd1', theatre: '#a8322f', exhibition: '#c98a12', friend: '#2f8f5b', task: '#6b6b6b', food: '#3f8f5a',
};
const bg = Color.dynamic(new Color('#f6f4ef'), new Color('#1c1c1e'));
const ink = Color.dynamic(new Color('#1a1a1a'), new Color('#f2f2f2'));
const mute = Color.dynamic(new Color('#6e6a63'), new Color('#9a9a9f'));

const fm = FileManager.local();
const cachePath = fm.joinPath(fm.documentsDirectory(), 'lifelog-widget.json');

async function load() {
  try {
    const r = new Request(DATA_URL + '?t=' + Date.now());
    r.timeoutInterval = 15;
    const d = await r.loadJSON();
    if (d && d.v) { fm.writeString(cachePath, JSON.stringify(d)); return d; }
  } catch (e) { /* offline: use the last copy */ }
  return fm.fileExists(cachePath) ? JSON.parse(fm.readString(cachePath)) : null;
}

function dayDiff(iso) {
  const t = new Date(); t.setHours(12, 0, 0, 0);
  const d = new Date(iso + 'T12:00:00');
  return Math.round((d - t) / 864e5);
}
function when(iso) {
  const n = dayDiff(iso);
  if (n === 0) return 'Today';
  if (n === 1) return 'Tomorrow';
  if (n > 1 && n < 7) return new Date(iso + 'T12:00:00').toLocaleDateString('en-GB', { weekday: 'short' });
  return new Date(iso + 'T12:00:00').toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
}

function heading(w, text) {
  const h = w.addText(text.toUpperCase());
  h.font = Font.semiboldSystemFont(10); h.textColor = mute;
  w.addSpacer(3);
}
function row(w, colour, title, right, sub, small) {
  const s = w.addStack(); s.centerAlignContent(); s.spacing = 6;
  const dot = s.addStack(); dot.size = new Size(6, 6); dot.cornerRadius = 3; dot.backgroundColor = new Color(colour || C.task);
  const t = s.addText(title); t.font = Font.semiboldSystemFont(small ? 12 : 13); t.textColor = ink; t.lineLimit = 1;
  s.addSpacer();
  if (right) { const r = s.addText(right); r.font = Font.mediumSystemFont(11); r.textColor = mute; r.lineLimit = 1; }
  if (sub && !small) {
    const ss = w.addStack(); ss.addSpacer(12);
    const st = ss.addText(sub); st.font = Font.systemFont(11); st.textColor = mute; st.lineLimit = 1;
  }
  w.addSpacer(small ? 3 : 4);
}

function upcoming(d) {
  return (d.up || []).filter(x => dayDiff(x.d) >= 0);
}

async function build() {
  const d = await load();
  const w = new ListWidget();
  w.backgroundColor = bg; w.url = APP_URL; w.setPadding(12, 14, 10, 14);
  w.refreshAfterDate = new Date(Date.now() + 30 * 60 * 1000);
  if (!d) { const t = w.addText('Life Log: open the app once to set up the widget.'); t.font = Font.systemFont(12); t.textColor = mute; return w; }

  const fam = config.widgetFamily || 'large';
  const only = String(args.widgetParameter || '').toLowerCase().trim();
  const up = upcoming(d), on = d.on || [], tk = d.tk || [], fr = d.fr || [];
  const small = fam === 'small';
  const lines = { small: 4, medium: 5, large: 13, extraLarge: 13 }[fam] || 5;

  const sections = [];
  const want = k => !only || only.startsWith(k);
  // today's food: meals for today, plus anything to prep today or tonight
  const food = (d.ki || []).filter(x => dayDiff(x.d) === 0).map(x => [C.food, x.t, x.l, ''])
    .concat((d.kp || []).filter(x => dayDiff(x.d) === 0).map(x => [C.food, x.t, 'Prep', x.f]));
  const foodSec = (!only || only.startsWith('foo') || only.startsWith('kit')) && food.length ? ['Today’s food', food] : null;
  if (want('com') && up.length) sections.push(['Coming up', up.map(x => [C[x.k], x.t, when(x.d), x.l])]);
  if (want('car') && on.length) sections.push(['Carry on', on.map(x => [C[x.k], x.t, x.p || '', x.s])]);
  if (want('tas') && tk.length) sections.push(['Tasks', tk.map(x => [C.task, x.t, x.d ? when(x.d) : '', ''])]);
  if (want('fri') && fr.length) sections.push(['See soon', fr.map(x => [C.friend, x.n, x.a || '', ''])]);
  // after Coming up, so small and medium widgets still lead with Coming up unless set to "food"
  if (foodSec) sections.splice(Math.min(1, sections.length), 0, foodSec);
  if (!sections.length) { const t = w.addText(only ? 'Nothing here right now.' : 'Nothing coming up.'); t.font = Font.systemFont(12); t.textColor = mute; w.addSpacer(); return w; }

  // small and medium: the first section only; large: as many as fit
  let left = lines;
  const subs = fam === 'large' || fam === 'extraLarge';
  for (const [name, rows] of (small || fam === 'medium' ? sections.slice(0, 1) : sections)) {
    if (left < 2) break;
    if (!small) heading(w, name);
    const n = Math.min(rows.length, small ? left : Math.max(1, left - 1), subs ? 4 : 99);
    for (const r of rows.slice(0, n)) row(w, r[0], r[1], r[2], subs && name === 'Coming up' ? r[3] : '', small);
    left -= n + 1;
    if (subs) w.addSpacer(4);
  }
  w.addSpacer();
  const f = w.addText('Updated ' + new Date(d.at).toLocaleString('en-GB', { weekday: 'short', hour: '2-digit', minute: '2-digit' }));
  f.font = Font.systemFont(9); f.textColor = mute;
  return w;
}

const widget = await build();
if (config.runsInWidget) Script.setWidget(widget);
else await widget.presentLarge();
Script.complete();
