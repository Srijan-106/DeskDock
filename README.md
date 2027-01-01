# Desk Dock

**Turn an old Android phone into a desk panel for your Windows laptop:** clocks, a deck of shortcut buttons,
a record-player music display with live lyrics, and a volume slider. It runs in the phone's Chrome, with nothing
to install on the phone. The phone and laptop talk over an encrypted connection, and new versions install from
the phone with one tap.

<img width="1248" height="576" alt="music" src="https://github.com/user-attachments/assets/110956e1-4af0-464e-bc2e-07fb5ae5cf68" />


| | |
|---|---|
| ![Big clock](docs/screenshots/clock.jpg) | ![Record player](docs/screenshots/music.jpg) |
| ![Live lyrics](docs/screenshots/lyrics.jpg) | ![Deck](docs/screenshots/deck.jpg) |

<sub>Screenshots use demo data.</sub>

**What you need:** a Windows 10 or 11 laptop with [Python 3.12 or 3.13](https://www.python.org/downloads/), and an
Android phone with Chrome (Android 10 or newer recommended) on the same Wi-Fi or on the laptop's hotspot.

**Download:** get the latest `desk-dock-vX.Y.Z.zip` from [Releases](https://github.com/Srijan-106/DeskDock/releases/latest),
not the green "Code" button.

**Swipe up or down** to move between the tabs (Home → Deck → Music). Music only appears while something is playing. **Swipe left or right** to change the style inside a tab. The **slider on the right edge** sets the laptop's volume (tap the speaker icon to mute).

- **Home:** four faces. Each one shows the laptop's battery, CPU temperature and the phone's battery.
  1. Dashboard: clock, weather, **apps open on the laptop** (the one you're using has a green ring; tap one to switch to it, tap ✕ twice to close it), to-do list, exam countdowns, CPU/RAM/temperature/battery, and a music bar while a song plays
  2. Big clock with seconds, date and weather
  3. Analog clock and month calendar (exam days are marked with a dot)
  4. Countdown to your next exam in days : hours : minutes : seconds (tap it to switch exams)
- **Deck:** buttons that open apps and websites or press shortcuts on the laptop, each with the same icon Windows shows for that app (taskbar / Start menu), Microsoft Store apps included. A **green ring** means that app or website is open on the laptop; a **glowing** ring means it's the one you're using. Tap the **pencil** on the left bar to add websites, rename buttons, pick which browser a website opens in, reorder, or hide buttons.
- **Music:** shows up by itself when **Spotify** or **YouTube** plays (a Coursera lecture or any other website doesn't count), and goes away 2 minutes after you pause. Four styles:
  1. Record player: the album cover is the record's label, and the tonearm moves across as the song plays
  2. Cassette: a clear retro tape, with the reels turning and the tape moving from one side to the other
  3. Big album cover
  4. **Live lyrics**, in three styles (tap the style button at the bottom right): **Scroll** (the whole song moves up), **Focus** (one big line, with the last and next lines around it) and **Karaoke** (the words of each line light up one by one as they're sung)
- **Three looks:** Retro, Ink, and Indigo (Ink's sibling: indigo woodblock colours with gold). Tap the radio icon on the left bar to choose. There you can also turn on **Wallpaper** to use your own pictures as the background.
- **Lock:** the phone locks when the laptop is locked, asleep or off, and unlocks when you sign in to Windows.
- **Secure:** the phone and laptop talk over an encrypted link (https), like a real website. Nobody else on the network can read your key or press your buttons. It only answers devices on your own network (or only the laptop's hotspot, if you choose), and it never falls back to an unencrypted connection.

---

## 1. Laptop: one-time setup

1. Unzip the release somewhere it can stay, for example `D:\Apps\Desk Dock`. Don't run it from inside the zip.
2. Double-click **`setup.bat`**:
   - Click **Run** on the security warning (the scripts aren't digitally signed).
   - It installs what's needed (about a minute).
   - Press **Y** to start Desk Dock by itself every time you sign in.
   - Windows asks for permission once. Click **Yes**. This lets your phone reach the laptop and sets up the start at sign-in.
   - If Windows asks whether Python may use the network, click **Allow**.
3. When it finishes, it shows your **key** and the **address** to type on the phone (`https://…:8766`), plus the one-time setup address (`http://…:8765`). All of it is also saved in `phone-link.txt`.

You need Python 3.12 or 3.13 (from python.org, with **"Add python.exe to PATH"** ticked). Running `setup.bat` again is safe. It stops the old copy first.

### Updates

When a new version comes out, the phone shows **"Update available"** with what's new (the station checks GitHub once a day):

- **Update now:** the laptop downloads it, checks it's genuine, installs it and restarts by itself. The phone reloads into the new version and says "Updated to version …". It takes a few seconds.
- **Later** asks again tomorrow. **Skip this version** waits for the next one.
- You can also check by hand (radio icon on the left bar → **Check for updates**), or double-click **`update.bat`** on the laptop.

**What's kept:** your settings (`config.json`), to-dos and exams (`data.json`), key, certificate and wallpapers are never touched, so the phone needs nothing new.

**What's checked:** updates only come from this project's GitHub Releases, must be signed with the author's key, and must match their checksum. If the new version doesn't start, the old one is put back by itself. See [SECURITY.md](SECURITY.md).

To turn the daily check off, set `"update_check": false` in `config.json`.

## 2. Phone: one-time setup

1. Connect the phone to the same Wi-Fi as the laptop, or to the laptop's **Mobile hotspot** (best on campus or hostel Wi-Fi, see section 7).
2. In Chrome's **address bar** (not the Google search box), type the setup address from `phone-link.txt`. With the hotspot it's always **`http://192.168.137.1:8765`**.
3. The setup page appears. Tap **Download certificate**. If Android asks for a name, type `Desk Dock`, choose **VPN and apps**, OK. If nothing opens: Settings → search **certificate** → Install certificate / CA certificate → pick `desk-station.crt` from Downloads. Android asks you to set a screen lock (PIN or pattern) first if the phone has none.
4. **Check it's really your laptop's certificate** (once): on the phone, Settings → search **Trusted credentials** → **User** → Desk Dock. Its **SHA-256 fingerprint** must be the same as the one in `phone-link.txt` on the laptop (comparing the first and last few pairs is enough). If they differ, remove that certificate and don't use the station on that network.
5. Go back to Chrome. The page notices the certificate and opens the secure station (`https://192.168.137.1:8766`) by itself. Type your key (dashes optional).
6. Chrome menu (⋮) → **Add to Home screen** (on the secure page).
7. Keep the screen on: Settings → About phone → Version → tap **Build number** 7 times, then Settings → Additional settings → Developer options → **Keep screen on while charging**. On battery, the secure page keeps the screen on by itself while it's open.
8. The Chrome flag `#unsafely-treat-insecure-origin-as-secure` isn't needed any more (the secure page can read the phone's battery and keep the screen on by itself). If you turned it on before, you can set it back to Default.
9. Stop others from leaving the page:
   - Set a phone lock PIN.
   - Switch to on-screen buttons: Settings → Convenience Tools → Navigation → **Virtual buttons**.
   - Turn on Settings → Security → **Screen pinning**.
   - Open the station, tap **≡** (Recents), then the **⋮** on the station's card, then **Pin**.
   - To unpin, hold **◁** and **≡** together, then enter your PIN.

Tap the screen once to go full screen. If Chrome ever leaves full screen, the page asks for one tap to go back.

## 3. Day to day

- **Sign in to the laptop:** the station starts within a few seconds, and the phone connects and unlocks by itself.
- **Lock (Win+L), sleep or shut down the laptop:** the phone shows a dark lock screen with only the clock. Nothing on it can be tapped.
- **Play a song on Spotify or YouTube:** the Music tab appears and the phone switches to it. Other sounds (Coursera, Instagram, any other website or app) don't open it. Want another app too? Add it to `"music_from"` in `config.json`, for example `["spotify", "youtube", "vlc"]`. Pause, and after 2 minutes the Music tab and the music bar disappear and the phone goes back Home. Press play again and they come back.
- **Long YouTube titles** like "KHAAB | AKHIL | PARMISH VERMA | …" are tidied to the song name, with the singer underneath.
- **Tap the progress bar** to jump to that point in the song.
- **Open apps (Dashboard):** tap an app to bring it to the front on the laptop. Tap ✕ once (it turns red and says "Close?"), then again to close it. Apps still ask to save unsaved work.
- **To-dos and exams:** type them on the phone, or open `http://localhost:8765` in the laptop's browser and type your key to use a real keyboard. Give exams a date **and time**, so the countdown is exact (exams added without a time count down to 9:00 AM).

## 4. Live lyrics

Swipe to the 4th music style. Lyrics come from **LRCLIB**, a free, open lyrics library, so the laptop needs internet. The station sends it only the song's title, artist and length.

- **Timed lyrics:** the current line lights up. In Scroll style, tap any line to jump the song to it.
- **Style:** tap the first button at the bottom right (**Scroll → Focus → Karaoke**). The phone remembers your choice.
- **Words a little early or late?** Tap **+0.5s** (show them later) or **−0.5s** (sooner) at the bottom right. The phone remembers this for that song.
- **Untimed lyrics:** the words scroll slowly through the song.
- **Only real matches:** the station only shows lyrics when the library has the same song (same name), by the same singer, and the same length (±3 s; ±6 s for YouTube). Wrong lyrics are worse than none, so a song it can't confirm shows "No lyrics found".
- **Still the wrong words, or a different version?** Tap **Wrong lyrics?** at the bottom right. It shows the next version that matches ("2/3"); after the last one it hides lyrics for that song. Tap again to go back to the first. The phone and laptop remember your choice for that song.
- The bottom right shows which library entry is shown (song - singer), so you can see what it matched.
- **Not found:** some songs (new or less known ones) aren't in the library yet.
- **YouTube:** official music videos often have an intro or are much longer than the song, so they may get no lyrics. Audio, "lyrical" or "- Topic" uploads match better.
- Lyrics are saved in the `lyrics-cache` folder, so a song is only looked up once. To turn lyrics off, set `"lyrics": false` in `config.json`.

## 5. Deck buttons

**Edit the Deck:** tap the **pencil** on the left bar while you're on the Deck. Every button appears with a ✓ (shown) or + (hidden) in its corner. Then:
- **Tap ✓ or +** to show or hide that button.
- **Tap a button** to change it: its name, its website link, **which browser it opens in** (Chrome, Edge, Firefox…), or move it earlier or later with **‹ ›**.
- **Tap "Add website"** (the last tile) to add a bookmark: type the link (like `leetcode.com`), pick a browser, tap **Add**. It gets the website's own icon. Websites you added can be deleted (tap Delete twice).
- Tap ✓ on the left bar when you're done. Everything is saved on the laptop.

**Which browser websites open in:** by default, Windows' default browser. Set `"browser": "chrome"` in `config.json` to always use Chrome, even if Windows' default is Edge. Change it for one button in the editor, or for all of them in `config.json` (`"edge"`, `"firefox"`, `"brave"`, or `""` for the Windows default).

**Green rings:** a ring means the app is open on the laptop. A glowing ring (and green name) means it's the window you're using right now. Tapping an app that is open but not in front brings it to the front instead of opening a second copy. Tap it again to open a new window. For websites, the station looks at each browser window's title, so it only sees the tab you're on in each window.

Extra buttons you can switch on: Notepad, Edge, Word, Excel, PowerPoint, Downloads, Documents, WhatsApp, Gmail, Claude, Switch app, Task view, Copy, Paste, **Sleep**, **Restart** and **Shut down**. The last three need **two taps** (the button says "Tap again"), so you can't trigger them by accident.

**Add your own buttons** in `config.json` (`shortcuts` list), then restart the station:

```json
{ "label": "Classroom", "type": "open", "target": "https://classroom.google.com" }
{ "label": "Projects", "type": "open", "target": "D:\\Projects", "icon_path": "%SystemRoot%\\explorer.exe" }
{ "label": "Notion", "type": "run", "target": "start notion:", "icon_path": "%LOCALAPPDATA%\\Programs\\Notion\\Notion.exe" }
```

| type | target example | what happens |
|---|---|---|
| `run` | `code`, `start chrome`, `start cmd /k jupyter notebook` | runs a command |
| `open` | `https://github.com`, `%USERPROFILE%\\Downloads`, `spotify:`, `ms-settings:` | opens a website, folder, file or app link |
| `keys` | `ctrl+shift+esc`, `win+shift+s`, `alt+tab`, `volume_up` | presses keys on the laptop (add `"repeat": 3` to press several times) |
| `media` | `playpause`, `next`, `prev` | controls the music |
| `lock` | *(empty)* | locks the laptop |

Optional extras for a button:
- `"hidden": true`: starts hidden (show it from edit mode)
- `"browser": "edge"`: for a website button, which browser to use
- `"running": ["Jupyter"]`: words to look for in window titles for the green ring, for apps that run inside another window
- `"confirm": true`: needs two taps
- `"icon_path"`: an `.exe` or a picture to take the icon from (a picture you choose always wins)
- `"icon_url"`: a website to take the icon from
- `"real_icon": false`: use the simple line icon

In JSON, backslashes in paths are doubled: `"D:\\Projects"`.

## 6. Settings (config.json)

Open `config.json` in Notepad or VS Code, save, then restart the station (`stop.bat`, then `start-hidden.bat`, or restart the laptop).

| Setting | What it does |
|---|---|
| `name` | Name shown in the greeting |
| `clock_24h` | `true` for a 24-hour clock |
| `location` | City name plus latitude/longitude for the weather |
| `theme` | `"retro"`, `"ink"` or `"indigo"`: the look a new phone starts with |
| `wallpaper_minutes` | how often the wallpaper changes when you have more than one picture |
| `auto_music_tab` | `false` stops the automatic switch to Music |
| `browser` | which browser website buttons use: `"chrome"`, `"edge"`, `"firefox"`, `"brave"`, or `""` for the Windows default |
| `lyrics` | `false` turns off the lyrics lookup |
| `music_from` | apps and websites that open the Music tab: `["spotify", "youtube"]` |
| `auto_hotspot` | `true` switches on the laptop's Mobile hotspot by itself (see section 7) |
| `port`, `https_port` | network ports: `8765` (setup page, and the laptop's own link) and `8766` (the secure station). If you change them, run `setup.bat` again |
| `secure` | `false` goes back to the old unencrypted station (not recommended) |
| `only_hotspot` | `true`: only the laptop's Mobile hotspot (192.168.137.x) can reach the station, nothing else on the Wi-Fi. Recommended if you always use the hotspot |

## 7. When the phone can't reach the laptop

- **Campus or hostel Wi-Fi** often blocks devices from talking to each other. Use the laptop's hotspot instead (it also uses only one of your college Wi-Fi's device slots): Windows Settings → Network & internet → **Mobile hotspot** → On, and connect the phone to it. The address is then always `https://192.168.137.1:8766`. Set `"auto_hotspot": true` to switch the hotspot on by itself whenever the station starts (the laptop must be online), and `"only_hotspot": true` so nothing else on the Wi-Fi can reach the station.
- **Different address after a while:** your Wi-Fi gave the laptop a new address. `phone-link.txt` always shows the current one, and the certificate updates itself for it. The hotspot address never changes.
- **"Your connection is not private" on the phone:** don't tap Proceed. Either the certificate isn't installed (or was removed), or something else on the network is pretending to be your laptop. Open the setup address (`http://192.168.137.1:8765`), do section 2 again and check the fingerprint. If you deleted the `tls` folder on the laptop, the phone needs the new certificate.
- **Phone can't connect, `phone-link.txt` says "The phone can't connect yet":** the encrypted connection couldn't start, and the station refuses to fall back to plain http. Run `setup.bat` again; `station.log` says what went wrong.
- **Phone can't connect after joining home Wi-Fi:** `"only_hotspot": true` only allows the laptop's hotspot. Use the hotspot, or set it to `false`.
- **"Too many wrong keys":** after 8 different wrong keys, that phone has to wait 5 minutes. The key is in `phone-link.txt`.
- **Firewall:** if you clicked "Cancel" on a Windows network prompt, open "Windows Defender Firewall → Allow an app", find Python, and tick **Private** and **Public**.
- **Icons look like simple line drawings?** Open `station.log`: it says which buttons it couldn't find an icon for. Websites need the laptop to be online the first time. Delete the `icon-cache` folder and restart the station to look all icons up again.
- **No album cover?** Some players send the cover a few seconds late; the station keeps asking. If `station.log` says the player didn't send one, that app doesn't share covers with Windows.
- **Is it running?** Double-click `start.bat`. It either starts the station in a window or tells you it's already running and shows the key and address.
- **Slow to start after sign-in?** Run `autostart-on.bat` once. It sets up the fast start (Task Scheduler) if setup couldn't.

## 8. Wallpaper (your own pictures)

1. Put `.jpg`, `.png` or `.webp` pictures in the **`wallpapers`** folder inside the Desk Dock folder. It's created the first time the station starts.
2. On the phone, tap the radio icon and turn on **Wallpaper**.

## 9. CPU temperature

Windows has no standard way to read the CPU temperature, so the station tries, in order:
1. **LibreHardwareMonitor** (free, from GitHub), if it's running: the most accurate.
2. Windows' own "thermal zone" sensor: works without anything extra, but on some laptops it's only a rough or fixed number.

## 10. Notes

- Music info comes from what Windows shows in its media pop-up, so it works with the Spotify app, YouTube or YouTube Music in Chrome/Edge, and most other players. If it says music info isn't available, run `setup.bat` again.
- The VU meter and the cassette reels are decoration. They move while music plays but don't measure the real sound.
- Fonts are under the SIL Open Font License (licence files in `static/fonts`): DSEG7 by keshikan, plus VT323 and Zen Old Mincho by their project authors.

## Files

| File | What it is |
|---|---|
| `setup.bat` | one-time install (safe to run again) |
| `start.bat` | runs the station in a window (useful for checking problems) |
| `start-hidden.bat` / `stop.bat` | start in the background / stop it |
| `autostart-on.bat` / `autostart-off.bat` | turn starting at sign-in on or off |
| `autostart.ps1`, `admin-setup.ps1` | used by the files above |
| `config.json` | your settings and buttons (made from `config.example.json` on first start; updates never change it) |
| `config.example.json` | the default settings that come with each version |
| `updater.py`, `update.bat` | checks, verifies and installs new versions |
| `update` | the download and a backup of the previous version (safe to delete) |
| `data.json` | your to-dos, exams, Deck changes and added websites (created automatically) |
| `wallpapers` | your own background pictures |
| `icon-cache`, `lyrics-cache` | saved app icons and lyrics (safe to delete) |
| `tls` | the laptop's security certificate. `desk-station-ca.crt` goes on the phone; **`ca.key` must never leave this laptop**. Deleting the folder makes a new certificate (the phone then needs section 2 again) |
| `phone-link.txt`, `station.key`, `station.log` | current address, key and certificate fingerprint / your key (kept across updates) / activity log (never contains your key, safe to share when asking for help) |

Try it without music on any computer: `python server.py --demo`.

## Privacy and security

Everything stays on your laptop and phone. There are no accounts and no analytics. The laptop only contacts
Open-Meteo (weather), LRCLIB (lyrics), Google's favicon service (website icons) and GitHub (update check, once a day).
How the connection, key and updates are protected: [SECURITY.md](SECURITY.md). Found a security problem? Please
report it privately there.

## License

[MIT](LICENSE). Fonts in `static/fonts` come with their own licence files (SIL Open Font License).
