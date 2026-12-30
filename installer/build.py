"""Puts together the folder that the installer packs: Python itself, two libraries and this program. Windows only.

  python installer/build.py            makes build/app, then the setup file with Inno Setup
  python installer/build.py --version  prints the version after checking that the changelog has it
  python installer/build.py --notes F  writes the changelog part of this version to F

Nothing is compiled or packed into one file, so everybody can read what runs. Python comes from python.org and must
carry the signature of the Python Software Foundation. The libraries come from PyPI and must match requirements.txt.
"""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "keyboard_lights"))
from version import VERSION  # noqa: E402

PYTHON = "3.13.17"
PYTHON_SHA256 = "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38"  # of the file whose signature was checked
OUT = ROOT / "build"
APP = OUT / "app"


def notes():
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    part = re.search(rf"^## {re.escape(VERSION)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not part or not part[1].strip():
        raise SystemExit(f"CHANGELOG.md has no part for {VERSION}")
    return part[1].strip() + "\n"


def python():
    file = OUT / f"python-{PYTHON}-embed-amd64.zip"
    if not file.exists():
        urllib.request.urlretrieve(f"https://www.python.org/ftp/python/{PYTHON}/{file.name}", file)
    found = hashlib.sha256(file.read_bytes()).hexdigest()
    print(f"{file.name} sha256 {found}")
    if found != PYTHON_SHA256:
        raise SystemExit("This is not the Python that was checked.")
    zipfile.ZipFile(file).extractall(APP / "python")
    for name in ("python.exe", "pythonw.exe", "python313.dll"):
        ask = f"$s = Get-AuthenticodeSignature -LiteralPath '{APP / 'python' / name}'; \"$($s.Status)|$($s.SignerCertificate.Subject)\""
        # Without PSModulePath: the one of PowerShell 7 keeps Windows PowerShell from loading its signature check.
        clean = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
        done = subprocess.run(["powershell", "-NoProfile", "-Command", ask], capture_output=True, text=True, env=clean)
        said = done.stdout.strip()
        print(name, said, done.stderr.strip()[:300])
        if not said.startswith("Valid|") or "O=Python Software Foundation" not in said:
            raise SystemExit(f"{name} is not signed by the Python Software Foundation")
    (APP / "python" / "python313._pth").write_text("python313.zip\n.\n..\\libraries\n..\\program\n", encoding="utf-8")


def main():
    text = notes()
    if sys.argv[1:] == ["--version"]:
        return print(VERSION)
    if sys.argv[1:2] == ["--notes"]:
        return Path(sys.argv[2]).write_text(text, encoding="utf-8", newline="\n")
    shutil.rmtree(APP, ignore_errors=True)
    APP.mkdir(parents=True)
    python()
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--require-hashes", "--only-binary=:all:", "--no-deps", "--no-compile",
                    "--python-version", "3.13", "--platform", "win_amd64", "--target", str(APP / "libraries"), "-r", str(ROOT / "requirements.txt")], check=True)
    for folder in [f for f in (APP / "libraries" / "numpy").rglob("tests") if f.is_dir()]:  # large, and not used
        shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(ROOT / "keyboard_lights", APP / "program", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(ROOT / "LICENSE", APP / "LICENSE.txt")
    shutil.copy(ROOT / "THIRD-PARTY-NOTICES.md", APP / "THIRD-PARTY-NOTICES.md")
    shutil.copy(ROOT / "installer" / "keyboard-lights.ico", APP / "keyboard-lights.ico")
    inno = shutil.which("iscc") or r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
    subprocess.run([inno, "/Q", f"/DVersion={VERSION}", str(ROOT / "installer" / "setup.iss")], check=True)
    for file in OUT.glob("*-setup.exe"):
        print(file.name, f"{file.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
