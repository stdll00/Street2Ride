"""Collect finished clips with their credits, a distance index and a web player."""
import hashlib
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from importlib.resources import files
from functools import partial

from .geo import validate
from .render import LICENSE

PLAYER = 'index.html'


def export(clips, library, rejected=frozenset()):
    """The index changes last, in one step, so a player never sees half a library."""
    entries = []
    for folder in sorted(clips.glob('[0-9]*/')):
        if folder.name in rejected or not (folder/'ride.mp4').is_file():
            continue
        clip = json.loads((folder/'ride.json').read_text(encoding='utf-8'))
        validate(clip)
        if clip['license'] != LICENSE:
            raise ValueError(f'Unexpected license: {folder.name}')
        movie = (folder/'ride.mp4').read_bytes()
        entries.append((movie, dict(
            key=folder.name, author=clip['author'], license=LICENSE, size=len(movie),
            sha256=hashlib.sha256(movie).hexdigest(), mps=clip['mps'],
            # Metres along the route, metres in the video, and the source photo.
            track=[[p['r'], p['m'], p['id']] for p in clip['frames']])))
    library.mkdir(parents=True, exist_ok=True)
    for movie, entry in entries:
        write(library/(entry['key']+'.mp4'), movie)
    write(library/PLAYER, files(__package__).joinpath('player.html').read_bytes())
    index = dict(clips=[entry for _, entry in entries])
    write(library/'clips.json', json.dumps(index, ensure_ascii=False, separators=(',', ':')).encode())
    # Only remove clips that an earlier export wrote here.
    for old in library.glob('[0-9]'*7+'.mp4'):
        if old.stem not in {entry['key'] for _, entry in entries}:
            old.unlink()
    return index


def write(path, data):
    if path.is_file() and path.read_bytes() == data:
        return
    part = path.with_name(path.name+'.part')
    part.write_bytes(data)
    part.replace(path)


def serve(library, port):
    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

    return ThreadingHTTPServer(('127.0.0.1', port), partial(Quiet, directory=library))
