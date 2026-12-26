#!/usr/bin/env python3
"""Acquire, verify, or extract an immutable gzip snapshot archive."""
import argparse
import os
import gzip
import hashlib
import importlib.util
from pathlib import Path
import shutil
import tarfile
import tempfile

ROOT = Path(os.environ.get("CODEX_ARCHIVE_ROOT", Path(__file__).resolve().parent))
spec = importlib.util.spec_from_file_location('snapshot', ROOT / 'codex/scripts/frozen_snapshot.py')
snapshot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(snapshot)


def extract(archive, destination):
    checksum = archive.with_name(archive.name + '.sha256')
    expected = checksum.read_text().split()[0]
    with archive.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
            raise RuntimeError('Archive checksum mismatch')
    with tarfile.open(archive, 'r:gz') as bundle:
        for member in bundle.getmembers():
            path = Path(member.name)
            if path.is_absolute() or '..' in path.parts or not (member.isfile() or member.isdir()):
                raise RuntimeError('Unsafe archive member')
        bundle.extractall(destination, filter='data')
    snapshot.verify(destination)


def pack(source, archive):
    snapshot.verify(source)
    if archive.exists() or archive.with_name(archive.name + '.sha256').exists():
        raise RuntimeError('Refusing to overwrite an existing archive')
    archive.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=archive.parent) as temp:
        output = Path(temp) / archive.name
        with output.open('wb') as raw, gzip.GzipFile(fileobj=raw, mode='wb', mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode='w|') as bundle:
                for path in sorted(source.rglob('*')):
                    info = bundle.gettarinfo(str(path), arcname=path.relative_to(source).as_posix())
                    info.uid = info.gid = info.mtime = 0
                    info.uname = info.gname = ''
                    if path.is_file():
                        with path.open('rb') as data:
                            bundle.addfile(info, data)
                    else:
                        bundle.addfile(info)
        output.replace(archive)
    with archive.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    archive.with_name(archive.name + '.sha256').write_text(f'{digest}  {archive.name}\n')
    archive.with_name(archive.name.removesuffix('.tar.gz') + '.manifest.json').write_bytes((source / 'manifest.json').read_bytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--create')
    parser.add_argument('--verify', action='store_true')
    parser.add_argument('--snapshot', type=Path)
    parser.add_argument('--extract', type=Path)
    args = parser.parse_args()
    archive = args.snapshot or ROOT / 'resources/frozen' / ((args.create or '2026-12-17') + '.tar.gz')
    if args.create:
        if args.extract or args.verify:
            parser.error('--create cannot be combined with --extract or --verify')
        if archive.exists():
            parser.error('Refusing to overwrite an existing archive')
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'snapshot'
            snapshot.main([str(ROOT / 'codex'), '--create', args.create, '--snapshot', str(source)])
            pack(source, archive)
    elif args.extract:
        if args.extract.exists():
            parser.error('Extraction destination must not exist')
        with tempfile.TemporaryDirectory() as temp:
            staged = Path(temp) / 'snapshot'
            extract(archive, staged)
            shutil.copytree(staged, args.extract)
    else:
        with tempfile.TemporaryDirectory() as temp:
            extract(archive, Path(temp) / 'snapshot')


if __name__ == '__main__':
    main()
