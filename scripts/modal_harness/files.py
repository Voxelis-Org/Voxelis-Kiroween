"""Select and transfer Modal job files while keeping partial downloads off their final paths."""

from __future__ import annotations

import tempfile
from collections.abc import Iterable, Iterator
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from splatpipe.errors import PipelineError

if TYPE_CHECKING:
    import modal
    from modal.volume import FileEntry


def upload_files(folder: Path, *, resume: bool) -> Iterator[Path]:
    """Yield regular files relative to the local job folder, without traversing links."""
    for name in (("input", "work", "out") if resume else ("input",)):
        root = folder / name
        if not root.is_symlink():
            for path in sorted(root.rglob("*")):
                if not path.is_symlink() and path.is_file():
                    yield path.relative_to(folder)


def result_path(job_id: str, remote_path: str, size: int, *, with_work: bool,
                metadata_limit: int) -> PurePosixPath | None:
    """Return the job-relative path for an output or selected work file."""
    path = PurePosixPath(remote_path.lstrip("/"))
    if len(path.parts) < 3 or path.parts[0] != job_id or ".." in path.parts:
        return None
    relative = path.relative_to(job_id)
    section = relative.parts[0]
    if section == "out" or (section == "work" and (
        with_work or (relative.suffix.lower() == ".json" and size <= metadata_limit)
    )):
        return relative
    return None


def _entries(volume: modal.Volume, job_id: str) -> Iterable[FileEntry]:
    from modal.exception import NotFoundError

    try:
        yield from volume.iterdir(f"/{job_id}", recursive=True)
    except (FileNotFoundError, NotFoundError):
        return


def upload(volume: modal.Volume, folder: Path, job_id: str, *, resume: bool) -> None:
    # Once a job exists remotely, its checkpoint owns work/ and out/.
    existing = {entry.path.lstrip("/") for entry in _entries(volume, job_id)} if resume else set()
    local_files = upload_files(folder, resume=resume and not existing)
    candidates = ((path, f"{job_id}/{path.as_posix()}") for path in local_files)
    pending = [(path, remote) for path, remote in candidates if remote not in existing]
    if pending:
        with volume.batch_upload() as batch:
            for path, remote in pending:
                batch.put_file(folder / path, f"/{remote}")


def _download_file(volume: modal.Volume, remote: str, folder: Path, relative: PurePosixPath) -> Path:
    target = folder.joinpath(*relative.parts)
    for path in (target, *target.parents):
        if path == folder:
            break
        if path.is_symlink():
            raise PipelineError(f"Can't download {relative} because {path} is a symbolic link.")
    target.parent.mkdir(parents=True, exist_ok=True)
    file = tempfile.NamedTemporaryFile(dir=target.parent, delete=False)
    partial = Path(file.name)
    try:
        with file:
            for block in volume.read_file(remote):
                file.write(block)
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)
    return target


def download(volume: modal.Volume, folder: Path, job_id: str, *, with_work: bool,
             metadata_limit: int) -> dict[PurePosixPath, Path]:
    from modal.volume import FileEntryType

    downloaded = {}
    for entry in _entries(volume, job_id):
        if entry.type != FileEntryType.FILE:
            continue
        relative = result_path(job_id, entry.path, entry.size, with_work=with_work,
                               metadata_limit=metadata_limit)
        if relative is not None:
            downloaded[relative] = _download_file(volume, entry.path, folder, relative)
    return downloaded
