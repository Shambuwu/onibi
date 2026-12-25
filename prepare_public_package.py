"""Prepare the tested portable folder for public redistribution.

Do not collect Microsoft system/runtime DLLs. Preserve exact upstream notices.
This runs on the controlled Windows CI runner before the packaged tests.
"""
from pathlib import Path
import shutil
import sys
import urllib.request
import urllib.error
import time
import re
import hashlib

ALLOWED_BINARIES = {
    "onibi.exe", "python312.dll", "libcrypto-3.dll", "libffi-8.dll",
    "tcl86t.dll", "tk86t.dll", "zlib1.dll", "select.pyd", "unicodedata.pyd",
    "_bz2.pyd", "_ctypes.pyd", "_decimal.pyd", "_hashlib.pyd", "_lzma.pyd",
    "_socket.pyd", "_tkinter.pyd",
}

def system_runtime(name):
    name=name.casefold()
    return name.endswith(".dll") and (name.startswith(("api-ms-win-", "ext-ms-win-", "vcruntime", "msvcp", "concrt")) or name=="ucrtbase.dll")

def prune_and_check(root):
    root=Path(root)
    if not (root/"Onibi.exe").is_file():
        raise ValueError("Missing Onibi.exe")
    for p in root.rglob("*"):
        if p.is_symlink():
            raise ValueError("Unexpected symbolic link")
        if not p.is_file(): continue
        if system_runtime(p.name):
            p.unlink()
        elif p.suffix.casefold() in (".dll",".pyd",".exe") and p.name.casefold() not in ALLOWED_BINARIES:
            raise ValueError(f"Unreviewed bundled binary: {p.name}")

def fetch_notice(url,path,*,open_url=urllib.request.urlopen,sleep=time.sleep):
    # Raw GitHub may briefly return 429/503. Keep the exact pinned source;
    # bounded retry for transient failures only, never use a weaker fallback.
    for i in range(3):
        try:
            with open_url(url,timeout=25) as response:
                if not response.url.startswith("https://raw.githubusercontent.com/"):
                    raise ValueError("Unexpected notice source")
                data=response.read(512*1024+1)
            break
        except urllib.error.HTTPError as exc:
            if i==2 or exc.code not in (429,500,502,503,504):raise
        except (urllib.error.URLError,TimeoutError):
            if i==2:raise
        sleep(2*(i+1))
    if not 100<=len(data)<=512*1024:
        raise ValueError("Invalid license notice length")
    Path(path).write_bytes(data)

def verified_notice(src,dst,digest):
    data=Path(src).read_bytes()
    if hashlib.sha256(data).hexdigest()!=digest:
        raise ValueError("Pinned notice digest mismatch")
    Path(dst).write_bytes(data)

NOTICE_DIR=Path(__file__).resolve().parent/"third_party_notices"

def prepare(root):
    root=Path(root)
    prune_and_check(root)
    notices=root/"licenses"
    notices.mkdir(exist_ok=False)
    base=Path(sys.base_prefix)
    install_license=base/"LICENSE.txt"
    if not install_license.is_file():
        raise ValueError("Installed CPython license missing")
    shutil.copyfile(install_license,notices/"CPython-Windows-LICENSE.txt")
    version=".".join(map(str,sys.version_info[:3]))
    if version=="3.12.10":
        verified_notice(NOTICE_DIR/"CPython-3.12.10.rst",notices/"CPython-incorporated-licenses.rst",
                        "341832873fd316a37927e79385093fbbfd40a467428480835fe435a80cadf4e5")
    else:
        fetch_notice(f"https://raw.githubusercontent.com/python/cpython/v{version}/Doc/license.rst",
                     notices/"CPython-incorporated-licenses.rst")
    # Keep the distribution-specific Tcl/Tk notices if installed. If Tcl's
    # license was omitted by the binary distribution, use the exact upstream
    # Tcl release's license text, not an assumed copy of the Tk license.
    tk_notice=root/"_internal"/"_tk_data"/"license.terms"
    if not tk_notice.is_file():
        raise ValueError("Bundled Tk license missing")
    shutil.copyfile(tk_notice,notices/"Tk-license.terms")
    import tkinter
    tcl=tkinter.Tcl()
    tcl_version=tcl.eval("info patchlevel")
    if not re.fullmatch(r"8\.6\.\d+",tcl_version):
        raise ValueError("Unexpected Tcl version; review release notices")
    tcl_notice=Path(tcl.eval("info library"))/"license.terms"
    if tcl_notice.is_file():
        shutil.copyfile(tcl_notice,notices/"Tcl-license.terms")
    elif hashlib.sha256((root/"_internal"/"tcl86t.dll").read_bytes()).hexdigest()=="b894e0c9a7d2b56f9f202de5044221cfc0938cbd9ffaca6b6793bba486e28081":
        verified_notice(NOTICE_DIR/"Tcl-license.terms",notices/"Tcl-license.terms",
                        "c0a69a2bfd757361ec7e6143973b103c90409316b49e9c88db26ad6388e79f16")
    else:
        tag="core-"+tcl_version.replace(".","-")
        fetch_notice(f"https://raw.githubusercontent.com/tcltk/tcl/{tag}/license.terms",
                     notices/"Tcl-license.terms")
    (notices/"README.txt").write_text(
        "Onibi portable preview. Runtime notices preserved from the installed CPython distribution, "
        "exact CPython release documentation and Tcl/Tk distribution/source. "
        "CPython bundles permissively licensed libraries including OpenSSL, libffi and zlib. "
        "PyInstaller's bootloader exception permits distribution of the packaged application: "
        "https://pyinstaller.org/en/stable/license.html\n"
        "Microsoft runtime/system DLLs are excluded. Use a compatible Microsoft x64 runtime separately: "
        "https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist\n",
        encoding="utf-8")
    print("Portable package binary allowlist and notices prepared.")

if __name__=="__main__":
    prepare(Path(sys.argv[1]))
