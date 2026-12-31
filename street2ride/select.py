"""Choose the photos to ride along: forward views, close to the route, taken in one go."""
from collections import defaultdict
import math
import re

from .geo import MAX_GAP, MIN_GAP, STEP, headings, offset, validate

SIDE, TURN = 8, 25          # metres from the route, degrees from its heading
MAX_PHOTOS, MIN_PHOTOS = 60, 6
MIN_METRES = 20
PAUSE = 20000               # ms. A longer stop usually means a different drive.


def runs(images, points, *, side=SIDE, turn=TURN):
    """Forward passes of one camera, as lists of (route metres, image)."""
    grid = defaultdict(list)
    origin, heading = points[0], headings(points)
    local = [offset(origin, p) for p in points]
    for i, (x, y) in enumerate(local):
        grid[int(x//25), int(y//25)].append(i)
    passes = defaultdict(list)
    for image in images:
        if not image['flat'] or not re.fullmatch(r'[\w.-]+', image['author'] or ''):
            continue
        x, y = offset(origin, image)
        cell = int(x//25), int(y//25)
        for i in {i for a in (-1, 0, 1) for b in (-1, 0, 1) for i in grid.get((cell[0]+a, cell[1]+b), ())}:
            angle = math.radians(heading[i])
            dx, dy = x-local[i][0], y-local[i][1]
            along = dx*math.sin(angle)+dy*math.cos(angle)
            aside = abs(dx*math.cos(angle)-dy*math.sin(angle))
            off = abs((heading[i]-image['angle']+180) % 360-180)
            if abs(along) <= STEP/2+.01 and aside <= side and off <= turn:
                # A route can use one road twice. Keep both places.
                passes[image['sequence'], image['author']].append((i*STEP+along, image))
    found = []
    for group in passes.values():
        tracks = []
        for metres, image in sorted(group, key=lambda row: (row[1]['at'], row[0])):
            for track in tracks:
                last, before = track[-1]
                gap = math.hypot(*offset(before, image))
                if (0 < image['at']-before['at'] <= PAUSE and 0 < metres-last <= 2*MAX_GAP
                        and abs(metres-last-gap) <= 3 and MIN_GAP <= gap <= MAX_GAP):
                    track.append((metres, image))
                    break
            else:
                # A photo taken while waiting at a light repeats the last place.
                if not any(track[-1][1]['at'] < image['at'] <= track[-1][1]['at']+PAUSE
                           and abs(metres-track[-1][0]) < MIN_GAP for track in tracks):
                    tracks.append([(metres, image)])
        found += [t for t in tracks if long_enough(t)]
    return found


def long_enough(run):
    return len(run) >= MIN_PHOTOS and run[-1][0]-run[0][0] >= MIN_METRES


def choose(found):
    """Longest runs first. A later run only fills what is still missing."""
    def longest(run):
        return run[0][0]-run[-1][0]

    taken, chosen = [], []
    queue = sorted(found, key=longest)
    while queue:
        run = queue.pop(0)
        pieces, piece = [], []
        for metres, image in run:
            if any(a < metres < b for a, b in taken):
                pieces.append(piece)
                piece = []
            else:
                piece.append((metres, image))
        pieces.append(piece)
        if len(pieces) == 1:
            chosen.append(run)
            taken.append((run[0][0], run[-1][0]))
        else:
            queue = sorted(queue+[p for p in pieces if long_enough(p)], key=longest)
    return sorted(chosen, key=lambda r: r[0][0])


def cut(run, limit=MAX_PHOTOS):
    """Split evenly. Neighbouring clips share one photo and therefore one frame."""
    count = math.ceil((len(run)-1)/(limit-1))
    edges = [round(i*(len(run)-1)/count) for i in range(count+1)]
    return [run[a:b+1] for a, b in zip(edges, edges[1:])]


def manifest(part, centre=None, bottom=None):
    clip = dict(author=part[0][1]['author'],
                frames=[dict(id=i['id'], lat=i['lat'], lon=i['lon'], r=round(m, 2)) for m, i in part])
    if centre is not None:
        clip['centre'] = [round(float(v), 1) for v in centre]
    if bottom is not None:
        clip['bottom'] = bottom
    validate(clip)
    return clip


def key_of(clip):
    return f"{round(clip['frames'][0]['r']):07d}"


def metres_of(clips):
    return sum(c['frames'][-1]['r']-c['frames'][0]['r'] for c in clips)
