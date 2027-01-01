# Publishing Desk Dock (for the author)

Keep two separate folders:

- **Project folder** (for example `D:\Projects\desk-dock`): the code you push to GitHub and build releases from.
- **Your own Desk Dock** (the one your phone uses): installed from a release zip like everyone else's.

Never push from the folder your station runs in. It has your key, certificate and data.

## One time

1. **Create the repository:** on GitHub, **New repository** → name `desk-dock` → **Public** → don't add a README,
   licence or .gitignore (the project has them) → **Create**.
2. **Push the project folder** with GitHub Desktop (**Add existing repository** → **Publish**), or:
   ```
   cd D:\Projects\desk-dock
   git init
   git add .
   git status
   git commit -m "Desk Dock 1.0.0"
   git branch -M main
   git remote add origin https://github.com/Srijan-106/desk-dock.git
   git push -u origin main
   ```
   In `git status`, check that no `config.json`, `data.json`, `station.key`, `tls`, `dist` or `.venv` appears.
3. **Make your release key:** open a terminal in the project folder (in File Explorer, type `cmd` in the address
   bar) and run `release.bat --init-key`. It needs Python, like the station. It saves your private key in `C:\Users\<you>\.deskdock\release-signing.key` and puts
   the public half into `updater.py`.
   - **Back up that key file** (a USB stick or a password manager). Without it you can't publish updates that
     existing installs accept.
   - **Never** put it in the project, on GitHub, or anywhere online.
   - Commit and push the changed `updater.py` ("Add release key").
4. **Protect the account:** turn on two-factor authentication on GitHub. In the repository, open **Settings →
   Security → Private vulnerability reporting → Enable** (SECURITY.md tells people to report problems there).

## Every release

1. In `server.py`, raise `VERSION` (for example `"1.0.0"` → `"1.0.1"`). Use `1.0.x` for fixes, `1.x.0` for new features.
2. In `CHANGELOG.md`, add a section at the top:
   ```
   ## 1.0.1

   - Bigger lyrics on the Focus style
   - Fixed: cover art sometimes missing
   ```
   This text is what people see in the phone's update popup. Keep it short and plain.
3. Commit and push.
4. Run **`release.bat`**. It builds the `dist` folder:
   - `desk-dock-v1.0.1.zip` (only the program files, never private ones)
   - `SHA256SUMS.txt` (its checksum) and `SHA256SUMS.sig` (your signature)
   - `release-notes.md` (your CHANGELOG section)
5. On GitHub: **Releases → Draft a new release**
   - **Choose a tag:** type `v1.0.1` → **Create new tag**
   - **Title:** `Desk Dock 1.0.1`
   - **Description:** paste `dist/release-notes.md`
   - **Attach** the three files: the zip, `SHA256SUMS.txt`, `SHA256SUMS.sig`
   - **Publish release** (not pre-release, not draft)

   With the GitHub CLI installed and signed in (`gh auth login`), `release.bat --publish` does step 5 for you.

Within a day, every Desk Dock shows the update popup. To see it right away on your own phone: radio icon →
**Check for updates**.

## Rules that keep updates working

- Version numbers must always go up. A release that isn't newer is ignored.
- Each release needs all three files. Without the signature, installs refuse it.
- Don't change `REPO` or `RELEASE_PUBLIC_KEY` in `updater.py` unless you mean to. Installs only trust that
  repository and that key.
- If a release turns out to be broken, publish a fixed higher version. Installs that fail to start a new version
  put the old one back by themselves.
- Lost the key? Make a new one with `release.bat --init-key --force`, push, release. Existing installs won't
  accept it automatically: tell people to download that version by hand once. After that, updates work again.

## Moving your own station to Desk Dock

After the first release (1.0.0): run `stop.bat` in your Desk Station folder, download the release zip, open the
`Desk Dock` folder inside it, and copy everything in it into your Desk Station folder (**Replace all**). Then run
`start-hidden.bat`. Your `config.json`, data, key and certificate stay, and the phone reloads by itself. From then
on your phone offers updates like everyone else's.
