"""Build an isolated Windows distribution, excluding local recordings and tools."""
from hashlib import sha256
from importlib.metadata import distribution
from pathlib import Path
from shutil import copy2, make_archive
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent
NAME = "Roxio-Live-0.1.0-win-x64"


def freeze(work, output, name, entry, *options):
    subprocess.run([sys.executable, "-m", "PyInstaller", "--onedir", "--noupx",
                    "--log-level", "WARN", "--name", name, "--distpath", output,
                    "--specpath", work, "--workpath", work / "build",
                    *options, ROOT / entry], cwd=work, check=True)


def build():
    if sys.platform != "win32" or sys.maxsize < 2**32:
        raise SystemExit("Use 64-bit Python on Windows")
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=dist) as tmp:
        work = Path(tmp)
        out = work / "out"
        app = out / "Roxio Live"
        freeze(work, out, app.name, "roxio_live.py", "--windowed",
               "--add-data", str(ROOT / "cga_scenes.npz") + ";.")
        freeze(work, app, "RoxioSetup", "bind_video.py", "--console")
        (app / "docs").mkdir()
        for f in ("README.md", "docs/DIRECT_CAPTURE.md", "docs/CGA_DIAGNOSTICS.md"):
            copy2(ROOT / f, app / f)
        notices = app / "licenses"
        notices.mkdir()
        copy2(Path(sys.base_prefix) / "LICENSE.txt", notices / "Python.txt")
        terms = next((Path(sys.base_prefix) / "tcl").glob("tk*/demos/license.terms"))
        copy2(terms, notices / "Tcl-Tk.txt")
        for name in ("numpy", "pillow", "pyinstaller"):
            package = distribution(name)
            for f in package.files:
                if ".dist-info/licenses/" in f.as_posix():
                    target = notices / name / Path(*f.parts[2:])
                    target.parent.mkdir(parents=True, exist_ok=True)
                    copy2(f.locate(), target)
        archive = Path(make_archive(str(dist / NAME), "zip", out, app.name))
    checksum = sha256(archive.read_bytes()).hexdigest()
    archive.with_suffix(".zip.sha256").write_bytes(f"{checksum}  {archive.name}\n".encode())
    print(archive, checksum)


if __name__ == "__main__":
    build()
