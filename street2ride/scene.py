"""Export a clip as photos and motion, so a browser can draw every frame itself (experimental).

The video pipeline works out a camera, a coarse flow field for each gap between
photos and a small correction for each frame. Only the last step, projecting two
photos and dissolving them, has to run while riding. A graphics chip does that
easily at any speed, without video frames that are too few when riding slowly.

    python -m street2ride.scene clip.json photos/ out/
"""
import gzip
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import cv2 as cv
import numpy as np

from . import camera, steady
from .geo import validate
from .render import HEIGHT, LICENSE, WIDTH, project, segments, texture_gain

FIELD = (80, 45)


def packed(field, scale):
    """Signed bytes at a quarter of the flow grid. The fields are smooth, so little is lost."""
    small = cv.resize(field, FIELD, interpolation=cv.INTER_AREA)
    return np.int8(np.clip(np.rint(small/scale*127), -127, 127))


def export(clip, photos, out):
    distances = validate(clip)
    images, (centre, shifts, bottom), ticks, prepare = segments(clip, photos)
    zoom, horizon = camera.framing(centre, shifts, bottom)
    gaps = [prepare(i) for i in range(len(images)-1)]
    # Half the change of velocity at each shared photo, as in Segment.connect.
    joins = [np.zeros_like(gaps[0].start)]
    joins += [(b.start-a.end)*.5 for a, b in zip(gaps, gaps[1:])]+[np.zeros_like(joins[0])]
    for a, b in zip(gaps, gaps[1:]):
        a.connect(b)
    flow = max(1e-3, *(float(abs(g.flow).max()) for g in gaps))
    join = max(1e-3, *(float(abs(j).max()) for j in joins))
    texture = []
    for gap in gaps:
        left, right, mix = gap.layers(.5, gap.incoming, gap.outgoing)
        gain, _ = texture_gain(left, right, np.maximum(mix, .01))
        texture.append(np.uint8(np.clip(cv.resize(gain, FIELD, interpolation=cv.INTER_AREA)*255/.36, 0, 255)))
    with TemporaryDirectory() as tmp:
        project(clip, photos, Path(tmp)/'raw.mp4')
        transforms, adjustments = steady.plan(Path(tmp)/'raw.mp4', ticks[-1]+1)
    # Store the inverse, from the steady picture back to the drawn one, in grid pixels.
    inverse = [cv.invertAffineTransform(m) for m in transforms]
    frames = np.float32([[*m.ravel(), *a] for m, a in zip(inverse, adjustments)])
    out.mkdir(parents=True, exist_ok=True)
    data = b''.join([frames.tobytes(), *(packed(g.flow, flow).tobytes() for g in gaps),
                     *(packed(j, join).tobytes() for j in joins), *(t.tobytes() for t in texture)])
    (out/'scene.bin.gz').write_bytes(gzip.compress(data, 9, mtime=0))
    for p, image in zip(clip['frames'], images):
        cv.imwrite(str(out/(p['id']+'.webp')), image, [cv.IMWRITE_WEBP_QUALITY, 82])
    scene = dict(author=clip['author'], license=LICENSE, size=[WIDTH, HEIGHT], field=FIELD, frames=len(frames),
                 ticks=ticks, zoom=zoom, horizon=horizon, bottom=bottom, flow=flow, join=join, texture=.36,
                 centres=(centre+shifts).round(3).tolist(), metres=np.round(distances, 3).tolist(),
                 track=[[p['r'], round(m, 3), p['id']] for p, m in zip(clip['frames'], distances)])
    (out/'scene.json').write_text(json.dumps(scene, separators=(',', ':')), encoding='utf-8')


if __name__ == '__main__':
    cv.setNumThreads(2)
    export(json.loads(Path(sys.argv[1]).read_text(encoding='utf-8')), Path(sys.argv[2]), Path(sys.argv[3]))
