"""Verified, staged desktop update downloads for Rama Launchpad.

No update is executed or installed by this module. Assets are downloaded to a
temporary file, validated against a SHA-256 manifest, then atomically staged.
Installation remains an explicit step (or is delegated to a package manager).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

TRUSTED_ASSET_HOSTS = frozenset({
    "github.com", "objects.githubusercontent.com",
    "release-assets.githubusercontent.com", "github-releases.githubusercontent.com", "githubusercontent.com",
})
MAX_ASSET_BYTES = 2 * 1024 * 1024 * 1024


class UpdateError(ValueError):
    """Safe user-facing update validation or download error."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _validate_url(url: str) -> str:
    parsed = urlsplit(url)
    host = (parsed.hostname or "").casefold()
    try:
        port = parsed.port
    except ValueError:
        raise UpdateError("Update download URL has an invalid port.") from None
    if parsed.scheme != "https" or host not in TRUSTED_ASSET_HOSTS:
        raise UpdateError("Update downloads must use HTTPS on a trusted GitHub asset host.")
    if parsed.username or parsed.password or port not in (None, 443):
        raise UpdateError("Update download URL contains unsupported authority information.")
    if parsed.fragment:
        raise UpdateError("Update download URL cannot contain a fragment.")
    return url


def sha256_file(path: str | Path, *, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_asset(path: str | Path, expected_sha256: str) -> bool:
    expected = expected_sha256.strip().casefold()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise UpdateError("Expected SHA-256 must be a 64-character hexadecimal digest.")
    return sha256_file(path) == expected


def stage_verified_asset(url: str, expected_sha256: str, destination: str | Path,
                         *, max_bytes: int = MAX_ASSET_BYTES) -> dict:
    """Download and atomically stage a release asset after checksum validation."""
    current = _validate_url(url)
    expected = expected_sha256.strip().casefold()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise UpdateError("Expected SHA-256 must be a 64-character hexadecimal digest.")
    if not 1 <= max_bytes <= MAX_ASSET_BYTES:
        raise UpdateError("The download size limit is outside the supported range.")
    target = Path(destination).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and target.is_dir():
        raise UpdateError("Update destination must be a file path.")
    fd, temp_name = tempfile.mkstemp(prefix=".rama-update-", suffix=".part",
                                     dir=str(target.parent))
    temp = Path(temp_name)
    total = 0
    digest = hashlib.sha256()
    opener = build_opener(_NoRedirect())
    try:
        for _ in range(6):
            request = Request(current, headers={"User-Agent": "Rama-Launchpad-Updater/1",
                                                "Accept": "application/octet-stream"})
            try:
                response = opener.open(request, timeout=30)
            except HTTPError as exc:
                if exc.code not in {301, 302, 303, 307, 308}:
                    raise UpdateError(f"Release server returned HTTP {exc.code}.") from None
                location = exc.headers.get("Location")
                if not location:
                    raise UpdateError("Release server returned an invalid redirect.") from None
                current = _validate_url(location)
                continue
            with response, os.fdopen(fd, "wb") as handle:
                fd = -1
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise UpdateError("Update asset exceeds the configured download size limit.")
                    digest.update(chunk)
                    handle.write(chunk)
                handle.flush()
                os.fsync(handle.fileno())
            break
        else:
            raise UpdateError("Release download exceeded the redirect limit.")
        actual = digest.hexdigest()
        if actual != expected:
            raise UpdateError("Update asset checksum does not match the published SHA-256.")
        os.replace(temp, target)
        return {"staged": True, "path": str(target), "size_bytes": total,
                "sha256": actual, "verified": True, "installed": False}
    except UpdateError:
        raise
    except (URLError, TimeoutError, OSError):
        raise UpdateError("Could not download or stage the release asset.") from None
    finally:
        if fd >= 0:
            os.close(fd)
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass



def fetch_checksum_manifest(url: str, *, max_bytes: int = 1024 * 1024) -> str:
    """Read a small SHA-256 manifest from a trusted GitHub release host."""
    current = _validate_url(url)
    opener = build_opener(_NoRedirect())
    for _ in range(6):
        request = Request(current, headers={"User-Agent": "Rama-Launchpad-Updater/1",
                                            "Accept": "text/plain"})
        try:
            response = opener.open(request, timeout=20)
        except HTTPError as exc:
            if exc.code not in {301, 302, 303, 307, 308}:
                raise UpdateError(f"Checksum manifest server returned HTTP {exc.code}.") from None
            location = exc.headers.get("Location")
            if not location:
                raise UpdateError("Checksum manifest redirect is invalid.") from None
            current = _validate_url(location)
            continue
        with response:
            raw = response.read(max_bytes + 1)
        if len(raw) > max_bytes:
            raise UpdateError("Checksum manifest exceeds the size limit.")
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            raise UpdateError("Checksum manifest is not valid UTF-8 text.") from None
    raise UpdateError("Checksum manifest exceeded the redirect limit.")

def read_checksum_manifest(text: str, asset_name: str) -> str:
    """Return a SHA-256 digest from a conventional sha256sum manifest."""
    if len(text) > 1024 * 1024:
        raise UpdateError("Checksum manifest is too large.")
    for line in text.splitlines():
        match = re.fullmatch(r"\s*([0-9a-fA-F]{64})\s+\*?(.+?)\s*", line)
        if match and Path(match.group(2)).name == asset_name:
            return match.group(1).lower()
    raise UpdateError(f"No SHA-256 checksum was published for {asset_name}.")



def desktop_platform_identity(system: str | None = None, machine: str | None = None) -> tuple[str, str]:
    """Return the normalized OS and CPU architecture for published desktop builds."""
    os_name = (system or platform.system()).casefold()
    raw_arch = (machine or platform.machine()).casefold()
    arch = "x86_64" if raw_arch in {"amd64", "x86_64"} else (
        "arm64" if raw_arch in {"arm64", "aarch64"} else raw_arch
    )
    if os_name == "windows" and arch in {"x86_64", "arm64"}:
        return "windows", arch
    if os_name == "linux" and arch in {"x86_64", "arm64"}:
        return "linux", arch
    if os_name == "darwin" and arch == "arm64":
        return "macos", arch
    raise UpdateError(f"No signed-by-checksum Rama desktop package is published for {os_name}/{raw_arch}.")


def desktop_asset_name(system: str | None = None, machine: str | None = None) -> str:
    """Choose only a published desktop asset that matches this host."""
    platform_name, architecture = desktop_platform_identity(system, machine)
    if platform_name == "windows":
        return (
            "RamaLaunchpad-windows-arm64.zip"
            if architecture == "arm64" else "RamaLaunchpad-windows-x64.zip"
        )
    if platform_name == "linux":
        return (
            "RamaLaunchpad-linux-arm64.zip"
            if architecture == "arm64" else "RamaLaunchpad-linux-x64.zip"
        )
    return "RamaLaunchpad-macos-arm64.zip"


def _github_release(repository: str, channel: str) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise UpdateError("Release repository must be in owner/name form.")
    if channel not in {"stable", "beta"}:
        raise UpdateError("Release channel must be stable or beta.")
    url = f"https://api.github.com/repos/{repository}/releases?per_page=20"
    request = Request(url, headers={"Accept": "application/vnd.github+json",
                                    "User-Agent": "Rama-Launchpad-Updater/1"}, method="GET")
    try:
        with build_opener(_NoRedirect()).open(request, timeout=20) as response:
            raw = response.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            raise UpdateError("Release metadata exceeded the 4 MB size limit.")
        releases = json.loads(raw.decode("utf-8")) if raw else []
    except HTTPError as exc:
        raise UpdateError(f"GitHub Releases returned HTTP {exc.code}.") from None
    except (URLError, TimeoutError, OSError):
        raise UpdateError("Could not reach GitHub Releases. Check the network connection.") from None
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise UpdateError("GitHub returned invalid release metadata.") from None
    if not isinstance(releases, list):
        raise UpdateError("GitHub returned an unexpected releases response.")
    release = next((item for item in releases
                    if isinstance(item, dict) and not item.get("draft")
                    and ((channel == "beta" and item.get("prerelease"))
                         or (channel == "stable" and not item.get("prerelease")))), None)
    if not release:
        raise UpdateError("No published release is available for the selected channel.")
    assets = release.get("assets") if isinstance(release.get("assets"), list) else []
    normalized = {}
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        if name and url:
            normalized[name] = {"name": name, "url": url, "size": asset.get("size")}
    return {
        "tag": str(release.get("tag_name") or ""),
        "name": str(release.get("name") or ""),
        "published_at": release.get("published_at"),
        "html_url": release.get("html_url"),
        "assets": normalized,
    }


def default_update_destination(asset_name: str) -> Path:
    """Platform-appropriate staging directory; never replaces the running app."""
    if platform.system() == "Windows":
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
        return root / "Rama" / "updates" / asset_name
    if platform.system() == "Darwin":
        return Path.home() / "Library" / "Application Support" / "Rama" / "updates" / asset_name
    return Path.home() / ".local" / "share" / "rama" / "updates" / asset_name


def default_install_directory() -> Path:
    """Per-user installation directory used by the platform installer scripts."""
    if platform.system() == "Windows":
        root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
        return root / "Programs" / "RamaLaunchpad"
    if platform.system() == "Darwin":
        return Path.home() / "Applications" / "RamaLaunchpad.app" / "Contents" / "MacOS"
    return Path.home() / ".local" / "opt" / "rama-launchpad"


def _application_is_running(executable: Path) -> bool:
    """Best-effort process check; fail closed when the app is visibly running."""
    if not executable.exists():
        return False
    system = platform.system()
    if system == "Windows":
        try:
            result = subprocess.run(
                ["tasklist", "/FI", f"IMAGENAME eq {executable.name}", "/FO", "CSV", "/NH"],
                capture_output=True, text=True, timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        output = (result.stdout or "").casefold()
        return executable.name.casefold() in output and "no tasks are running" not in output
    if system == "Linux":
        proc_root = Path("/proc")
        if not proc_root.is_dir():
            return False
        try:
            target = executable.resolve()
            for entry in proc_root.iterdir():
                if not entry.name.isdigit():
                    continue
                try:
                    if (entry / "exe").resolve(strict=True) == target:
                        return True
                except (OSError, RuntimeError):
                    continue
        except OSError:
            return False
        return False
    if system == "Darwin":
        lsof = shutil.which("lsof")
        if not lsof:
            return False
        try:
            result = subprocess.run(
                [lsof, "-t", "--", str(executable)],
                capture_output=True, text=True, timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return any(line.strip().isdigit() and int(line.strip()) != os.getpid()
                   for line in (result.stdout or "").splitlines())
    return False


def _safe_package_members(archive: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    allowed = {
        "RamaLaunchpad", "RamaLaunchpad.exe",
        "rama-launchpad-update", "rama-launchpad-update.exe",
        "README.md", "pyproject.toml",
        "install-linux.sh", "uninstall-linux.sh",
        "install-macos.sh", "uninstall-macos.sh",
        "install-windows.ps1", "uninstall-windows.ps1",
        "install.sh", "uninstall.sh", "install.ps1", "uninstall.ps1",
        "RAMA-PLATFORM.json",
    }
    members: dict[str, zipfile.ZipInfo] = {}
    total_size = 0
    for info in archive.infolist():
        name = info.filename
        path = PurePosixPath(name)
        mode = info.external_attr >> 16
        if (not name or "\\" in name or path.is_absolute() or len(path.parts) != 1
                or any(part in {"", ".", ".."} for part in path.parts)
                or stat.S_ISLNK(mode)):
            raise UpdateError("Update package contains an unsafe path or symbolic link.")
        if info.is_dir():
            raise UpdateError("Update package must contain flat files only.")
        if name not in allowed:
            raise UpdateError(f"Update package contains an unexpected file: {name}.")
        if name in members:
            raise UpdateError(f"Update package contains a duplicate file: {name}.")
        total_size += info.file_size
        if info.file_size < 0 or total_size > 1024 * 1024 * 1024:
            raise UpdateError("Update package exceeds the 1 GB unpacked size limit.")
        members[name] = info
    return members


def _validate_package_platform(archive: zipfile.ZipFile,
                               members: dict[str, zipfile.ZipInfo]) -> dict:
    """Reject a verified ZIP unless its embedded build identity matches this host."""
    info = members.get("RAMA-PLATFORM.json")
    if info is None:
        raise UpdateError("Update package is missing its required platform descriptor.")
    if info.file_size < 1 or info.file_size > 4096:
        raise UpdateError("Update package platform descriptor has an invalid size.")
    try:
        with archive.open(info, "r") as handle:
            raw = handle.read(4097)
        descriptor = json.loads(raw.decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RuntimeError):
        raise UpdateError("Update package platform descriptor is not valid JSON.") from None
    if not isinstance(descriptor, dict) or type(descriptor.get("schema_version")) is not int:
        raise UpdateError("Update package platform descriptor has an unsupported schema.")
    if descriptor["schema_version"] != 1:
        raise UpdateError("Update package platform descriptor has an unsupported schema.")

    expected_platform, expected_architecture = desktop_platform_identity()
    actual_platform = descriptor.get("platform")
    actual_architecture = descriptor.get("architecture")
    if (actual_platform, actual_architecture) != (expected_platform, expected_architecture):
        raise UpdateError(
            f"Update package targets {actual_platform}/{actual_architecture}; "
            f"this host requires {expected_platform}/{expected_architecture}."
        )
    app_name = "RamaLaunchpad.exe" if expected_platform == "windows" else "RamaLaunchpad"
    updater_name = "rama-launchpad-update.exe" if expected_platform == "windows" else "rama-launchpad-update"
    if (descriptor.get("asset_name") != desktop_asset_name()
            or descriptor.get("application") != app_name
            or descriptor.get("updater") != updater_name):
        raise UpdateError("Update package descriptor does not match the expected host release asset.")
    return descriptor


def _replace_installed_file(staged: Path, target: Path) -> Path | None:
    """Atomically replace one file while keeping the immediately previous version."""
    backup = target.with_name(target.name + ".previous")
    backup_temp = target.with_name(target.name + ".previous.tmp")
    if target.exists():
        try:
            backup_temp.unlink(missing_ok=True)
            shutil.copy2(target, backup_temp)
            os.replace(backup_temp, backup)
            os.replace(staged, target)
        except PermissionError:
            backup_temp.unlink(missing_ok=True)
            raise UpdateError("Close Rama Launchpad and retry the update; Windows may lock the running executable.") from None
        except OSError:
            backup_temp.unlink(missing_ok=True)
            raise UpdateError(f"Could not replace {target.name}; the previous version was preserved.") from None
        return backup
    try:
        os.replace(staged, target)
    except PermissionError:
        raise UpdateError("The installation directory is not writable. Choose a user-owned directory.") from None
    except OSError:
        raise UpdateError(f"Could not install {target.name} into the selected directory.") from None
    return None


def install_verified_package(package: str | Path, expected_sha256: str,
                             install_dir: str | Path | None = None) -> dict:
    """Install an already checksum-verified desktop ZIP without executing it."""
    package_path = Path(package).expanduser().resolve()
    if not package_path.is_file() or not verify_asset(package_path, expected_sha256):
        raise UpdateError("Update package is missing or its SHA-256 checksum does not match.")
    app_name = "RamaLaunchpad.exe" if platform.system() == "Windows" else "RamaLaunchpad"
    updater_name = "rama-launchpad-update.exe" if platform.system() == "Windows" else "rama-launchpad-update"
    target_dir = Path(install_dir).expanduser().resolve() if install_dir else default_install_directory()
    app_target = target_dir / app_name
    if _application_is_running(app_target):
        raise UpdateError("Close Rama Launchpad before applying the update.")
    try:
        with zipfile.ZipFile(package_path, "r") as archive:
            members = _safe_package_members(archive)
            _validate_package_platform(archive, members)
            required = {app_name, updater_name}
            missing = sorted(required.difference(members))
            if missing:
                raise UpdateError("Update package is missing required desktop files: " + ", ".join(missing))
            target_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=".rama-install-", dir=str(target_dir)) as work:
                staged_dir = Path(work)
                for name in required:
                    info = members[name]
                    staged_file = staged_dir / name
                    with archive.open(info, "r") as source, staged_file.open("wb") as destination:
                        shutil.copyfileobj(source, destination, length=1024 * 1024)
                        destination.flush()
                        os.fsync(destination.fileno())
                    if not staged_file.is_file() or staged_file.stat().st_size != info.file_size:
                        raise UpdateError(f"Could not unpack {name} from the verified package.")
                    if platform.system() != "Windows":
                        staged_file.chmod(0o755)
                app_existed = app_target.exists()
                app_backup = _replace_installed_file(staged_dir / app_name, app_target)
                updater_target = target_dir / updater_name
                updater_is_running = False
                if platform.system() == "Windows":
                    try:
                        updater_is_running = Path(sys.executable).resolve() == updater_target.resolve()
                    except OSError:
                        pass
                updater_backup = None
                try:
                    if not updater_is_running:
                        updater_backup = _replace_installed_file(staged_dir / updater_name, updater_target)
                except UpdateError:
                    # Keep the two installed executables coherent if updating the
                    # helper fails after the main application was already replaced.
                    try:
                        if app_backup and app_backup.is_file():
                            restore_temp = app_target.with_name(app_target.name + ".restore.tmp")
                            shutil.copy2(app_backup, restore_temp)
                            os.replace(restore_temp, app_target)
                        elif not app_existed:
                            app_target.unlink(missing_ok=True)
                    except OSError:
                        raise UpdateError(
                            "The updater helper could not be replaced and automatic rollback failed. "
                            "Restore the .previous application backup before launching."
                        ) from None
                    raise
    except UpdateError:
        raise
    except (OSError, zipfile.BadZipFile, RuntimeError):
        raise UpdateError("Update package could not be safely unpacked or installed.") from None
    return {
        "installed": True,
        "application_path": str(app_target),
        "updater_path": str(target_dir / updater_name),
        "application_backup": str(app_backup) if app_backup else None,
        "updater_backup": str(updater_backup) if updater_backup else None,
        "updater_updated": not updater_is_running,
        "updater_update_skipped": updater_is_running,
        "message": (
            "Rama Launchpad was installed. The running Windows updater helper was left untouched; "
            "the application itself is updated. Start Launchpad from its installation directory."
            if updater_is_running else
            "Rama Launchpad and its updater helper were installed. Start the application from its installation directory."
        ),
    }


def update_to_latest(repository: str, channel: str,
                     destination: str | Path | None = None, *,
                     install: bool = False,
                     install_dir: str | Path | None = None) -> dict:
    """Resolve, checksum-verify and stage a host-matched package; optionally apply it."""
    if install_dir is not None and not install:
        raise UpdateError("--install-dir can only be used together with --install.")
    asset_name = desktop_asset_name()
    release = _github_release(repository, channel)
    asset = release["assets"].get(asset_name)
    manifest_asset = release["assets"].get("SHA256SUMS.txt")
    if not asset:
        raise UpdateError(f"Release {release['tag']} does not contain {asset_name}.")
    if not manifest_asset:
        raise UpdateError(f"Release {release['tag']} does not publish SHA256SUMS.txt.")
    manifest = fetch_checksum_manifest(manifest_asset["url"])
    expected = read_checksum_manifest(manifest, asset_name)
    target = Path(destination).expanduser() if destination else default_update_destination(asset_name)
    result = stage_verified_asset(asset["url"], expected, target)
    install_result = install_verified_package(target, expected, install_dir) if install else None
    return {
        **result,
        **(install_result or {}),
        "tag": release["tag"],
        "release_name": release["name"],
        "published_at": release["published_at"],
        "release_url": release["html_url"],
        "asset_name": asset_name,
        "channel": channel,
        "installed": bool(install_result),
        "next_step": (
            "Launch Rama Launchpad from the installation directory."
            if install_result else
            "Review the staged package, close Launchpad, then run update --install or the included installer."
        ),
    }

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rama-launchpad-update",
                                     description="Verify and stage a Rama Launchpad release asset.")
    sub = parser.add_subparsers(dest="command", required=True)
    verify = sub.add_parser("verify", help="verify an already downloaded package")
    verify.add_argument("--path", required=True)
    verify.add_argument("--sha256", required=True)
    stage = sub.add_parser("stage", help="download, verify and stage a release package")
    stage.add_argument("--url", required=True)
    stage.add_argument("--sha256")
    stage.add_argument("--manifest-url", help="HTTPS URL of the release SHA256SUMS.txt")
    stage.add_argument("--asset-name", help="exact filename as listed in the checksum manifest")
    stage.add_argument("--destination", required=True)
    update = sub.add_parser("update", help="automatically find, verify and stage the latest matching desktop package")
    update.add_argument("--repository", default="caes-ran-northiam-1000/rama_ai_platform")
    update.add_argument("--channel", choices=("stable", "beta"), default="stable")
    update.add_argument("--destination", help="optional staging file path; defaults to the user's Rama updates directory")
    update.add_argument("--install", action="store_true",
                        help="apply the verified package after download; close Rama Launchpad first")
    update.add_argument("--install-dir", help="optional per-user installation directory")
    install_cmd = sub.add_parser("install", help="apply an already downloaded package after SHA-256 verification")
    install_cmd.add_argument("--path", required=True, help="path to the verified release ZIP")
    install_cmd.add_argument("--sha256", required=True, help="published 64-character SHA-256 digest")
    install_cmd.add_argument("--install-dir", help="optional per-user installation directory")
    args = parser.parse_args(argv)
    try:
        if args.command == "verify":
            result = {"verified": verify_asset(args.path, args.sha256),
                      "path": str(Path(args.path).resolve())}
            if not result["verified"]:
                raise UpdateError("File checksum does not match the expected SHA-256.")
        elif args.command == "stage":
            if bool(args.sha256) == bool(args.manifest_url):
                raise UpdateError("Provide exactly one of --sha256 or --manifest-url.")
            if args.manifest_url:
                if not args.asset_name:
                    raise UpdateError("--asset-name is required with --manifest-url.")
                manifest = fetch_checksum_manifest(args.manifest_url)
                expected = read_checksum_manifest(manifest, args.asset_name)
            else:
                expected = args.sha256
            result = stage_verified_asset(args.url, expected, args.destination)
        elif args.command == "install":
            result = install_verified_package(args.path, args.sha256, args.install_dir)
        else:
            result = update_to_latest(
                args.repository, args.channel, args.destination,
                install=args.install, install_dir=args.install_dir,
            )
        print(json.dumps(result, indent=2))
        return 0
    except (UpdateError, OSError) as exc:
        parser.exit(1, f"update failed: {exc}\n")
