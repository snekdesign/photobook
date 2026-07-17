import collections
import concurrent.futures
import datetime
import hashlib
import itertools
import json
import os
import pathlib
import re
import subprocess
import time

import typer

_MAX_WORKERS = os.cpu_count() or 1

app = typer.Typer(help='Manage photobooks.')


@app.command()
def dedupe(path: list[pathlib.Path]):
    """Deduplicate the photos."""
    def fn(p: pathlib.Path):
        with p.open('rb') as f:
            n = os.path.getsize(f.fileno())
            h = hashlib.file_digest(f, 'sha256').digest()
            g[n, h].append(p)

    g = collections.defaultdict[tuple[int, bytes], list[pathlib.Path]](list)
    with concurrent.futures.ThreadPoolExecutor(_MAX_WORKERS) as executor:
        futures = [executor.submit(fn, p) for d in path for p in d.rglob('*.*')]
    try:
        for _, *v in g.values():
            for p in v:
                p.unlink()
    finally:
        _collect_and_raise(futures)


@app.command()
def rename(path: list[pathlib.Path]):
    """Rename the photos."""
    def fn(p: pathlib.Path):
        with subprocess.Popen(
            [
                'ffprobe',
                '-v', 'error',
                '-show_entries', 'format_tags=creation_time',
                '-of', 'json',
                p,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as proc:
            if stdout := proc.stdout:
                obj = json.load(stdout)
            else:
                assert False
        match obj:
            case {"format": {"tags": {"creation_time": creation_time}}}:
                utc = datetime.datetime.fromisoformat(creation_time)
                stem = utc.astimezone().strftime(fmt)
            case _:
                with p.open('rb') as f:
                    if matches := colon_sep.findall(f.read(65536)):
                        maybe_created: bytes = min(matches)
                        stem = maybe_created.replace(b':', b'-').decode('ascii')
                    else:
                        utc = os.path.getmtime(f.fileno())
                        stem = time.strftime(fmt, time.localtime(utc))
        ext = p.suffix.lower()
        g[stem, ext].append(p)

    fmt = '%Y-%m-%d %H-%M-%S'
    g = collections.defaultdict[tuple[str, str], list[pathlib.Path]](list)
    segments = [
        br'20\d{2}',
        br'(?:(?:0[1-9]|1[0-2])',
        br'(?:0[1-9]|[12]\d)|(?:0[13-9]|1[0-2])',
        br'30|(?:0[13578]|1[02])',
        br'31) (?:[01]\d|2[0-3])(?:',
        br'[0-5]\d){2}',
    ]
    colon_sep = re.compile(b':'.join(segments))
    dash_sep = re.compile(b'-'.join(segments).decode('ascii'))
    with concurrent.futures.ThreadPoolExecutor(_MAX_WORKERS) as executor:
        futures = [
            executor.submit(fn, p)
            for d in path
            for p in d.rglob('*.*')
            if not dash_sep.match(p.name)
        ]
    try:
        for (stem, ext), v in g.items():
            suffixes = itertools.count(2)
            it = iter(v)
            p = next(it)
            try:
                p.rename(p.with_name(f'{stem}{ext}'))
            except FileExistsError:
                it = iter(v)
            for p in it:
                for i in suffixes:
                    try:
                        p.rename(p.with_name(f'{stem} ({i}){ext}'))
                    except FileExistsError:
                        pass
                    else:
                        break
    finally:
        _collect_and_raise(futures)


@app.command()
def validate(path: list[pathlib.Path]):
    """Validate the integrity of photos."""
    def fn(p: pathlib.Path):
        subprocess.check_output(
            [
                'ffmpeg',
                '-hide_banner',
                '-v', 'error',
                '-xerror',
                '-i', p,
                *(() if p.suffix == '.heic' else ('-c', 'copy')),
                '-f', 'null',
                os.devnull,
            ],
            stdin=subprocess.DEVNULL,
            stderr=subprocess.STDOUT,
        )

    with concurrent.futures.ThreadPoolExecutor(_MAX_WORKERS) as executor:
        futures = [
            executor.submit(fn, p)
            for d in path
            for p in d.rglob('*.*')
            # https://github.com/python-pillow/Pillow/issues/6482
            if p.suffix != '.arw'
        ]
    _collect_and_raise(futures)


def _collect_and_raise(futures: list[concurrent.futures.Future[None]]):
    excs = list[BaseException]()
    for fut in futures:
        try:
            if e := fut.exception():
                excs.append(e)
        except BaseException as e:
            excs.append(e)
    if excs:
        raise BaseExceptionGroup('', excs)


if __name__ == '__main__':
    app()
