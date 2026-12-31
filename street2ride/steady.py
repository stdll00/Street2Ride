"""Remove camera shake and brightness pulses at unchanged distance and speed."""
from contextlib import contextmanager
import subprocess

import cv2 as cv
import numpy as np

SIZE = (320, 180)
CENTRE = (160, 115)


def track(old, new):
    p = cv.goodFeaturesToTrack(old, 220, .01, 7)
    if p is None:
        return np.empty((0, 4))
    q, valid, error = cv.calcOpticalFlowPyrLK(old, new, p, None, winSize=(13, 13), maxLevel=1)
    good = ((valid == 1) & (error < 30)).ravel()
    return np.hstack((p[good, 0], (q-p)[good, 0]))


def motion(matches):
    # Fit lateral drift near the horizon. At the periphery, measure the
    # outward and tangential components separately from translations.
    x, y, dx, dy = matches.T
    x, y = x-CENTRE[0], y-CENTRE[1]
    r = np.hypot(x, y)
    near, far = r < 62, r > 75
    if near.sum() < 8 or far.sum() < 16:
        return np.full(4, np.nan)
    tx, ty = np.median(dx[near]), np.median(dy[near])
    u, v = dx-tx, dy-ty
    scale = np.median(((x*u+y*v)[far]/r[far]**2))
    roll = np.median(((x*v-y*u)[far]/r[far]**2))
    return np.array([tx, ty, scale, roll])


def smooth(values, sigma):
    return cv.GaussianBlur(values, (1, 0), sigma, borderType=cv.BORDER_REFLECT).reshape(values.shape)


def corrections(velocities):
    # Only correct deviations from a slow path. Extend at constant velocity
    # so even the first and last frames keep moving at the intended speed.
    v = np.array(velocities, dtype=float)
    good = np.isfinite(v).all(axis=1)
    if not good.any():
        return np.zeros((len(v)+1, 4))
    for column in v.T:
        column[~good] = np.interp(np.flatnonzero(~good), np.flatnonzero(good), column[good])
    v = np.clip(v, [-1, -1, -.01, -.003], [1, 1, .022, .003])
    path = np.vstack([np.zeros(4), v.cumsum(axis=0)])
    # Odd reflection extends even very short paths with the same slope.
    # Four sigma covers the full floating point Gaussian kernel.
    n = 40
    extended = np.pad(path, ((n, n), (0, 0)), mode='reflect', reflect_type='odd')
    trend = smooth(extended, 10)[n:n+len(path)]
    delta = smooth(trend-path, 1.25)
    limit = np.array([2.6, 2.2, .018, .009])
    return limit*np.tanh(delta/limit)


def matrices(delta):
    # Apply one similarity transform per frame. Use a single overscan for
    # the whole clip, never a breathing crop or independently bent regions.
    centre = np.array(CENTRE)
    corners = np.array([[0,0], [320,0], [0,180], [320,180]])-centre
    matrices = []
    zoom = 1.
    for dx, dy, scale, roll in delta:
        a, b = np.exp(scale)*np.array([np.cos(roll),np.sin(roll)])
        linear = np.array([[a,-b],[b,a]])
        shift = np.array([dx,dy])
        bounds = (corners-shift)@np.linalg.inv(linear).T
        zoom = max(zoom, np.max(bounds/corners))
        matrices.append((linear, shift))
    zoom *= 1.005
    return [np.column_stack([zoom*m, centre+zoom*(d-m@centre)]) for m, d in matrices]


def frames(path):
    cap = cv.VideoCapture(str(path), cv.CAP_FFMPEG, [cv.CAP_PROP_N_THREADS, 1])
    try:
        if cap.get(cv.CAP_PROP_FPS) != 30:
            raise ValueError('Expected 30 fps video')
        while True:
            ok, image = cap.read()
            if not ok:
                break
            yield image
    finally:
        cap.release()


def grey(frame):
    return cv.cvtColor(cv.resize(frame, SIZE, interpolation=cv.INTER_AREA), cv.COLOR_BGR2GRAY)


def appearance(frame):
    # Keep both contrast and edge energy from pulsing at the photo cadence.
    y = cv.cvtColor(frame, cv.COLOR_BGR2GRAY)
    mean, std = cv.meanStdDev(y)
    low = cv.GaussianBlur(y, (5, 5), 1.1)
    return mean.item(), std.item(), cv.mean(cv.absdiff(y, low))[0]


def gains(levels):
    values = np.asarray(levels, dtype=float)
    target = smooth(values, 8.)
    mean, contrast, edge = values.T
    lift = np.clip(target[:, 0]-mean, -4, 4)
    gain = np.clip((target[:, 1]+1)/(contrast+1), .93, 1.07)
    detail = np.clip(1.45*((target[:, 2]+.25)/(edge+.25)/gain-1), -.22, .20)
    return np.column_stack((gain, lift+mean*(1-gain), detail))


def analyse(path, levels):
    old = None
    result = []
    for frame in frames(path):
        levels.append(appearance(frame))
        new = grey(frame)
        if old is not None:
            result.append(motion(track(old, new)))
        old = new
    return np.array(result)


@contextmanager
def encoder(path, width, height, *options):
    """Yield a function that writes one BGR frame."""
    cmd = ['ffmpeg', '-loglevel', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'bgr24',
           '-s', f'{width}x{height}', '-r', '30', '-i', '-', '-an', '-c:v', 'libx264', '-threads', '2',
           *options, '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(path)]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
        yield lambda frame: proc.stdin.write(frame.tobytes())
    if proc.returncode:
        raise RuntimeError('Video encoding failed')


def plan(source, count):
    """A transform on the 320 x 180 grid, and brightness and sharpness, for every frame."""
    levels = []
    velocities = analyse(source, levels)
    if len(levels) != count:
        raise ValueError('Incorrect timeline')
    return matrices(corrections(velocities)), gains(levels)


def stabilize(source, dest, count):
    transforms, adjustments = plan(source, count)
    stream = frames(source)
    first = next(stream)
    h, w = first.shape[:2]
    with encoder(dest, w, h, '-preset', 'veryfast', '-crf', '18', '-g', '15') as write:
        for n, matrix in enumerate(transforms):
            image = next(stream) if n else first
            matrix[:, 2] *= w/SIZE[0]
            out = cv.warpAffine(image, matrix, (w, h), flags=cv.INTER_CUBIC, borderMode=cv.BORDER_REPLICATE)
            gain, offset, sharp = adjustments[n]
            low = cv.GaussianBlur(out, (5, 5), 1.1)
            write(cv.addWeighted(out, gain+sharp, low, -sharp, offset))
