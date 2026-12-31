"""Routes and distances. Positions are WGS84 latitude and longitude."""
import math
import re
import xml.etree.ElementTree as ElementTree

METRES_PER_DEGREE = 111195
STEP = 5            # metres between route points
MIN_GAP, MAX_GAP = .45, 6       # metres between neighbouring photos


def offset(a, b):
    """Local east and north metres for a short leg, including a date-line crossing."""
    scale = math.cos(math.radians((a['lat']+b['lat'])/2))
    return (math.remainder(b['lon']-a['lon'], 360)*METRES_PER_DEGREE*scale,
            (b['lat']-a['lat'])*METRES_PER_DEGREE)


def resample(points, step=STEP):
    """Evenly spaced points along a line."""
    out, left = [dict(points[0])], step
    for a, b in zip(points, points[1:]):
        length = math.hypot(*offset(a, b))
        turn = math.remainder(b['lon']-a['lon'], 360)
        at = left
        while at <= length:
            f = at/length
            out.append(dict(lat=a['lat']+f*(b['lat']-a['lat']), lon=math.remainder(a['lon']+f*turn, 360)))
            at += step
        left = at-length
    return out


def read_gpx(path):
    """Route points every five metres, from the tracks or else the routes of a GPX file."""
    root = ElementTree.parse(path).getroot()
    for tag in ('trkpt', 'rtept'):
        points = []
        for node in root.iter():
            if node.tag.rsplit('}', 1)[-1] != tag:
                continue
            p = dict(lat=float(node.get('lat')), lon=float(node.get('lon')))
            if not (-85 <= p['lat'] <= 85 and -180 <= p['lon'] <= 180):
                raise ValueError('A route point lies outside the map')
            if not points or p != points[-1]:
                points.append(p)
        if len(points) > 1:
            route = resample(points)
            if len(route) > 1:
                return route
    raise ValueError('No track or route in this GPX file')


def headings(points):
    """Compass degrees at every route point."""
    out = []
    for i in range(len(points)):
        x, y = offset(points[max(0, i-1)], points[min(len(points)-1, i+1)])
        out.append(math.degrees(math.atan2(x, y)) % 360)
    return out


def timeline(frames):
    """Metres from the first photo, measured along the photos."""
    out = [0.]
    for a, b in zip(frames, frames[1:]):
        gap = math.hypot(*offset(a, b))
        if not MIN_GAP <= gap <= MAX_GAP:
            raise ValueError('Missing coverage or duplicate location')
        out.append(out[-1]+gap)
    return out


def validate(clip):
    """Check a clip read from disk. Its photo ids and author end up in paths and links."""
    if not re.fullmatch(r'[\w.-]+', clip['author']) or clip['author'] in ('.', '..'):
        raise ValueError('Invalid attribution')
    ids = [p['id'] for p in clip['frames']]
    if len(ids) < 2 or len(set(ids)) != len(ids) or not all(re.fullmatch(r'[0-9]{1,24}', i) for i in ids):
        raise ValueError('Invalid photo list')
    return timeline(clip['frames'])
