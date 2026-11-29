# Life Log

One app for TV, films, books, comics, games, theatre, exhibitions, friends and admin tasks.
It runs in the browser on your phone and laptop, works offline, and syncs between devices.

- **Offline first.** Everything saves on the device you're using straight away. Changes you make offline sync the next time you're online.
- **Sync** goes through a private GitHub gist, which only your token can write to.
- **Covers and details** come from TVmaze (TV), Open Library (books and comics), Wikipedia (games, theatre, exhibitions) and TMDB or Wikipedia (films).
- **TV episodes.** Tick off single episodes, whole seasons, everything up to an episode, or the whole show.
- **Goodreads and Letterboxd.** Every 3 hours the site pulls your Goodreads currently-reading shelf (with the page you're on), to-read shelf and recently read books, plus your Letterboxd diary. Anything that matches your shelves is updated automatically. Anything new shows up as a suggestion you can add with one tap.
- **Custom lists** can mix anything ("Recommended by Sam", "Before the sequel"). Each item links to its Letterboxd, Goodreads or League of Comic Geeks page, and you can paste your own link (for example Mezzanine).

---

## Setup (about 10 minutes, all in a web browser)

### 1. Put the files on GitHub
1. Sign in at github.com (or make a free account).
2. Click **+ → New repository**. Name it `life-log`, choose **Public**, and click **Create repository**. (Free GitHub Pages needs a public repo. Your data doesn't live in this repo; it lives in a private gist, so nothing personal is published.)
3. On the new repo page, click **uploading an existing file**. Drag in the `app` folder, the `scripts` folder and `README.md`, then click **Commit changes**.
4. Add the workflow file. Mac Finder hides folders whose names start with a dot, so `.github` often gets left out of a drag and drop. Click **Add file → Create new file**, type the name `.github/workflows/deploy.yml`, paste in the contents of that file from the zip, and commit.

### 2. Turn on the website
1. In the repo, go to **Settings → Pages**. Under *Build and deployment → Source*, choose **GitHub Actions**.
2. Go to **Settings → Secrets and variables → Actions → Variables tab → New repository variable** and add:
   - `GOODREADS_USER_ID`: the number in your Goodreads profile URL. In `goodreads.com/user/show/12345678-alex` it's `12345678`. Your profile has to be public.
   - `LETTERBOXD_USER`: your Letterboxd username.
3. Go to **Actions → Build and deploy Life Log → Run workflow**. After about a minute the site is live at
   **`https://YOUR-GITHUB-USERNAME.github.io/life-log/`**

### 3. Make a sync token
1. Go to github.com → your avatar → **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.
2. Give it a name (for example "Life Log sync") and set the expiry to the longest allowed.
3. Under **Permissions → Account permissions → Gists**, choose **Read and write**. Leave everything else as it is.
4. Generate the token and copy it.
   - Alternative that never expires: a *classic* token with only the **gist** box ticked.

### 4. Connect your devices
- **Laptop:** open the site, click the **Not syncing** pill (top right), paste the token and click **Connect**. This creates the private gist.
- **iPhone:** open the site in Safari, tap **Share → Add to Home Screen**. Open Life Log from the home screen, tap the pill, paste the same token and tap **Connect**. It finds the same gist.
- **Android:** open the site in Chrome, then **⋮ → Add to Home screen** (or **Install app**), then connect the same way.

### 5. Optional: better film posters
Without a key, films are looked up on Wikipedia, which works for most well-known films. For better search and posters, get a free API key at themoviedb.org (Settings → API) and paste it into **Setup → Film posters**.

### 6. Move your Notes list over
**Setup → Import from Notes.** Choose a category (TV, Books, Friends, Admin tasks and so on), paste that part of your note, and import. Ticked checklist items come in as done. Leave *Look up covers* on and each item gets its cover and details.

---

## Good to know
- **Goodreads progress** comes from your public Goodreads updates feed, so it shows the page you last *posted* on Goodreads. You can also type a page number straight into Life Log. Whichever update is newer wins.
- **Feeds refresh every 3 hours.** To refresh now, go to **Actions → Build and deploy Life Log → Run workflow**. GitHub pauses scheduled runs if a repo has no activity for 60 days. It emails you when that happens, and one click re-enables them.
- **Mezzanine and League of Comic Geeks** don't offer any public data, so Life Log links to them (League of Comic Geeks by search) rather than pulling from them.
- **Privacy:** the gist is *secret*. It isn't listed or searchable, but anyone given its exact URL could read it. Don't share the gist link or your token.
- **Backups:** Setup → *Download backup* saves everything as one JSON file. *Restore from file* merges a backup back in.
- **Updating the app:** edit `app/index.html` on GitHub (or upload a new version), and the site redeploys automatically.

## Files
```
app/index.html               the whole app
app/sw.js                    offline support
app/manifest.webmanifest     home-screen install
app/icon*.{svg,png}          icons
scripts/fetch_feeds.py       pulls Goodreads and Letterboxd into app/data/feeds.json
.github/workflows/deploy.yml builds and publishes the site every 3 hours and on each change
```
