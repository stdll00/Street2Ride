"""Render one clip at a constant four metres per second.

Each pair of photos is projected onto a simple street: pavement, walls and a far
field. Optical flow removes what that geometry misses, and both photos then move
along one path while the first dissolves into the second.
"""
from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import Callable, Optional

import cv2 as cv
import numpy as np

from . import camera, steady
from .geo import validate

FPS, MPS = 30, 4
WIDTH, HEIGHT = 640, 360
GRID = (320, 180)
FOCUS = 300
REF = .55
LICENSE = 'CC BY-SA 4.0'


def smooth(value):
    u = np.clip(value, 0, 1)
    return u*u*(3-2*u)


def remap(image, u, v=None):
    return cv.remap(image, u, v, cv.INTER_LINEAR, borderMode=cv.BORDER_REPLICATE)


def read_photo(path, width=WIDTH, height=HEIGHT):
    raw = subprocess.check_output([
        'ffmpeg', '-v', 'error', '-threads', '1', '-filter_threads', '2', '-i', str(path),
        '-vf', f'scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}',
        '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-threads', '1', '-'])
    return np.frombuffer(raw, np.uint8).reshape(height, width, 3)[:, :, ::-1].copy()


def residual(a, b):
    """Estimate only the remaining motion after the two perspective projections."""
    dis = cv.DISOpticalFlow_create(cv.DISOPTICAL_FLOW_PRESET_MEDIUM)
    dis.setFinestScale(0)
    a, b = [cv.cvtColor(im, cv.COLOR_BGR2GRAY) for im in (a, b)]
    ab, ba = dis.calc(a, b, None), dis.calc(b, a, None)
    y, x = np.indices(a.shape, dtype=np.float32)

    def refine(forward, back):
        reverse = remap(back, x+forward[:, :, 0], y+forward[:, :, 1])
        # Reject large or non-reversible matches (occlusions, repeated
        # windows, etc.). Regularize over a neighbourhood to avoid ripples.
        error = np.sum((reverse+forward)**2, axis=2)
        weight = 1/(1+error/3)
        weight /= 1+(np.sum(forward**2, axis=2)/(a.shape[1]*.05)**2)**2

        def blur(field):
            # Keep vertical structures such as poles moving together.
            return cv.GaussianBlur(field, (0, 0), 3.5, sigmaY=6.)
        return blur(forward*weight[:, :, None])/(blur(weight)+.035)[:, :, None]

    ab, ba = refine(ab, ba), refine(ba, ab)
    # Opposite flow estimates should agree. Where they conflict, keep the
    # planar projection and damp local bending at occlusion edges.
    disagreement = np.sum((ab+ba)**2, axis=2, keepdims=True)
    return cv.GaussianBlur((ab-ba)*.5/(1+disagreement/12), (0, 0), 3., sigmaY=4.)


def texture_gain(left, right, weight):
    """How much a dissolve weakens local texture, and that texture."""
    def texture(image):
        y = cv.cvtColor(image, cv.COLOR_BGR2GRAY).astype(np.float32)
        return y-cv.GaussianBlur(y, (0, 0), 2.45)

    # Even a geometrically correct blend loses contrast when the textures
    # differ. Compare RMS detail to the interpolation of the two source RMS
    # values. Identical inputs need no gain, even halfway through the blend.
    a, b = texture(left), texture(right)
    c = a+(b-a)*weight
    energy = cv.blur(cv.merge((a*a, b*b, c*c)), (25, 25))
    x, y, observed = cv.split(np.sqrt(energy+12.))
    target = x+(y-x)*weight
    gain = cv.GaussianBlur(np.clip(target/observed-1, 0, .36), (0, 0), 4.)
    # Protect highlight edges and the boundary of the usable image. A common
    # correction across BGR preserves chroma except at saturation.
    return np.minimum(gain, 2*weight*(1-weight)), c


def blend_texture(left, right, weight):
    """Keep local texture strength steady through a full-interval dissolve."""
    mixed = cv.blendLinear(left, right, 1-weight, weight)
    gain, texture = texture_gain(left, right, weight)
    delta = np.clip(gain*texture, -18, 18)
    return cv.add(mixed, cv.merge((delta, delta, delta)), dtype=cv.CV_8U)


@dataclass
class Segment:
    """Velocity at each endpoint is measured in source pixels per output frame."""
    layers: Callable        # Both photos at one moment, and the weight of the second.
    flow: np.ndarray        # Photo pixels the flat street model misses over the whole gap.
    start: np.ndarray
    end: np.ndarray
    count: int
    incoming: Optional[np.ndarray] = None
    outgoing: Optional[np.ndarray] = None

    def connect(self, following):
        # Both intervals sample the very same photo here. Match first
        # differences in *time*, including unequal gaps and frame rounding.
        difference = (following.start-self.end)*.5
        self.outgoing = difference*self.count
        following.incoming = -difference*following.count

    def __call__(self, t):
        left, right, mix = self.layers(t, self.incoming, self.outgoing)
        if t == 1:
            return right
        return blend_texture(left, right, mix) if mix.any() else left


def render_pair(first, last, i, distance, centre, shifts, bottom, count):
    # Work on a coarse coordinate grid. Upscale the sampling maps, never
    # a low resolution composite. Each output frame samples the photos once.
    width, height = GRID
    rows, cols = np.indices((height, width), dtype=np.float32)
    h, w = first.shape[:2]
    zoom, horizon = camera.framing(centre, shifts, bottom)
    x = (cols+.5-width/2)*(576/width/FOCUS)
    y = (rows+.5-height*horizon)*(576/width/FOCUS)
    # Straight urban road, metres to pavement, buildings and far field.
    depth = np.maximum(np.maximum(abs(x)/25, y/2.25), 1/135)*distance
    depth = np.minimum(depth, .75)

    def coords(j, travel, displacement=None):
        scale = (FOCUS/zoom)/(1+travel*depth)
        cx, cy = centre+shifts[j]
        u, v = cx+x*scale, cy+y*scale
        grid = np.stack([u*(w/576), v*(h/324)], axis=-1).astype(np.float32)
        return grid if displacement is None else grid-displacement

    flow = residual(remap(first, coords(i, REF)), remap(last, coords(i+1, REF-1)))
    flow *= w/width/zoom

    def reference(t):
        scale = (FOCUS*width/576)/(1+(t-REF)*depth)
        return x*scale+width/2-.5, y*scale+height*horizon-.5

    def aligned(j, travel, grid, adjustment):
        result = coords(j, travel, remap(flow, *grid)*travel)
        if adjustment is not None and abs(travel) < .5:
            result += adjustment*(travel*(1-float(smooth(2*abs(travel)))))
        return result

    def full(grid):
        return cv.resize(grid, (w, h), interpolation=cv.INTER_LINEAR)

    def layers(t, incoming=None, outgoing=None):
        grid = reference(t)
        a = aligned(i, t, grid, incoming)
        b = aligned(i+1, t-1, grid, outgoing)
        # Near the edges wait for coverage from the approaching camera before
        # blending it in. Decay the feather to zero before the next photo.
        margin = np.minimum(np.minimum(b[:, :, 0], w-1-b[:, :, 0]),
                            np.minimum(b[:, :, 1], h-1-b[:, :, 1]))
        margin = np.minimum(margin, h*(bottom/324)-1-b[:, :, 1])
        feather = h*.09*max(.01, min(1, (1-t)*3))
        # Uniform mixing spreads the change in texture over the full distance.
        mix = t*smooth(margin/feather)
        return remap(first, full(a)), remap(last, full(b)), full(mix)

    step = 1/count
    start = aligned(i, step, reference(step), None)-coords(i, 0)
    end = coords(i+1, 0)-aligned(i+1, -step, reference(1-step), None)
    return Segment(layers, flow, start, end, count)


def sequence_frames(ticks, prepare):
    """Join segments in frame time and emit each shared photograph once."""
    following = None
    for i, (first, last) in enumerate(zip(ticks, ticks[1:])):
        draw = following if following is not None else prepare(i)
        if i+2 < len(ticks):
            following = prepare(i+1)
            draw.connect(following)
        for k in range(last-first):
            yield draw(k/(last-first))
    yield draw(1.)


def segments(clip, photos):
    """The balanced photos, the camera, the frame at each photo and the gaps between them."""
    distances = validate(clip)
    bottom = clip.get('bottom', 324)
    if not 160 <= bottom <= 324:
        raise ValueError('Invalid lower crop')
    images = [read_photo(photos/(p['id']+'.jpg')) for p in clip['frames']]
    centre = np.array(clip['centre'], np.float32)
    shifts = camera.offsets(images, centre, bottom)
    images = list(camera.balance(images))
    ticks = [round(m*FPS/MPS) for m in distances]

    def prepare(i):
        return render_pair(images[i], images[i+1], i, distances[i+1]-distances[i],
                           centre, shifts, bottom, ticks[i+1]-ticks[i])

    return images, (centre, shifts, bottom), ticks, prepare


def project(clip, photos, movie):
    """Write the unstabilised ride and return the metres at each photo."""
    images, _, ticks, prepare = segments(clip, photos)
    with steady.encoder(movie, WIDTH, HEIGHT, '-preset', 'fast', '-crf', '16', '-g', '15') as write:
        for index, frame in enumerate(sequence_frames(ticks, prepare)):
            write(frame)
            if index in ticks[1:]:
                print(ticks.index(index), '/', len(images)-1, flush=True)
    return validate(clip)


def build(clip, photos, out, crf=25):
    """Render and stabilise a clip into a new folder. It appears only when complete."""
    with TemporaryDirectory(dir=out.parent) as tmp:
        raw, even, done = Path(tmp)/'raw.mp4', Path(tmp)/'even.mp4', Path(tmp)/'done'
        distances = project(clip, photos, raw)
        steady.stabilize(raw, even, round(distances[-1]*FPS/MPS)+1)
        done.mkdir()
        # A route holds kilometres of road, so spend time on motion search, not bits.
        subprocess.run(['ffmpeg', '-v', 'error', '-i', str(even), '-an', '-c:v', 'libx264',
                        '-profile:v', 'main', '-preset', 'slow', '-crf', str(crf), '-g', '30', '-threads', '2',
                        '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(done/'ride.mp4')], check=True)
        frames = [dict(p, m=round(m, 3)) for p, m in zip(clip['frames'], distances)]
        (done/'ride.json').write_text(json.dumps(dict(clip, frames=frames, mps=MPS, fps=FPS, license=LICENSE),
                                                 ensure_ascii=False), encoding='utf-8')
        done.rename(out)


if __name__ == '__main__':
    cv.setNumThreads(2)
    build(json.loads(Path(sys.argv[1]).read_text(encoding='utf-8')),
          Path(sys.argv[2]), Path(sys.argv[3]), int(sys.argv[4]))
