"""Search and download Mapillary photos. The token travels in a header and is never printed."""
from concurrent.futures import ThreadPoolExecutor
import re
import time
from urllib.parse import urlsplit

import requests

from .geo import STEP

API = 'https://graph.mapillary.com/'
FIELDS = 'id,geometry,compass_angle,captured_at,creator,sequence,camera_type'
AGENT = {'User-Agent': 'street2ride'}


def boxes(points, first, last):
    """Search areas of about a hundred metres along the route."""
    for i in range(int(first)//STEP, min(len(points)-1, int(last)//STEP), 20):
        part = points[i:i+21]
        lats, lons = [p['lat'] for p in part], [p['lon'] for p in part]
        if max(lons)-min(lons) < 180:       # Skip the one box that straddles the date line.
            yield (min(lons)-.00012, min(lats)-.0001, max(lons)+.00012, max(lats)+.0001)


def ask(path, token, **params):
    response = requests.get(API+path, params=params, timeout=30, allow_redirects=False,
                            headers=dict(AGENT, Authorization='OAuth '+token))
    if response.status_code != 200:
        raise RuntimeError(f'Mapillary request failed ({response.status_code})')
    return response.json()


def record(image):
    try:
        ident, (lon, lat) = str(image['id']), image['geometry']['coordinates'][:2]
        if not re.fullmatch(r'[0-9]{1,24}', ident):
            return None
        return dict(id=ident, lat=float(lat), lon=float(lon), angle=float(image['compass_angle']),
                    at=int(image['captured_at']), author=image['creator']['username'],
                    sequence=image['sequence'], flat=image.get('camera_type') == 'perspective')
    except (KeyError, TypeError, ValueError):
        return None


def search(points, token, first=0, last=float('inf'), *, wait=3):
    """Photos along the route, and the number of areas that could not be searched."""
    def fetch(area):
        for attempt in range(4):
            try:
                return ask('images', token, fields=FIELDS, limit=500, bbox=','.join(map(str, area)))['data']
            except (requests.RequestException, RuntimeError, KeyError, ValueError):
                time.sleep(wait*(attempt+1))
        return None

    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(fetch, boxes(points, first, min(last, len(points)*STEP))))
    images = {}
    for image in (record(i) for found in results if found for i in found):
        if image:
            images[image['id']] = image
    return list(images.values()), sum(r is None for r in results)


def download(folder, ident, url):
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or not (parsed.hostname or '').endswith(('.fbcdn.net', '.mapillary.com')):
        raise ValueError('Unexpected image host')
    response = requests.get(url, headers=AGENT, timeout=30, allow_redirects=False)
    if response.status_code != 200 or not response.content.startswith(b'\xff\xd8'):
        raise RuntimeError('Photo unavailable')
    part = folder/(ident+'.part')
    part.write_bytes(response.content)
    part.replace(folder/(ident+'.jpg'))


def fetch(ids, folder, token):
    """Download the photos that are not on disk yet."""
    folder.mkdir(parents=True, exist_ok=True)
    missing = [i for i in dict.fromkeys(ids) if not (folder/(i+'.jpg')).is_file()]
    for k in range(0, len(missing), 50):
        batch = missing[k:k+50]
        found = ask('', token, ids=','.join(batch), fields='id,thumb_1024_url')
        with ThreadPoolExecutor(6) as pool:
            list(pool.map(lambda i: download(folder, i, found[i]['thumb_1024_url']), batch))
    return len(missing)
