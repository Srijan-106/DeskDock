"""Desk Dock updater: finds, checks and installs a new version from the project's GitHub Releases.

Used by the station (the phone's "Update now" button) and by update.bat.

Safety:
  * only releases of REPO, fetched over https from GitHub
  * SHA256SUMS.txt must be signed with the author's release key (RELEASE_PUBLIC_KEY below);
    the zip must match its checksum (and GitHub's own digest, when GitHub gives one)
  * the zip may only contain files inside one "Desk Dock/" folder (no ../ tricks)
  * your settings, data, key, certificate, wallpapers and Python environment are never touched
  * the old version is backed up first and put back if the new one doesn't start
"""
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

REPO = "Srijan-106/DeskDock"
# The author's release key (public half). Set by `tools/make_release.py --init-key`; updates are refused while empty.
RELEASE_PUBLIC_KEY = "tuXcEl0LR/a3GbO5Xp+3UrqSNMBj7xlEPm7RamxcVbQ="

BASE = Path(__file__).resolve().parent
if BASE.name == "update":               # running as the copy in update/ (see start_install)
    BASE = BASE.parent
UPD = BASE / "update"
STATUS = BASE / "update-status.json"
TOP = "Desk Dock"
KEEP = {"config.json", "data.json", "station.key", "phone-link.txt", "station.log", "station.pid",
        "update-status.json", "tls", "wallpapers", "icon-cache", "lyrics-cache", ".venv", "update", ".git",
        "__pycache__"}
MUST_HAVE = ("server.py", "updater.py", "requirements.txt", "static/index.html")
MAX_ZIP = 80 * 1024 * 1024
MAX_UNZIPPED = 250 * 1024 * 1024
TEST_API = os.environ.get("DESKDOCK_UPDATE_API", "")      # used by the project's own tests only
API = TEST_API or "https://api.github.com"
IS_WIN = sys.platform == "win32"


class UpdateError(Exception):
    pass


# --------------------------------------------------------------------------- versions

def parse_version(v):
    nums = re.findall(r"\d+", str(v or ""))[:3]
    return tuple(int(x) for x in nums + ["0"] * (3 - len(nums)))


def is_newer(candidate, current):
    return parse_version(candidate) > parse_version(current)


def version_of(server_py):
    m = re.search(r'^VERSION\s*=\s*"([^"]+)"', Path(server_py).read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else ""


# --------------------------------------------------------------------------- GitHub

def _allowed_url(url):
    if TEST_API:
        return url.startswith(TEST_API)
    return bool(re.match(r"^https://(github\.com|api\.github\.com|objects\.githubusercontent\.com|"
                         r"release-assets\.githubusercontent\.com|[a-z0-9.-]+\.githubusercontent\.com)/", url))


def _open(url, accept):
    if not _allowed_url(url):
        raise UpdateError("refusing to download from " + url.split("/")[2] if "//" in url else url)
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "DeskDock-updater",
                                               "X-GitHub-Api-Version": "2022-11-28"})
    return urllib.request.urlopen(req, timeout=30)


def _get(url, accept="application/octet-stream", limit=1_000_000):
    with _open(url, accept) as r:
        if not _allowed_url(r.geturl()):
            raise UpdateError("the download was redirected somewhere unexpected")
        data = r.read(limit + 1)
    if len(data) > limit:
        raise UpdateError("file is bigger than expected")
    return data


def latest(repo=REPO):
    """The newest published release, or None if it has no Desk Dock zip + signed checksums."""
    j = json.loads(_get(f"{API}/repos/{repo}/releases/latest", "application/vnd.github+json"))
    assets = j.get("assets") or []
    find = lambda pred: next((a for a in assets if pred(str(a.get("name", "")))), None)
    z = find(lambda n: n.lower().endswith(".zip"))
    sums = find(lambda n: n.upper() in ("SHA256SUMS", "SHA256SUMS.TXT"))
    sig = find(lambda n: n.upper() in ("SHA256SUMS.SIG", "SHA256SUMS.TXT.SIG"))
    if not (z and sums and sig) or j.get("draft") or j.get("prerelease"):
        return None
    tag = str(j.get("tag_name") or "")
    return {"version": tag.lstrip("vV"), "tag": tag, "name": str(j.get("name") or tag)[:120],
            "notes": str(j.get("body") or "")[:6000], "date": j.get("published_at"), "page": j.get("html_url"),
            "zip_url": z["browser_download_url"], "zip_name": z["name"], "size": int(z.get("size") or 0),
            "digest": str(z.get("digest") or ""), "sums_url": sums["browser_download_url"],
            "sig_url": sig["browser_download_url"]}


# --------------------------------------------------------------------------- download + checks

def verify_signature(data, sig_b64, public_key_b64=None):
    key_b64 = public_key_b64 if public_key_b64 is not None else RELEASE_PUBLIC_KEY
    if not key_b64:
        raise UpdateError("this copy has no release key, so it can't check updates (download it from GitHub instead)")
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(key_b64)).verify(base64.b64decode(sig_b64.strip()), data)
    except (InvalidSignature, ValueError):
        raise UpdateError("the release isn't signed by the Desk Dock author - not installing it")


def safe_members(zf):
    """Every file must sit inside 'Desk Dock/' with no absolute paths or '..'."""
    total, names = 0, []
    for info in zf.infolist():
        n = info.filename.replace("\\", "/")
        parts = n.split("/")
        if n.startswith("/") or re.match(r"^[A-Za-z]:", n) or ".." in parts or parts[0] != TOP:
            raise UpdateError("the zip has a file in an unexpected place: " + n[:80])
        if info.external_attr >> 16 & 0o170000 == 0o120000:
            raise UpdateError("the zip contains a link, which isn't allowed")
        total += info.file_size
        names.append(n)
    if total > MAX_UNZIPPED:
        raise UpdateError("the zip is unexpectedly large")
    for need in MUST_HAVE:
        if f"{TOP}/{need}" not in names:
            raise UpdateError(f"the zip is missing {need}")
    return names


def download(info, progress=None):
    """Download + verify + unpack into update/new. Returns the unpacked 'Desk Dock' folder."""
    if UPD.exists():
        for name in ("new", "download.zip"):
            p = UPD / name
            shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
    UPD.mkdir(exist_ok=True)
    sums = _get(info["sums_url"], limit=200_000)
    sig = _get(info["sig_url"], limit=10_000).decode("ascii", "replace")
    verify_signature(sums, sig)
    want = None
    for line in sums.decode("utf-8", "replace").splitlines():
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line)
        if m and m.group(2) == info["zip_name"]:
            want = m.group(1).lower()
    if not want:
        raise UpdateError("the signed checksum list doesn't mention " + info["zip_name"])

    zpath = UPD / "download.zip"
    h, got = hashlib.sha256(), 0
    with _open(info["zip_url"], "application/octet-stream") as r, open(zpath, "wb") as f:
        if not _allowed_url(r.geturl()):
            raise UpdateError("the download was redirected somewhere unexpected")
        total = int(r.headers.get("Content-Length") or info.get("size") or 0)
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            got += len(chunk)
            if got > MAX_ZIP:
                raise UpdateError("download is bigger than expected")
            h.update(chunk)
            f.write(chunk)
            if progress and total:
                progress(min(99, got * 100 // total))
    digest = h.hexdigest()
    if digest != want:
        raise UpdateError("the download is damaged or was changed (checksum doesn't match)")
    if info.get("digest", "").startswith("sha256:") and info["digest"][7:].lower() != digest:
        raise UpdateError("the download doesn't match GitHub's checksum")

    new = UPD / "new"
    with zipfile.ZipFile(zpath) as zf:
        safe_members(zf)
        for m in zf.infolist():
            target = new / m.filename.replace("\\", "/")
            if not str(target.resolve()).startswith(str(new.resolve())):
                raise UpdateError("unsafe path in the zip")
            if m.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(m) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
    zpath.unlink(missing_ok=True)
    folder = new / TOP
    got_v = version_of(folder / "server.py")
    if got_v != info["version"]:
        raise UpdateError(f"the zip says version {got_v or '?'} but the release is {info['version']}")
    return folder


# --------------------------------------------------------------------------- install (runs as its own process)

def _status(**kw):
    kw["at"] = time.time()
    STATUS.write_text(json.dumps(kw), encoding="utf-8")


def _wait_gone(pid, timeout=40):
    """Wait for the old station to stop (kill it if it hangs)."""
    if not pid:
        return
    try:
        import psutil
    except ImportError:
        time.sleep(5)
        return

    def gone():
        try:
            return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            return True

    end = time.time() + timeout
    while time.time() < end:
        if gone():
            return
        time.sleep(0.3)
    try:
        psutil.Process(pid).kill()
    except Exception:
        pass
    time.sleep(2)


def _python_console():
    """python.exe next to pythonw.exe (pip needs a console python)."""
    exe = Path(sys.executable)
    venv = BASE / ".venv" / ("Scripts" if IS_WIN else "bin") / ("python.exe" if IS_WIN else "python")
    if venv.exists():
        return str(venv)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").exists():
        return str(exe.parent / "python.exe")
    return str(exe)


def _start_station(cmd):
    """Start the station again, detached from this updater."""
    if IS_WIN:
        r = subprocess.run(["schtasks", "/query", "/tn", "DeskStation"], capture_output=True)
        if r.returncode == 0 and subprocess.run(["schtasks", "/run", "/tn", "DeskStation"],
                                                capture_output=True).returncode == 0:
            return
        flags = 0x00000008 | 0x00000200          # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        try:
            subprocess.Popen(cmd, cwd=str(BASE), creationflags=flags | 0x01000000,   # + BREAKAWAY_FROM_JOB
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            subprocess.Popen(cmd, cwd=str(BASE), creationflags=flags,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        subprocess.Popen(cmd, cwd=str(BASE), start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _healthy(port, version, timeout=90):
    end = time.time() + timeout
    url = f"http://127.0.0.1:{port}/api/hello"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    while time.time() < end:
        try:
            with opener.open(url, timeout=3) as r:
                if json.loads(r.read()).get("version") == version:
                    return True
        except Exception:
            pass
        time.sleep(1.5)
    return False


def _stop_pidfile():
    try:
        pid = int((BASE / "station.pid").read_text().strip())
        _wait_gone(pid, timeout=1)
    except Exception:
        pass


def install(folder, old_pid, restart_cmd, port, old_version):
    folder = Path(folder)
    new_version = version_of(folder / "server.py")
    _status(state="installing", to=new_version, **{"from": old_version})
    _wait_gone(old_pid)
    backup = UPD / "backup"
    shutil.rmtree(backup, ignore_errors=True)
    backup.mkdir(parents=True)
    added = []
    old_req = (BASE / "requirements.txt").read_bytes() if (BASE / "requirements.txt").exists() else b""
    try:
        for item in folder.iterdir():                                 # 1. back up what will be replaced
            if item.name in KEEP:
                continue
            dst = BASE / item.name
            if dst.exists():
                shutil.move(str(dst), str(backup / item.name))
            else:
                added.append(item.name)
        for item in folder.iterdir():                                 # 2. put the new version in place
            if item.name in KEEP:
                continue
            if item.is_dir():
                shutil.copytree(item, BASE / item.name)
            else:
                shutil.copy2(item, BASE / item.name)
        if (BASE / "requirements.txt").read_bytes() != old_req:                                        # 3. new packages, if any
            r = subprocess.run([_python_console(), "-m", "pip", "install", "-r", "requirements.txt"],
                               cwd=str(BASE), capture_output=True, text=True, timeout=900)
            if r.returncode != 0:
                raise UpdateError("installing the new packages failed: " + (r.stderr or r.stdout)[-300:])
        _start_station(restart_cmd)                                   # 4. start it and check it answers
        if not _healthy(port, new_version):
            _stop_pidfile()
            raise UpdateError("the new version didn't start")
        _status(state="done", result="ok", to=new_version, **{"from": old_version})
        shutil.rmtree(UPD / "new", ignore_errors=True)
    except Exception as e:                                            # put the old version back
        for name in added:
            p = BASE / name
            shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
        for item in backup.iterdir():
            dst = BASE / item.name
            shutil.rmtree(dst, ignore_errors=True) if dst.is_dir() else dst.unlink(missing_ok=True)
            shutil.move(str(item), str(dst))
        _status(state="done", result="failed", error=str(e)[:400], to=new_version, **{"from": old_version})
        _start_station(restart_cmd)


def start_install(folder, restart_cmd, port, old_version):
    """Called by the station: run the installer as a separate process (from a copy, so it can replace
    updater.py itself), then the station shuts down."""
    UPD.mkdir(exist_ok=True)
    runner = UPD / "updater_run.py"
    shutil.copy2(Path(__file__), runner)
    args = [_python_console(), str(runner), "--install", str(folder), "--pid", str(os.getpid()),
            "--port", str(port), "--from", old_version, "--restart", json.dumps(restart_cmd)]
    if IS_WIN:
        flags = 0x00000008 | 0x00000200 | 0x08000000                   # detached, own group, no window
        try:
            subprocess.Popen(args, cwd=str(BASE), creationflags=flags | 0x01000000,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            subprocess.Popen(args, cwd=str(BASE), creationflags=flags,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        subprocess.Popen(args, cwd=str(BASE), start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# --------------------------------------------------------------------------- update.bat

def manual():
    cur = version_of(BASE / "server.py")
    print(f"\n  Desk Dock {cur} - checking for updates...")
    try:
        info = latest()
    except Exception as e:
        print(f"  Couldn't reach GitHub ({e}).")
        return 1
    if not info or not is_newer(info["version"], cur):
        print("  You already have the newest version.")
        return 0
    print(f"\n  New version: {info['version']}  ({info['name']})\n")
    for line in info["notes"].splitlines()[:25]:
        print("    " + line)
    if input("\n  Install it now? The station restarts by itself. [y/N] ").strip().lower() not in ("y", "yes"):
        return 0
    try:
        folder = download(info, lambda p: print(f"\r  Downloading... {p}%", end="", flush=True))
    except Exception as e:
        print(f"\n  Not installed: {e}")
        return 1
    print("\n  Checked: signed by the author, checksum matches. Installing...")
    pid = 0
    try:
        pid = int((BASE / "station.pid").read_text().strip())
    except Exception:
        pass
    cfg_port = 8765
    try:
        cfg_port = int(json.loads((BASE / "config.json").read_text(encoding="utf-8")).get("port") or 8765)
    except Exception:
        pass
    pyw = BASE / ".venv" / "Scripts" / "pythonw.exe"
    cmd = [str(pyw) if pyw.exists() else sys.executable, str(BASE / "server.py")]
    if pid:
        try:
            import psutil
            psutil.Process(pid).terminate()
        except Exception:
            pass
    install(folder, pid, cmd, cfg_port, cur)
    st = json.loads(STATUS.read_text(encoding="utf-8"))
    print("  Done: now on version " + st["to"] if st.get("result") == "ok" else "  Update failed, old version restored: " + st.get("error", ""))
    return 0


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["--install"]:
        opts = dict(zip(a[2::2], a[3::2]))
        install(a[1], int(opts.get("--pid", 0)), json.loads(opts["--restart"]), int(opts.get("--port", 8765)),
                opts.get("--from", ""))
    else:
        sys.exit(manual())
