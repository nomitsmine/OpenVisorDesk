"""Builds the app folder, its zip and a single .exe in dist/:  python build.py

Needs only Python 3.10+ with tkinter, and the C# compiler that is part of Windows.
Nothing is downloaded. The Python running this script is what gets bundled.
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

import appinfo

HERE = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(HERE, "dist")
OUT = os.path.join(DIST, appinfo.NAME)
APP_FILES = ["appinfo.py", "ui.py", "main.py", "displays.py", "render.py", "tracking.py",
             "shortcuts.py", "tray.py", "icon.png", "icon.ico"]
OWN_FILES = ["config.json", "setups.json"]       # yours: kept in the folder, never zipped
TOP_FILES = ["LICENSE", "THIRD-PARTY-NOTICES.md"]
SKIP_LIB = {"test", "tests", "idlelib", "ensurepip", "site-packages", "lib2to3", "turtledemo", "pydoc_data",
            "distutils", "msilib", "venv", "sqlite3", "unittest", "__pycache__", "__phello__"}
SKIP_DLLS = ("_test", "_ctypes_test", "_ssl", "_hashlib", "_sqlite3", "_msi", "libcrypto", "libssl", "sqlite3")
SKIP_TCL = {"demos", "tzdata", "nmake", "tix8.4.3", "dde1.4", "reg1.3", "msgs"}


def copy_runtime(target):
    base = sys.base_prefix
    os.makedirs(target)
    for name in os.listdir(base):
        low = name.lower()
        if low in ("python.exe", "pythonw.exe", "license.txt") or \
                (low.endswith(".dll") and low.startswith(("python3", "vcruntime"))):
            shutil.copy2(os.path.join(base, name), target)
    shutil.copytree(os.path.join(base, "Lib"), os.path.join(target, "Lib"),
                    ignore=lambda folder, names: [n for n in names if n in SKIP_LIB or n.endswith(".pyc")])
    shutil.copytree(os.path.join(base, "DLLs"), os.path.join(target, "DLLs"),
                    ignore=lambda folder, names: [n for n in names if n.lower().startswith(SKIP_DLLS)
                                                  or not n.lower().endswith((".pyd", ".dll"))])
    shutil.copytree(os.path.join(base, "tcl"), os.path.join(target, "tcl"),
                    ignore=lambda folder, names: [n for n in names if n in SKIP_TCL or n.endswith((".lib", ".sh"))])


def build_launcher(target, archive=None):
    """The small .exe. With an archive inside, it unpacks that first and needs no other files."""
    compiler = os.path.join(os.environ["SystemRoot"], "Microsoft.NET", "Framework64", "v4.0.30319", "csc.exe")
    with open(os.path.join(HERE, "launcher.cs"), encoding="utf-8") as f:
        code = f.read().replace("APP_NAME", appinfo.NAME)
    extra = []
    if archive:
        with open(archive, "rb") as f:
            code = code.replace("BUILD_ID", f"{appinfo.VERSION} {hashlib.sha256(f.read()).hexdigest()}")
        extra = [f"/resource:{archive},app.zip"]
    about = (f'using System.Reflection;\n[assembly: AssemblyTitle("{appinfo.NAME}")]\n'
             f'[assembly: AssemblyProduct("{appinfo.NAME}")]\n[assembly: AssemblyVersion("{appinfo.VERSION}.0")]\n')
    with tempfile.TemporaryDirectory() as temp:
        files = []
        for name, text in (("launcher.cs", code), ("about.cs", about)):
            files.append(os.path.join(temp, name))
            with open(files[-1], "w", encoding="utf-8-sig") as f:
                f.write(text)
        subprocess.run([compiler, "/nologo", "/target:winexe", "/platform:x64", "/optimize+",
                        "/reference:System.Windows.Forms.dll", "/reference:System.Drawing.dll",
                        "/reference:System.IO.Compression.dll", *extra, f"/win32icon:{os.path.join(HERE, 'icon.ico')}",
                        f"/out:{target}", *files], check=True)


def main():
    saved = {}
    if os.path.exists(OUT):
        # Only ever clear a folder that this script made.
        if not os.path.exists(os.path.join(OUT, "runtime", "pythonw.exe")):
            raise SystemExit(f"{OUT} exists but does not look like an earlier build. Move it and try again.")
        for name in OWN_FILES:
            if os.path.exists(os.path.join(OUT, "app", name)):
                with open(os.path.join(OUT, "app", name), "rb") as f:
                    saved[name] = f.read()
        shutil.rmtree(OUT)
    os.makedirs(os.path.join(OUT, "app"))
    copy_runtime(os.path.join(OUT, "runtime"))
    for name in APP_FILES:
        shutil.copy2(os.path.join(HERE, name), os.path.join(OUT, "app"))
    for name in TOP_FILES:
        shutil.copy2(os.path.join(HERE, name), OUT)
    shutil.copy2(os.path.join(HERE, "docs", "GUIDE.md"), os.path.join(OUT, "GUIDE.md"))
    build_launcher(os.path.join(OUT, appinfo.NAME + ".exe"))
    # Ready-made bytecode, because the app itself never writes any.
    subprocess.run([sys.executable, "-m", "compileall", "-q", "-j", "0", "--invalidation-mode", "unchecked-hash",
                    os.path.join(OUT, "runtime", "Lib")], check=True)

    archive = os.path.join(DIST, f"{appinfo.NAME.replace(' ', '-')}-{appinfo.VERSION}-windows-x64.zip")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for folder, _, names in os.walk(OUT):
            for name in names:
                path = os.path.join(folder, name)
                z.write(path, os.path.relpath(path, DIST))
    for name, data in saved.items():
        with open(os.path.join(OUT, "app", name), "wb") as f:
            f.write(data)
    single = os.path.join(DIST, f"{appinfo.NAME.replace(' ', '-')}-{appinfo.VERSION}.exe")
    build_launcher(single, archive)
    print(f"Folder: {OUT}")
    for path in (archive, single):
        with open(path, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        with open(path + ".sha256", "w", encoding="ascii", newline="\n") as f:
            f.write(f"{digest}  {os.path.basename(path)}\n")
        print(f"{path} ({os.path.getsize(path) / 1e6:.1f} MB)\n  SHA256 {digest}")


if __name__ == "__main__":
    main()
