#!/usr/bin/env python3
"""Sets up, builds and runs the Shado engine. Works on Windows, macOS and Linux.

    python3 scripts/setup.py                  check dependencies, generate project files
    python3 scripts/setup.py --build          ... then build the engine and the editor   (macOS/Linux)
    python3 scripts/setup.py --run            ... then build and start the editor        (macOS/Linux)
    python3 scripts/setup.py --project DIR    set up the C# project of a game in DIR

"Check dependencies" means the script gets what is missing, so nothing has to
be installed by hand with Homebrew, apt and the like:

  git submodules   fetched if a clone was made without --recursive
  premake          the latest official release is downloaded into premake/bin/,
                   and replaced when a newer one comes out
  .NET 9 SDK       an installed one is used; otherwise (macOS/Linux) a private
                   copy is downloaded into .dotnet/. That also happens when no SDK
                   on the machine is recent enough to open a .slnx solution
  C++ compiler     checked only: it comes with the OS (Xcode command line tools,
                   gcc, Visual Studio)
  SHADO_DIR        environment variable holding the engine folder, saved for new
                   terminals so game projects anywhere on disk can find the engine.
                   On macOS/Linux the terminal the script was typed into then gets
                   a new shell, one that has it

On macOS/Linux the script also tells JetBrains Rider which MSBuild to build the
generated solution with. Left to choose, Rider picks one that cannot.

Only the Python standard library is used (Python 3.8 or newer).
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent.parent
SYSTEM = platform.system()  # "Windows", "Darwin" or "Linux"
MACHINE = {"amd64": "x86_64", "x64": "x86_64", "aarch64": "arm64"}.get(
    platform.machine().lower(), platform.machine().lower())
IS_WINDOWS = SYSTEM == "Windows"

ENGINE_DIR_VAR = "SHADO_DIR"

# Visual Studio 2026 solution (.slnx). JetBrains Rider opens it on macOS/Linux, where its C++
# projects are only there to be looked at (see premake5.lua): make builds the native code.
VS_ACTION = "vs2026"
MAKE_ACTION = "gmake"

# premake is not kept in git. Its latest official release is downloaded into premake/bin/ and
# replaced when a newer one comes out. GitHub is asked for the latest release once a day at most.
PREMAKE_LATEST_RELEASE = "https://api.github.com/repos/premake/premake-core/releases/latest"
PREMAKE_CHECK_INTERVAL = 24 * 60 * 60  # seconds
# (system, machine): how the name of the release file for that machine ends
PREMAKE_ASSETS = {
    ("Windows", "x86_64"): "-windows.zip",
    ("Darwin", "arm64"): "-macosx.tar.gz",
    ("Darwin", "x86_64"): "-macosx-x64.tar.gz",
    ("Linux", "x86_64"): "-linux.tar.gz",
}
# Where the downloaded executable lives; bin/ folders are ignored by git. A release.txt next to
# it names the release it came from, and that file's age says when GitHub was last asked.
PREMAKE_BINARY = ROOT / "premake" / "bin" / ("premake5.exe" if IS_WINDOWS else "premake5")

# The C# assemblies target net9.0, so the 9.x runtime has to be present.
DOTNET_MAJOR = 9
# MSBuild reads the .slnx solution format since the .NET SDK 9.0.200. An older one, and the MSBuild
# that comes with Mono, stops at the first line of a .slnx with error MSB4068.
SLNX_MIN_SDK = (9, 0, 200)
DOTNET_INSTALL_SCRIPT = "https://dot.net/v1/dotnet-install.sh"
DOTNET_DOWNLOAD_PAGE = "https://dotnet.microsoft.com/download/dotnet/%d.0" % DOTNET_MAJOR

CORAL_MANAGED = ROOT / "shado-opengl-api" / "vendor" / "Coral" / "Coral.Managed"
SCRIPT_CORE = ROOT / "Shado-script-core"


# --- small helpers -----------------------------------------------------------

def log(message: str) -> None:
    print(">> " + message, flush=True)


def fail(message: str) -> "NoReturn":
    print("error: " + message, file=sys.stderr, flush=True)
    sys.exit(1)


def run(command, cwd: Path = ROOT, quiet: bool = False, check: bool = True) -> int:
    """Runs a command. With quiet=True its normal output is hidden; errors still show."""
    command = [str(part) for part in command]
    try:
        result = subprocess.run(command, cwd=str(cwd), stdout=subprocess.DEVNULL if quiet else None)
    except OSError as error:
        fail("could not start %s: %s" % (command[0], error))
    if check and result.returncode != 0:
        fail("this command failed with exit code %d:\n  %s" % (result.returncode, " ".join(command)))
    return result.returncode


def output_of(command, cwd: Path = None) -> "str | None":
    """Output of a command, or None if it could not run or failed."""
    try:
        result = subprocess.run([str(part) for part in command], cwd=str(cwd) if cwd else None,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
    except OSError:
        return None
    return result.stdout if result.returncode == 0 else None


def fetch(url: str, headers: "dict | None" = None, timeout: int = 60) -> bytes:
    """The content behind an https URL. Raises OSError if it cannot be had."""
    headers = headers or {}
    if not url.startswith("https://"):
        raise OSError("refusing a connection that is not https: " + url)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as response:
            if not response.geturl().startswith("https://"):
                raise OSError("redirected to a connection that is not https: " + response.geturl())
            return response.read()
    except Exception as error:  # some Python installs have no CA certificates; curl and wget do
        first_error = error
    if shutil.which("curl"):
        command = ["curl", "-fsSL", "--proto", "=https", "--proto-redir", "=https", "--tlsv1.2"]
        for name, value in headers.items():
            command += ["-H", "%s: %s" % (name, value)]
    elif shutil.which("wget"):
        command = ["wget", "-q", "--https-only", "-O", "-"] + ["--header=%s: %s" % item for item in headers.items()]
    else:
        raise OSError(str(first_error))
    result = subprocess.run(command + [url], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if result.returncode != 0:
        raise OSError(str(first_error))
    return result.stdout


def download(url: str, destination: Path) -> None:
    try:
        destination.write_bytes(fetch(url, timeout=120))
    except OSError as error:
        fail("could not download %s: %s" % (url, error))


def subfolders(folder: Path) -> list:
    try:
        return [entry for entry in folder.iterdir() if entry.is_dir()]
    except OSError:
        return []


# --- git submodules ----------------------------------------------------------

def ensure_submodules() -> None:
    """Fetches submodules that were never checked out. Leaves the others alone."""
    listed = (ROOT / ".gitmodules").read_text() if (ROOT / ".gitmodules").exists() else ""
    top_level = re.findall(r"^\s*path\s*=\s*(.+?)\s*$", listed, re.MULTILINE)
    if not top_level:
        return

    status = output_of(["git", "submodule", "status", "--recursive"], cwd=ROOT) if shutil.which("git") else None
    if status is None:
        # Not a git clone (for example a ZIP download), or no git: we can only look.
        empty = [path for path in top_level if not _entries(ROOT / path)]
        if empty:
            fail("these submodules are missing: %s\n  Get the engine with: git clone --recursive <url>"
                 % ", ".join(empty))
        return

    # A leading "-" marks a submodule that is not initialized.
    missing = [line[1:].split()[1] for line in status.splitlines() if line.startswith("-") and len(line.split()) > 1]
    if not missing:
        return
    # `git submodule update` takes top-level paths; a nested one is reached through its parent.
    parents = sorted({top for top in top_level for path in missing if path == top or path.startswith(top + "/")})
    log("Fetching git submodules: " + ", ".join(parents))
    run(["git", "submodule", "update", "--init", "--recursive", "--"] + parents)


def _entries(folder: Path):
    try:
        return list(folder.iterdir())
    except OSError:
        return []


# --- premake -----------------------------------------------------------------

_premake = None


def premake() -> Path:
    """The premake5 to use: premake's latest release, kept in premake/bin/."""
    global _premake
    if _premake is None:
        _premake = _find_premake()
    return _premake


def premake_check(binary: Path) -> tuple:
    """(version, "") if this premake starts on this machine, otherwise (None, why not)."""
    if not binary.is_file():
        return None, "it is not there"
    try:
        # Run it outside the repo so that it does not load our premake5.lua.
        result = subprocess.run([str(binary), "--version"], cwd=tempfile.gettempdir(), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, universal_newlines=True)
    except OSError as error:
        return None, str(error)
    printed = result.stdout.strip()
    if result.returncode != 0:
        return None, printed.splitlines()[-1] if printed else "exit code %d" % result.returncode
    found = re.search(r"(\d+\.\d+\.\d+\S*)\s*$", printed)
    return (found.group(1) if found else "of unknown version"), ""


def _latest_premake_release() -> dict:
    """premake's latest release according to GitHub: its tag, and for each file its URL and sha256."""
    listing = json.loads(fetch(PREMAKE_LATEST_RELEASE, {"Accept": "application/vnd.github+json",
                                                        "User-Agent": "shado-setup"}).decode("utf-8"))
    files = {}
    for asset in listing.get("assets", []):
        digest = asset.get("digest") or ""
        files[asset["name"]] = (asset["browser_download_url"],
                                digest[len("sha256:"):] if digest.startswith("sha256:") else None)
    return {"tag": listing["tag_name"], "files": files}


def _install_premake(release: dict, ending: str) -> "str | None":
    """Downloads the release's file for this machine and puts its executable in premake/bin/.
    Returns None if that worked, otherwise what went wrong. A premake that is already there is
    only replaced once the new one has been seen to start."""
    version = release["tag"].lstrip("v")
    names = [name for name in release["files"] if name.startswith("premake-") and name.endswith(ending)]
    if not names:
        return "premake %s has no download for %s %s" % (version, SYSTEM, MACHINE)
    url, sha256 = release["files"][names[0]]
    log("Downloading premake %s for %s %s..." % (version, SYSTEM, MACHINE))
    try:
        archive = fetch(url, timeout=120)
    except OSError as error:
        return "could not download %s (%s)" % (names[0], error)
    if sha256 and hashlib.sha256(archive).hexdigest() != sha256:
        return "the downloaded %s does not match the checksum GitHub lists for it" % names[0]

    member = "premake5.exe" if names[0].endswith(".zip") else "premake5"
    try:
        if names[0].endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
                executable = bundle.read(member)
        else:
            with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
                inside = [name for name in bundle.getnames() if name.lstrip("./") == member]
                executable = bundle.extractfile(inside[0]).read()
    except (KeyError, IndexError, AttributeError, OSError) as error:
        return "could not find %s inside %s (%s)" % (member, names[0], error)

    PREMAKE_BINARY.parent.mkdir(parents=True, exist_ok=True)
    candidate = PREMAKE_BINARY.with_name("new-" + PREMAKE_BINARY.name)
    candidate.write_bytes(executable)
    candidate.chmod(0o755)
    starts, why_not = premake_check(candidate)
    if not starts:
        candidate.unlink()
        return "premake %s does not start on this machine (%s)" % (version, why_not)
    os.replace(str(candidate), str(PREMAKE_BINARY))
    return None


def _find_premake() -> Path:
    ending = PREMAKE_ASSETS.get(("Windows", "x86_64") if IS_WINDOWS else (SYSTEM, MACHINE))
    problem = "premake publishes no binary for %s %s" % (SYSTEM, MACHINE)
    if ending:
        have, _ = premake_check(PREMAKE_BINARY)
        release_file = PREMAKE_BINARY.with_name("release.txt")
        have_tag = release_file.read_text().strip() if release_file.is_file() else None
        if have and have_tag and time.time() - release_file.stat().st_mtime < PREMAKE_CHECK_INTERVAL:
            return PREMAKE_BINARY  # GitHub was asked recently

        try:
            release, problem = _latest_premake_release(), None
        except Exception as error:
            release, problem = None, "could not ask GitHub for premake's latest release (%s)" % error
        if release:
            # A binary from before release.txt existed is recognised by the version it reports.
            current = have and (have_tag == release["tag"] or (not have_tag and have == release["tag"].lstrip("v")))
            if not current:
                problem = _install_premake(release, ending)
            if not problem:
                release_file.write_text(release["tag"] + "\n")  # this also notes when GitHub was asked
                return PREMAKE_BINARY
        if have:
            log("%s. Keeping the premake %s that is already here." % (problem, have))
            if release_file.is_file():
                os.utime(str(release_file))  # ask again tomorrow, not on every run
            return PREMAKE_BINARY

    on_path = shutil.which("premake5")
    if on_path:
        log("%s. Using %s instead." % (problem, on_path))
        return Path(on_path)
    fail("%s.\n  To use your own, put premake on PATH as 'premake5': https://premake.github.io/download" % problem)


def generate(action: str, folder: Path = ROOT) -> None:
    run([premake(), action], cwd=folder, quiet=True)


# --- C/C++ toolchain ---------------------------------------------------------

# System headers the Linux build includes: OpenGL (GLEW), X11 (GLFW) and zlib (freetype).
LINUX_HEADERS = ("GL/gl.h", "GL/glu.h", "X11/Xlib.h", "X11/extensions/Xrandr.h", "X11/extensions/Xinerama.h",
                 "X11/Xcursor/Xcursor.h", "X11/extensions/XInput2.h", "zlib.h")

def missing_headers(headers, compiler: str = "cc") -> list:
    """The headers the C compiler cannot find. Asking the compiler works wherever a distribution
    keeps its headers. A header counts as missing only if the compiler names it in its error, so
    a compiler that fails for some other reason is not reported as a missing package."""
    missing = []
    for header in headers:
        try:
            result = subprocess.run([compiler, "-E", "-x", "c", "-"], input=("#include <%s>\n" % header).encode(),
                                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except OSError:
            continue
        if result.returncode != 0 and header.encode() in result.stderr:
            missing.append(header)
    return missing


def check_toolchain() -> None:
    """The compiler comes from the operating system. It cannot be downloaded into the repo."""
    if SYSTEM == "Darwin":
        if output_of(["xcode-select", "-p"]) is None:
            fail("Apple's command line developer tools (clang, make) are missing.\n"
                 "  Install them with:  xcode-select --install")
    elif SYSTEM == "Linux":
        missing = [tool for tool in ("make", "cc", "g++") if not shutil.which(tool)] or missing_headers(LINUX_HEADERS)
        if missing:
            fail("missing build tools or headers: %s\n"
                 "  Install your distribution's compiler and the X11/OpenGL headers, for example:\n"
                 "    Debian/Ubuntu: sudo apt install build-essential libgl1-mesa-dev libglu1-mesa-dev "
                 "libx11-dev libxrandr-dev libxinerama-dev libxcursor-dev libxi-dev zlib1g-dev\n"
                 "    Fedora:        sudo dnf install gcc-c++ make mesa-libGL-devel mesa-libGLU-devel "
                 "libX11-devel libXrandr-devel libXinerama-devel libXcursor-devel libXi-devel zlib-devel"
                 % " ".join(missing))


# --- .NET --------------------------------------------------------------------

def _sdk_majors(sdk_names) -> list:
    majors = [name.split(".")[0] for name in sdk_names]
    return [int(major) for major in majors if major.isdigit()]


def slnx_msbuild(root: "Path | None") -> "Path | None":
    """The MSBuild.dll of this .NET install if it can open a .slnx solution, otherwise None.
    `dotnet` runs the newest SDK of an install, so that is the one looked at."""
    if not root:
        return None

    def version(sdk: Path) -> tuple:  # "9.0.119" -> (9, 0, 119); a preview counts as its release
        found = re.match(r"(\d+)\.(\d+)\.(\d+)", sdk.name)
        return tuple(int(part) for part in found.groups()) if found else (0, 0, 0)

    sdks = sorted(subfolders(root / "sdk"), key=version)
    if not sdks or version(sdks[-1]) < SLNX_MIN_SDK:
        return None
    msbuild = sdks[-1] / "MSBuild.dll"
    try:
        return msbuild if msbuild.is_file() and (root / "dotnet").is_file() else None
    except OSError:  # a folder we are not allowed to look into
        return None


def dotnet_root_ok(root: "Path | None") -> bool:
    """True if this .NET install can build the C# projects (SDK 9+) and host them (9.x runtime)."""
    if not root:
        return False
    try:
        if not (root / "dotnet").is_file() or not os.access(str(root / "dotnet"), os.X_OK):
            return False
        if not (root / "host" / "fxr").is_dir():
            return False
    except OSError:  # a folder we are not allowed to look into is not a usable install
        return False
    runtimes = subfolders(root / "shared" / "Microsoft.NETCore.App")
    if not any(runtime.name.startswith("%d." % DOTNET_MAJOR) for runtime in runtimes):
        return False
    return any(major >= DOTNET_MAJOR for major in _sdk_majors(sdk.name for sdk in subfolders(root / "sdk")))


def _dotnet_installs() -> list:
    """Folders that may hold a .NET install, the preferred ones first."""
    home = Path.home()
    candidates = []
    # 1. An explicit DOTNET_ROOT, then the private copy from an earlier run.
    if os.environ.get("DOTNET_ROOT"):
        candidates.append(Path(os.environ["DOTNET_ROOT"]))
    candidates.append(ROOT / ".dotnet")
    # 2. The dotnet on PATH. Asking it where its runtimes are sees through wrapper scripts and symlinks.
    if shutil.which("dotnet"):
        for line in (output_of(["dotnet", "--list-runtimes"]) or "").splitlines():
            found = re.match(r"Microsoft\.NETCore\.App \S+ \[(.+)[/\\]shared[/\\]Microsoft\.NETCore\.App\]$", line.strip())
            if found:
                candidates.append(Path(found.group(1)))
    # 3. Standard install locations (official installers, distro packages, dotnet-install, Homebrew).
    candidates += [Path(path) for path in (
        "/usr/local/share/dotnet", "/usr/share/dotnet", "/usr/lib/dotnet", "/usr/lib64/dotnet",
        str(home / ".dotnet"),
        "/opt/homebrew/opt/dotnet@9/libexec", "/opt/homebrew/opt/dotnet/libexec",
        "/usr/local/opt/dotnet@9/libexec", "/usr/local/opt/dotnet/libexec")]
    return candidates


def _install_private_dotnet(why: str) -> Path:
    """Downloads the .NET SDK into .dotnet/ with Microsoft's install script. Nothing system-wide."""
    destination = ROOT / ".dotnet"
    log("%s Downloading a private copy into %s" % (why, destination))
    log("(one time: a 210 MB download, 600 MB on disk; delete that folder to remove it)")
    if not shutil.which("bash"):
        fail("bash is needed to run Microsoft's .NET install script. Install the .NET %d SDK from %s instead."
             % (DOTNET_MAJOR, DOTNET_DOWNLOAD_PAGE))
    with tempfile.TemporaryDirectory() as scratch:
        installer = Path(scratch) / "dotnet-install.sh"
        download(DOTNET_INSTALL_SCRIPT, installer)
        code = run(["bash", installer, "--channel", "%d.0" % DOTNET_MAJOR, "--install-dir", destination, "--no-path"],
                   check=False)
    if code != 0 or not dotnet_root_ok(destination):
        fail("could not install the .NET %d SDK into %s (see above).\n"
             "  Install it from %s and run this again." % (DOTNET_MAJOR, destination, DOTNET_DOWNLOAD_PAGE))
    return destination


_slnx_dotnet = None  # the .NET install an IDE can open the .slnx with; set by ensure_dotnet()


def ensure_dotnet() -> None:
    """Makes `dotnet` usable for the build, and DOTNET_ROOT known to the editor. Also finds the
    install that can open the .slnx, which is what an IDE has to build with."""
    global _slnx_dotnet
    if IS_WINDOWS:
        # Visual Studio brings the SDK on Windows; check it, do not install it.
        sdks = (output_of(["dotnet", "--list-sdks"]) or "").split("\n") if shutil.which("dotnet") else []
        if not any(major >= DOTNET_MAJOR for major in _sdk_majors(line.strip() for line in sdks if line.strip())):
            log("WARNING: no .NET %d SDK found. Install it with Visual Studio or from %s"
                % (DOTNET_MAJOR, DOTNET_DOWNLOAD_PAGE))
        return
    # Building and running take the 9.x runtime; opening the .slnx takes a recent SDK. These can be
    # two installs: a distribution's .NET 9 package has the runtime, but often an SDK from before
    # the .slnx format. If no install on the machine can do one of the two, a private copy does both.
    installs = _dotnet_installs()
    root = next((install for install in installs if dotnet_root_ok(install)), None)
    opens_slnx = [install for install in installs if slnx_msbuild(install)]
    if root is None:
        root = _install_private_dotnet("No .NET SDK with the %d.x runtime found (the engine's C# code needs that "
                                       "runtime; a newer one does not replace it)." % DOTNET_MAJOR)
    elif not opens_slnx:
        root = _install_private_dotnet("The .NET SDK in %s is too old to open .slnx solutions (that takes %s or newer)."
                                       % (root, ".".join(str(part) for part in SLNX_MIN_SDK)))
    # For the IDE the install that builds comes first, but an SDK the user installed comes before the
    # private copy: the IDE finds such an install by itself too, and it is still there when .dotnet/
    # is deleted.
    private = os.path.realpath(str(ROOT / ".dotnet"))
    for_ide = sorted([root] + opens_slnx, key=lambda install: os.path.realpath(str(install)) == private)
    _slnx_dotnet = next((install for install in for_ide if slnx_msbuild(install)), None)
    # The editor loads the .NET runtime from DOTNET_ROOT (host/fxr/*/libhostfxr.*).
    os.environ["DOTNET_ROOT"] = str(root)
    os.environ["PATH"] = str(root) + os.pathsep + os.environ.get("PATH", "")
    os.environ["DOTNET_NOLOGO"] = "1"
    log(".NET: " + str(root))


# --- JetBrains Rider (macOS/Linux) -------------------------------------------

# Rider keeps the personal settings of a solution next to it, in <name>.sln.DotSettings.user (it
# uses that name for a .slnx too). These entries of it say which MSBuild builds the solution.
RIDER_TOOLSET_SETTING = "/Default/Environment/Hierarchy/Build/BuildTool/%s/@EntryValue"
RIDER_NO_SETTINGS = ('<wpf:ResourceDictionary xml:space="preserve" '
                     'xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml" '
                     'xmlns:s="clr-namespace:System;assembly=mscorlib" '
                     'xmlns:ss="urn:shemas-jetbrains-com:settings-storage-xaml" '
                     'xmlns:wpf="http://schemas.microsoft.com/winfx/2006/xaml/presentation">'
                     '</wpf:ResourceDictionary>')

_rider_msbuild = None  # the MSBuild that Rider was told to use; set by point_rider_at_msbuild()


def point_rider_at_msbuild(folder: Path) -> None:
    """Tells JetBrains Rider to build the solutions in `folder` with the MSBuild that
    ensure_dotnet() found. Left to detect one, Rider takes Mono's MSBuild for a solution that
    lists .vcxproj projects, and that one can open neither a .slnx nor a .NET 9 project."""
    global _rider_msbuild
    msbuild = None if IS_WINDOWS else slnx_msbuild(_slnx_dotnet)
    if not msbuild:
        return
    try:
        listed = (msbuild.parent / "MSBuild.deps.json").read_text(encoding="utf-8", errors="replace")
    except OSError:
        listed = ""
    version = re.search(r'"Microsoft\.Build/(\d+)\.', listed)
    if not version:
        return  # an SDK laid out in a way this script does not know: leave Rider's settings alone
    entries = (("CustomBuildToolPath", "String", str(msbuild)),
               ("DotNetCliExePath", "String", str(_slnx_dotnet / "dotnet")),
               # Rider's number for an MSBuild version: its major version in the upper 16 bits.
               ("MsbuildVersion", "Int64", str(int(version.group(1)) << 16)))
    for solution in sorted(folder.glob("*.slnx")):
        settings = solution.with_name(solution.stem + ".sln.DotSettings.user")
        try:
            _put_in_rider_settings(settings, entries)
            _rider_msbuild = msbuild
        except (OSError, ValueError) as error:  # ValueError: not UTF-8, or not a settings file
            log("WARNING: could not write %s (%s)." % (settings, error))


def _put_in_rider_settings(settings: Path, entries) -> bool:
    """Sets these entries in a Rider settings file; whatever else the file holds stays as it is.
    Returns False if the file already said the same."""
    raw = {"encoding": "utf-8", "newline": ""}  # nothing translated: Rider's line ends and BOM stay
    end = "</wpf:ResourceDictionary>"
    before = None
    if settings.exists():
        with open(str(settings), "r", **raw) as handle:
            before = handle.read()
    if before is None or not before.strip():
        text = RIDER_NO_SETTINGS
    elif end in before:
        text = before
    else:
        raise ValueError("it does not look like a settings file written by Rider")
    for name, kind, value in entries:
        key = RIDER_TOOLSET_SETTING % name
        entry = '<s:%s x:Key="%s">%s</s:%s>' % (kind, key, escape(value), kind)
        present = re.search(r'<s:\w+ x:Key="%s"(?:\s*/>|>.*?</s:\w+>)' % re.escape(key), text, re.DOTALL)
        if present:
            text = text[:present.start()] + entry + text[present.end():]
        else:  # Rider's own layout: one entry a line, the closing tag right behind the last one
            at = text.rindex(end)
            text = text[:at] + "\n\t" + entry + text[at:]
    if text == before:
        return False
    temporary = settings.with_name(settings.name + ".shado-tmp")
    with open(str(temporary), "w", **raw) as handle:
        handle.write(text)
    os.replace(str(temporary), str(settings))
    return True


# --- SHADO_DIR ---------------------------------------------------------------

# The environment this script was started with, before it adds .NET and the like for the programs
# it runs. A new shell for the terminal gets this one, plus SHADO_DIR.
_STARTING_ENVIRONMENT = dict(os.environ)

_engine_dir_note = []  # what closing_notes() says about SHADO_DIR if no new shell is started
_terminal_lacks_engine_dir = False  # SHADO_DIR is saved, but the terminal this runs in lacks it
_UNKNOWN = object()
_shell_for_terminal = _UNKNOWN  # see shell_for_this_terminal()


def _exists(path: Path) -> bool:
    try:
        return path.exists()
    except OSError:
        return False


def shell_startup_files() -> list:
    """The startup files to export SHADO_DIR from: the one of the user's shell, created if need be,
    and those of zsh and bash that exist already, so that the other shell has it too."""
    home = Path.home()
    zsh = Path(os.environ.get("ZDOTDIR") or str(home)) / ".zshenv"  # every zsh reads it, interactive or not
    bashrc = home / ".bashrc"  # an interactive bash that is no login shell reads it (terminals on Linux)
    # A login bash (macOS terminals, ssh) reads only the first of these that exists. Creating a
    # .bash_profile would hide the user's .profile from it, so the one bash reads is the one used.
    bash_login = next((home / name for name in (".bash_profile", ".bash_login", ".profile")
                       if _exists(home / name)), None)
    shell = Path(os.environ.get("SHELL", "")).name
    if shell == "zsh":
        own = zsh
    elif shell == "bash":
        own = (bash_login or home / ".bash_profile") if SYSTEM == "Darwin" else bashrc
    else:
        own = home / ".profile"
    files = [own]
    for other in (zsh, bashrc, bash_login):
        if other is not None and other not in files and _exists(other):
            files.append(other)
    return files


def set_engine_dir(save_for_new_terminals: bool) -> None:
    """Points SHADO_DIR at this folder: for this run always, and for future terminals if asked."""
    global _engine_dir_note, _terminal_lacks_engine_dir
    value = str(ROOT)
    # A program cannot change the variables of the shell that started it. So the terminal this
    # script runs in has SHADO_DIR afterwards only if it had it before. If it did not, the script
    # ends by starting a new shell in it (start_shell_for_this_terminal), or says what to type.
    inherited = os.environ.get(ENGINE_DIR_VAR)
    in_this_terminal = bool(inherited) and os.path.realpath(inherited) == os.path.realpath(value)
    os.environ[ENGINE_DIR_VAR] = value
    if not save_for_new_terminals:
        return
    saved = "%s is saved for terminals opened from now on. This terminal does not have it yet: " % ENGINE_DIR_VAR

    if IS_WINDOWS:
        # setx writes it to the user's environment variables in the registry, for programs started later.
        if run(["setx", ENGINE_DIR_VAR, value], quiet=True, check=False) == 0:
            log("%s=%s (saved in your user environment variables)" % (ENGINE_DIR_VAR, value))
            if not in_this_terminal:
                _terminal_lacks_engine_dir = True
                _engine_dir_note = [saved + "open a new one, or run this here:",
                                    "    PowerShell:  $env:%s = '%s'" % (ENGINE_DIR_VAR, value.replace("'", "''")),
                                    '    cmd:         set "%s=%s"' % (ENGINE_DIR_VAR, value)]
        else:
            log("WARNING: could not save %s. Set it yourself to: %s" % (ENGINE_DIR_VAR, value))
        return

    # There is no registry on macOS/Linux: the variable is exported from the shells' startup files.
    export = "export %s=%s" % (ENGINE_DIR_VAR, shlex.quote(value))
    holding, added = [], False
    for profile in shell_startup_files():
        try:
            added = _save_in_shell_profile(profile, export) or added
            holding.append(str(profile))
        except (OSError, UnicodeError) as error:
            log("WARNING: could not save %s in %s (%s). Add this line yourself: %s"
                % (ENGINE_DIR_VAR, profile, error, export))
    if not holding:
        return
    log("%s=%s (%s in %s)" % (ENGINE_DIR_VAR, value, "saved" if added else "already saved", ", ".join(holding)))
    if not in_this_terminal:
        _terminal_lacks_engine_dir = True
        _engine_dir_note = [saved + "open a new one, or run this here:", "    " + export]


def shell_for_this_terminal() -> "tuple | None":
    """(path, argv[0]) of a new shell to start in the terminal this script was typed into, so that
    the terminal has SHADO_DIR. None if there is no such shell to start: the terminal has the
    variable already, or the script was not started from the prompt of an interactive zsh or bash
    (but from Windows, a script, an IDE, a pipe)."""
    global _shell_for_terminal
    if _shell_for_terminal is _UNKNOWN:
        _shell_for_terminal = None
        if _terminal_lacks_engine_dir and not IS_WINDOWS:
            _shell_for_terminal = _interactive_parent_shell()
    return _shell_for_terminal


def _interactive_parent_shell() -> "tuple | None":
    try:
        if not all(os.isatty(fd) for fd in (0, 1, 2)):
            return None
        parent = os.getppid()
        # An interactive shell starts each command in a process group of its own and hands it the
        # terminal (job control). A shell that runs a script or a -c command does neither.
        if os.getpgid(parent) == os.getpgrp() or os.tcgetpgrp(0) != os.getpgrp():
            return None
    except OSError:
        return None
    words = (output_of(["ps", "-o", "args=", "-p", str(parent)]) or "").split()
    if not words:
        return None
    name = os.path.basename(words[0].lstrip("-"))
    options = words[1:]
    if name not in ("zsh", "bash") or any(not word.startswith("-") for word in options):
        return None  # another program, or a shell that runs a script
    clusters = [word[1:] for word in options if not word.startswith("--")]
    if any("c" in cluster for cluster in clusters):
        return None  # a shell that runs a -c command
    login = words[0].startswith("-") or "--login" in options or any("l" in cluster for cluster in clusters)
    configured = os.environ.get("SHELL", "")
    path = configured if Path(configured).name == name and os.access(configured, os.X_OK) else shutil.which(name)
    return (path, "-" + name if login else name) if path else None


def start_shell_for_this_terminal() -> None:
    """Replaces this script with a new shell in its terminal, one that has SHADO_DIR, if there is one
    to start (see shell_for_this_terminal). The shell that started the script is still there below
    it, without the variable: exit goes back to it."""
    shell = shell_for_this_terminal()
    if not shell:
        return
    path, argv0 = shell
    environment = dict(_STARTING_ENVIRONMENT)
    environment[ENGINE_DIR_VAR] = str(ROOT)
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        os.execve(path, [argv0], environment)
    except OSError as error:
        log("WARNING: could not start %s (%s)." % (path, error))
        for line in _engine_dir_note:
            log(line)


def _save_in_shell_profile(profile: Path, export: str) -> bool:
    """Adds or updates our one export line; the rest of the file is left exactly as it is.
    Returns False if the line was already there."""
    # Read and write without translating anything: odd bytes and line endings stay as they are.
    raw = {"encoding": "utf-8", "errors": "surrogateescape", "newline": ""}
    text = ""
    if profile.exists():
        with open(str(profile), "r", **raw) as handle:
            text = handle.read()
    ours = re.search(r"^export %s=.*$" % ENGINE_DIR_VAR, text, re.MULTILINE)
    if ours and ours.group(0) == export:
        return False
    if not ours:
        # Appending cannot damage what is already in the file.
        separator = "" if not text else ("\n" if text.endswith("\n") else "\n\n")
        with open(str(profile), "a", **raw) as handle:
            handle.write(separator + "# Shado engine folder, added by its scripts/setup.py\n" + export + "\n")
        return True
    # The engine moved: swap the old line for the new one, through a temporary file so that an
    # interrupted write cannot leave a half-written startup file behind.
    target = profile.resolve()  # a symlinked dotfile stays a symlink
    temporary = target.with_name(target.name + ".shado-tmp")
    with open(str(temporary), "w", **raw) as handle:
        handle.write(text[:ours.start()] + export + text[ours.end():])
    shutil.copymode(str(target), str(temporary))
    os.replace(str(temporary), str(target))
    return True


# --- build and run (macOS/Linux) ---------------------------------------------

def editor_binary() -> "Path | None":
    system = "macosx" if SYSTEM == "Darwin" else "linux"
    arch = "AARCH64" if MACHINE == "arm64" else "x86_64"  # premake's %{cfg.architecture}
    expected = ROOT / "bin" / ("Release-%s-%s" % (system, arch)) / "shado-editor" / "shado-editor"
    if expected.is_file():
        return expected
    found = sorted((ROOT / "bin").glob("Release-*/shado-editor/shado-editor"))
    return found[0] if found else None


def build(clean: bool) -> None:
    """Native code with make, C# assemblies with dotnet, then the assemblies next to the editor."""
    if clean:
        log("Cleaning...")
        run(["make", "config=release", "clean"], quiet=True, check=False)

    log("Building native code (engine, editor, dependencies)...")
    jobs = [] if "MAKEFLAGS" in os.environ else ["-j%d" % (os.cpu_count() or 1)]
    run(["make"] + jobs + ["config=release", "shado-editor"])

    log("Building C# assemblies...")
    # Coral.Managed from its own static csproj; Shado-script-core from the csproj premake generated.
    flags = ["-c", "Release", "--nologo", "-v", "q"]
    run(["dotnet", "build", CORAL_MANAGED / "Coral.Managed-Static.csproj", "-o", CORAL_MANAGED / "bin-managed"] + flags)
    run(["dotnet", "build", SCRIPT_CORE / "Shado-script-core.csproj", "-o", SCRIPT_CORE / "bin-core"] + flags)

    editor = editor_binary()
    if editor is None:
        fail("the build finished but bin/Release-*/shado-editor/shado-editor is not there.")
    deploy = editor.parent / "DotNet"
    log("Copying the C# assemblies to %s" % deploy.relative_to(ROOT))
    deploy.mkdir(parents=True, exist_ok=True)
    for assembly in (CORAL_MANAGED / "bin-managed" / "Coral.Managed.dll",
                     CORAL_MANAGED / "bin-managed" / "Coral.Managed.runtimeconfig.json",
                     CORAL_MANAGED / "bin-managed" / "Coral.Managed.deps.json",
                     SCRIPT_CORE / "bin-core" / "Shado-script-core.dll"):
        shutil.copy2(str(assembly), str(deploy))


def run_editor() -> None:
    editor = editor_binary()
    if editor is None:
        fail("the editor is not built yet. Run: python3 scripts/setup.py --run")
    log("Starting the editor: %s" % editor.relative_to(ROOT))
    sys.stdout.flush()
    if not shell_for_this_terminal():
        os.chdir(str(ROOT))
        os.execv(str(editor), [str(editor)])
    # The terminal gets a new shell once the editor is closed, so the editor runs as a child.
    process = subprocess.Popen([str(editor)], cwd=str(ROOT))
    while True:
        try:
            code = process.wait()
            break
        except KeyboardInterrupt:  # Ctrl-C reached the editor as well; it decides when it is done
            pass
    if code:
        log("The editor %s." % ("exited with code %d" % code if code > 0 else "was stopped by signal %d" % -code))
    start_shell_for_this_terminal()
    sys.exit(code if code >= 0 else 128 - code)


# --- game projects -----------------------------------------------------------

def setup_project(folder: Path) -> "str | None":
    """Generates the C# solution of a game project and, on macOS/Linux, builds its script assembly.
    Returns the name of the solution to open in an IDE on macOS/Linux."""
    folder = folder.resolve()
    if folder.is_file():
        folder = folder.parent
    if not (folder / "premake5.lua").is_file():
        fail("%s has no premake5.lua, so it is not a Shado game project." % folder)

    log("Generating the C# solution in %s" % folder)
    generate(VS_ACTION, folder)
    point_rider_at_msbuild(folder)
    if IS_WINDOWS:
        log("Open the .slnx in that folder with Visual Studio and build it.")
        return None

    # The .sproj names the project and says where the editor loads its script assembly from.
    projects = sorted(folder.glob("*.sproj"))
    settings = projects[0].read_text() if projects else ""
    name = re.search(r"^\s*Name:\s*(.+?)\s*$", settings, re.MULTILINE)
    module = re.search(r"^\s*ScriptModulePath:\s*(.+?)\s*$", settings, re.MULTILINE)
    if not name or not module:
        fail("%s has no .sproj file with a Name and a ScriptModulePath." % folder)
    name, module = (found.group(1).strip("\"'") for found in (name, module))  # YAML may quote the values
    csproj = folder / (name + ".csproj")
    if not csproj.is_file():
        fail("premake did not generate %s. The project in premake5.lua must be named like the .sproj's Name."
             % csproj.name)
    assembly = folder / module.replace("\\", "/")  # may be absolute; then `folder` is ignored

    # No -p:Platform here on purpose. premake's x64 platform would mark the assembly x64-only, which
    # an Apple Silicon editor cannot load. The default (AnyCPU) loads everywhere; -o puts it in place.
    log("Building %s..." % csproj.name)
    run(["dotnet", "build", csproj, "-c", "Release", "-o", assembly.parent, "--nologo", "-v", "q"])
    if not assembly.is_file():
        fail("the build finished but %s is not there." % assembly)
    log("Done. The editor loads this project's scripts from %s" % assembly)
    solutions = sorted(folder.glob("*.slnx"))
    return solutions[0].name if solutions else None


# --- main --------------------------------------------------------------------

def closing_notes(solution: "str | None" = None, before_editor: bool = False) -> None:
    """What is left for the user to do. Printed last, so that it is not lost in the output above."""
    if solution and not IS_WINDOWS and _rider_msbuild:
        log("To edit code, open %s in JetBrains Rider. Rider is set to build it with this MSBuild:" % solution)
        log("  %s" % _rider_msbuild)
    elif solution and not IS_WINDOWS:
        log("To edit code, open %s in JetBrains Rider. If Rider reports MSB4068, it picked an MSBuild" % solution)
        log("  that is too old for .slnx (Mono's, or a .NET SDK before %s)."
            % ".".join(str(part) for part in SLNX_MIN_SDK))
        msbuild = slnx_msbuild(_slnx_dotnet)
        if msbuild:
            log("  Then choose these in its Settings > Build, Execution, Deployment > Toolset and Build:")
            log("    .NET CLI executable path:  %s" % (_slnx_dotnet / "dotnet"))
            log("    MSBuild version:           %s" % msbuild)
    if not _terminal_lacks_engine_dir:
        return
    shell = shell_for_this_terminal()
    if shell:
        log("%s is saved for terminals opened from now on. %s this terminal gets a new %s that has it"
            % (ENGINE_DIR_VAR, "When the editor closes," if before_editor else "Now", shell[1].lstrip("-")))
        log("  (exit goes back to the shell you were in, which does not have it).")
    else:
        for line in _engine_dir_note:
            log(line)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Sets up, builds and runs the Shado engine.",
        epilog="Without options: checks dependencies and generates the project files.")
    parser.add_argument("--build", action="store_true", help="also build the engine and the editor (macOS/Linux)")
    parser.add_argument("--run", action="store_true", help="also build, then start the editor (macOS/Linux)")
    parser.add_argument("--no-build", action="store_true", help="with --run: start the editor without rebuilding")
    parser.add_argument("--clean", action="store_true", help="with --build or --run: clean before building")
    parser.add_argument("--project", metavar="DIR", help="set up the C# project of the game in DIR instead")
    parser.add_argument("--no-global-env", action="store_true",
                        help="do not save %s for new terminals" % ENGINE_DIR_VAR)
    options = parser.parse_args()

    wants_build = (options.build or options.run) and not options.no_build
    if IS_WINDOWS and (options.build or options.run):
        fail("--build and --run are for macOS/Linux. On Windows, build shado-opengl-api.slnx in Visual Studio.")

    log("Shado setup on %s %s" % (SYSTEM, MACHINE))
    ensure_submodules()
    log("premake: %s (%s)" % (premake_check(premake())[0], premake()))
    ensure_dotnet()
    set_engine_dir(not options.no_global_env)

    if options.project:
        closing_notes(setup_project(Path(options.project)))
        start_shell_for_this_terminal()
        return

    if options.run and options.no_build:
        closing_notes(before_editor=True)
        run_editor()

    check_toolchain()
    log("Generating project files (%s)..." % (VS_ACTION if IS_WINDOWS else MAKE_ACTION + ", " + VS_ACTION))
    if not IS_WINDOWS:
        generate(MAKE_ACTION)
    generate(VS_ACTION)
    point_rider_at_msbuild(ROOT)

    if wants_build:
        build(options.clean)
    if options.run:
        closing_notes("shado-opengl-api.slnx", before_editor=True)  # before the editor takes the terminal
        run_editor()

    if IS_WINDOWS:
        log("Done. Open shado-opengl-api.slnx in Visual Studio, switch to Release and build.")
    elif wants_build:
        log("Done. Start the editor with: python3 scripts/setup.py --run --no-build")
    else:
        log("Done. Build and start the editor with: python3 scripts/setup.py --run")
    closing_notes("shado-opengl-api.slnx")
    start_shell_for_this_terminal()


if __name__ == "__main__":
    if sys.version_info < (3, 8):
        sys.exit("This script needs Python 3.8 or newer.")
    main()
