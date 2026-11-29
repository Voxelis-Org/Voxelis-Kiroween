"""Fetch the PlayCanvas engine that the 3D viewer in app/viewer/ runs on, and its camera controls.

The engine's build is 2.9 MB, over our 1 MB limit for git, so it never goes in the repo. This
downloads the pinned release from the npm registry, takes its ES module build, its camera controls
script and its licence out of the package, checks each against its pinned sha256 and writes them
to app/viewer/vendor/, which git ignores. A file already there with the right sha256 is kept, so
running it again downloads nothing. A wrong sha256 writes nothing and exits with 1.

The camera controls, the package's scripts/esm/camera-controls.mjs, import the engine by its npm
name, 'playcanvas'. A browser resolves a bare name like that only through an import map, and the
viewer's Content-Security-Policy blocks the inline script an import map needs. So the fetch points
that one import at the engine file beside it, ./playcanvas.min.mjs, as it writes the script, and
checks what it writes against a second pinned sha256. Nothing else in the script changes.

Engine 2.24.3 reads the bundled .sog that splat-transform 3.8.0 writes (SOG version 2, read
since 2.11.0), with the fixes 2.11.1 to 2.11.7 made for it and the anti-aliasing flag that
2.24.0 reads from each file. The engine and its scripts are MIT, (c) PlayCanvas Ltd, so its
LICENSE is served beside them.

Standard library only, so it also runs where only python3.11 is installed:

    uv run python scripts/fetch_viewer_engine.py [--into FOLDER]
"""

from __future__ import annotations

import argparse
import hashlib
import io
import ssl
import sys
import tarfile
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

ENGINE_VERSION = "2.24.3"
PACKAGE_URL = f"https://registry.npmjs.org/playcanvas/-/playcanvas-{ENGINE_VERSION}.tgz"

# Each file the viewer needs: its path inside the npm package, the name it's written under and
# the pinned sha256 of the package's copy.
FILES = (
    ("package/build/playcanvas.min.mjs", "playcanvas.min.mjs",
     "00138d62a7c7be1b02e1788bfe97000c56374c27a258d6a546f2d1ba195b1015"),
    ("package/scripts/esm/camera-controls.mjs", "camera-controls.mjs",
     "dd343278effa8613fe572fbb3170cb8ec7883f18afe42eaf571c4bb9e2dbe2b5"),
    ("package/LICENSE", "PLAYCANVAS-LICENSE.txt",
     "42fa51ddd556be151a29f381fb97ee975825dcc454e805ea3ea9c079cca04d34"),
)

# The camera controls' import of the engine, as the package has it and as it's written.
ENGINE_IMPORT = b"} from 'playcanvas';"
VENDOR_IMPORT = b"} from './playcanvas.min.mjs';"
# The files whose import is pointed at the engine file, by the name each is written under, with
# the pinned sha256 of what's written.
REPOINTED = {
    "camera-controls.mjs": "5a04111d005c2f8bfe682b1bb02c3194cfa13fa8ed19480ac57f1f99f5dce951",
}

DEFAULT_FOLDER = REPO_ROOT / "app" / "viewer" / "vendor"
# How long the download may stall before it fails, in seconds.
TIMEOUT_SECONDS = 120
# The system CA bundles of macOS, Debian and Ubuntu, and Amazon Linux (CloudShell).
SYSTEM_CA_BUNDLES = ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt",
                     "/etc/pki/tls/certs/ca-bundle.crt")


class FetchError(Exception):
    """A download that failed or a file whose sha256 isn't the pinned one."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def written_digest(name: str, digest: str) -> str:
    """The pinned sha256 of the file written under name, whose package copy has digest."""
    return REPOINTED.get(name, digest)


def is_current(folder: Path) -> bool:
    """Whether every file is already in folder as it's written, with its pinned sha256."""
    return all((folder / name).is_file()
               and sha256((folder / name).read_bytes()) == written_digest(name, digest)
               for _, name, digest in FILES)


def tls_context() -> ssl.SSLContext:
    """A verifying TLS context. python.org's macOS Python ships with no CA certificates until its
    Install Certificates step has run, so when the default context holds none, it loads the
    system's own bundle."""
    context = ssl.create_default_context()
    if context.cert_store_stats()["x509_ca"] == 0:
        for bundle in SYSTEM_CA_BUNDLES:
            if Path(bundle).is_file():
                context.load_verify_locations(cafile=bundle)
                break
    return context


def download(url: str) -> bytes:
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS, context=tls_context()) as answer:
            return answer.read()
    except OSError as error:
        raise FetchError(f"Couldn't download {url}: {error}") from error


def repoint(name: str, data: bytes) -> bytes:
    """The script with its one import of 'playcanvas' pointed at the engine file beside it,
    checked against the pinned sha256 of what's written."""
    count = data.count(ENGINE_IMPORT)
    if count != 1:
        raise FetchError(f"{name} has {count} imports of 'playcanvas', not 1. Nothing was written.")
    written = data.replace(ENGINE_IMPORT, VENDOR_IMPORT)
    actual, digest = sha256(written), REPOINTED[name]
    if actual != digest:
        raise FetchError(f"{name} as written has sha256 {actual}, not the pinned {digest}. "
                         "Nothing was written.")
    return written


def unpack(package: bytes) -> dict[str, bytes]:
    """The pinned files from the package, as they're written, by the name each is written under,
    each checked against its sha256."""
    wanted = {member: (name, digest) for member, name, digest in FILES}
    found: dict[str, bytes] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(package), mode="r:gz") as archive:
            for member in archive:
                if member.name in wanted and member.isfile():
                    handle = archive.extractfile(member)
                    if handle is not None:
                        found[member.name] = handle.read()
    except (tarfile.TarError, OSError) as error:
        raise FetchError(f"The package from {PACKAGE_URL} isn't a readable .tgz: {error}") from error
    files: dict[str, bytes] = {}
    for member, (name, digest) in wanted.items():
        if member not in found:
            raise FetchError(f"The package has no {member}.")
        actual = sha256(found[member])
        if actual != digest:
            raise FetchError(f"{member} has sha256 {actual}, not the pinned {digest}. Nothing was written.")
        files[name] = repoint(name, found[member]) if name in REPOINTED else found[member]
    return files


def write(folder: Path, files: dict[str, bytes]) -> None:
    """Write each file whole: a partial one never sits under its real name."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        partial = folder / f"{name}.partial"
        partial.write_bytes(data)
        partial.replace(folder / name)


def fetch(folder: Path, url: str | None = None) -> bool:
    """Make sure folder holds the pinned engine files, from url or else the pinned package.
    Returns True when it downloaded them, False when they were already there."""
    if is_current(folder):
        return False
    write(folder, unpack(download(url or PACKAGE_URL)))
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--into", type=Path, default=DEFAULT_FOLDER,
                        help="the folder to write to (default: app/viewer/vendor/)")
    args = parser.parse_args(argv)
    try:
        fetched = fetch(args.into)
    except FetchError as error:
        print(f"fetch_viewer_engine: {error}", file=sys.stderr)
        return 1
    state = "fetched" if fetched else "already there"
    print(f"PlayCanvas engine {ENGINE_VERSION} and its camera controls: {state}, in {args.into}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
