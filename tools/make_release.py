"""Build a signed Desk Dock release (for the author).

  release.bat --init-key     once: makes your private release key (kept outside the project) and
                             puts its public half into updater.py. Commit that change.
  release.bat                every release: builds dist/desk-dock-vX.Y.Z.zip, SHA256SUMS.txt,
                             SHA256SUMS.sig and release-notes.md (from CHANGELOG.md)
  release.bat --publish      same, then creates the GitHub release with the GitHub CLI (gh), if installed

Your private key lives in %USERPROFILE%\\.deskdock\\release-signing.key. Back it up (a USB stick, a password
manager). Never put it in the project or on GitHub. If it's lost, existing installs can't update by
themselves any more (people would download the new version by hand once).
"""
import base64
import hashlib
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEY_FILE = Path.home() / ".deskdock" / "release-signing.key"
DIST = ROOT / "dist"
FILES = ["README.md", "LICENSE", "CHANGELOG.md", "SECURITY.md", "config.example.json", "requirements.txt",
         "server.py", "updater.py", "setup.bat", "start.bat", "start-hidden.bat", "stop.bat", "update.bat",
         "autostart-on.bat", "autostart-off.bat", "autostart.ps1", "admin-setup.ps1"]
FOLDERS = ["static"]
NEVER = {"config.json", "data.json", "station.key", "phone-link.txt", "station.log", "station.pid", "tls",
         "update", "update-status.json", "wallpapers", "icon-cache", "lyrics-cache", ".venv"}


def fail(msg):
    print("\n  !! " + msg + "\n")
    sys.exit(1)


def load_key():
    from cryptography.hazmat.primitives import serialization
    if not KEY_FILE.exists():
        fail("No release key yet. Run: release.bat --init-key")
    return serialization.load_pem_private_key(KEY_FILE.read_bytes(), None)


def public_b64(key):
    from cryptography.hazmat.primitives import serialization
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode()


def init_key():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    if KEY_FILE.exists() and "--force" not in sys.argv:
        key = load_key()
        print(f"  You already have a release key: {KEY_FILE}")
    else:
        key = Ed25519PrivateKey.generate()
        KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
        KEY_FILE.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                               serialization.NoEncryption()))
        print(f"  Made your private release key: {KEY_FILE}")
        print("  BACK IT UP (USB stick or password manager). Never upload it or put it in the project.")
    up = ROOT / "updater.py"
    text = up.read_text(encoding="utf-8")
    text, n = re.subn(r'^RELEASE_PUBLIC_KEY = "[^"]*"', f'RELEASE_PUBLIC_KEY = "{public_b64(key)}"', text, flags=re.M)
    if n != 1:
        fail("Couldn't find RELEASE_PUBLIC_KEY in updater.py")
    up.write_text(text, encoding="utf-8")
    print("  Put the public half into updater.py. Commit and push that change before your first release.\n")


def notes_for(version):
    log = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    m = re.search(rf"^##\s*\[?v?{re.escape(version)}\]?.*?$(.*?)(?=^##\s|\Z)", log, re.M | re.S)
    if not m or not m.group(1).strip():
        fail(f"CHANGELOG.md has no section for {version}. Add '## {version}' with what changed.")
    return m.group(1).strip()


def build(publish=False):
    version = re.search(r'^VERSION\s*=\s*"([^"]+)"', (ROOT / "server.py").read_text(encoding="utf-8"), re.M).group(1)
    key = load_key()
    shipped = re.search(r'^RELEASE_PUBLIC_KEY = "([^"]*)"', (ROOT / "updater.py").read_text(encoding="utf-8"), re.M).group(1)
    if shipped != public_b64(key):
        fail("updater.py doesn't have your release key. Run: release.bat --init-key (then commit).")
    notes = notes_for(version)

    DIST.mkdir(exist_ok=True)
    for old in DIST.iterdir():
        old.unlink() if old.is_file() else shutil.rmtree(old)
    name = f"desk-dock-v{version}.zip"
    zpath = DIST / name
    paths = [ROOT / f for f in FILES]
    for folder in FOLDERS:
        paths += [p for p in sorted((ROOT / folder).rglob("*")) if p.is_file() and "__pycache__" not in p.parts]
    for p in paths:
        if not p.exists():
            fail(f"Missing file: {p.relative_to(ROOT)}")
        if set(p.relative_to(ROOT).parts) & NEVER:
            fail(f"Refusing to ship a private file: {p.relative_to(ROOT)}")
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for p in paths:
            z.write(p, "Desk Dock/" + p.relative_to(ROOT).as_posix())

    digest = hashlib.sha256(zpath.read_bytes()).hexdigest()
    sums = f"{digest}  {name}\n".encode()
    (DIST / "SHA256SUMS.txt").write_bytes(sums)
    (DIST / "SHA256SUMS.sig").write_text(base64.b64encode(key.sign(sums)).decode() + "\n", encoding="ascii")
    (DIST / "release-notes.md").write_text(notes + "\n", encoding="utf-8")

    sys.path.insert(0, str(ROOT))          # check it the same way installs will
    import updater
    updater.verify_signature(sums, (DIST / "SHA256SUMS.sig").read_text(), public_b64(key))
    with zipfile.ZipFile(zpath) as z:
        updater.safe_members(z)

    print(f"\n  Built Desk Dock {version} in the dist folder:")
    for f in (name, "SHA256SUMS.txt", "SHA256SUMS.sig"):
        print(f"     {f}")
    print("  Release notes (from CHANGELOG.md): dist/release-notes.md")
    if publish:
        if not shutil.which("gh"):
            fail("The GitHub CLI (gh) isn't installed. Upload the three files on github.com instead (see RELEASING.md).")
        subprocess.run(["gh", "release", "create", f"v{version}", str(zpath), str(DIST / "SHA256SUMS.txt"),
                        str(DIST / "SHA256SUMS.sig"), "--title", f"Desk Dock {version}",
                        "--notes-file", str(DIST / "release-notes.md")], check=True, cwd=str(ROOT))
        print(f"  Published v{version} on GitHub. Installs will offer it within a day.\n")
    else:
        print(f"\n  Next: on GitHub, Releases > Draft a new release > tag v{version},")
        print(f"  title 'Desk Dock {version}', paste release-notes.md, attach the three files, Publish.\n")


if __name__ == "__main__":
    if "--init-key" in sys.argv:
        init_key()
    else:
        build(publish="--publish" in sys.argv)
