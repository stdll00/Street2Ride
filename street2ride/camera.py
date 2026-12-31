"""Estimate one forward-looking camera from photos of a drive.

All calibration uses a 576 x 324 grid, whatever the size of the video.
"""
import cv2 as cv
import numpy as np

SIZE = (576, 324)
WINDOW = 16
DRIFT = 25


def load(path):
    image = cv.imread(str(path), cv.IMREAD_GRAYSCALE)
    if image is None:
        raise ValueError('Unreadable photo')
    (h, w), (width, height) = image.shape, SIZE
    scale = max(width/w, height/h)
    image = cv.resize(image, (round(w*scale), round(h*scale)), interpolation=cv.INTER_AREA)
    y, x = (image.shape[0]-height)//2, (image.shape[1]-width)//2
    return image[y:y+height, x:x+width].copy()


def vanishing_point(greys):
    """Vote with sloping rooflines and markings, then reject outlying edges."""
    lines = []
    detector = cv.createLineSegmentDetector(cv.LSD_REFINE_NONE)
    for grey in greys[::max(1, len(greys)//8)]:
        found = detector.detect(grey)[0]
        if found is not None:
            lines.extend(found[:, 0])
    if not lines:
        raise ValueError('Too few landmarks to estimate the camera')
    x, y, u, v = np.array(lines).T
    dx, dy = u-x, v-y
    length = np.hypot(dx, dy)
    keep = ((abs(dy) > length*.10) & (abs(dx) > length*.38) &
            (length > 22) & (y < 304) & (v < 304))
    if keep.sum() < 8:
        raise ValueError('Insufficient perspective lines')
    normal = np.column_stack([dy, -dx])[keep]/length[keep, None]
    mid = np.column_stack([x+u, y+v])[keep]*.5
    dot = (normal*mid).sum(axis=1)
    weight = np.minimum(length[keep], 110)
    grid = np.mgrid[120:451:8, 112:270:8].reshape(2, -1).T
    error = normal @ grid.T - dot[:, None]
    votes = weight @ np.maximum(1-(error/13)**2, 0)
    centre = grid[votes.argmax()]
    for radius in (9, 6, 4):
        d = normal @ centre-dot
        w = np.sqrt(weight)/(1+(d/radius)**2)
        centre, _, rank, _ = np.linalg.lstsq(normal*w[:, None], dot*w, rcond=None)
        if rank < 2:
            raise ValueError('Parallel lines do not determine a camera')
    return centre


def check_forward(xy, motion, *, min_radius=16, min_speed=.8):
    """After removing shake, require expansion on both sides of the focus."""
    radius = np.linalg.norm(xy, axis=1)
    speed = np.linalg.norm(motion, axis=1)
    radial = (xy*motion).sum(axis=1)/np.maximum(1, radius)
    # Tiny displacements and points at the focus give unstable directions.
    moving = (radius >= min_radius) & (speed > min_speed)
    outward = moving & (radial > .75*speed)
    x = xy[outward, 0]
    if (len(x) < max(30, .4*len(xy), .8*moving.sum()) or
            min((x < -12).sum(), (x > 12).sum()) < 10):
        raise ValueError('Insufficient forward motion on both sides of the street')


def fit_shift(a, b, centre, bottom=SIZE[1]):
    """Fit camera shake orthogonal to forward expansion, ignoring moving traffic."""
    mask = np.zeros_like(a)
    cv.ellipse(mask, tuple(map(round, map(float, centre))), (115, 62), 0, 0, 360, 255, -1)
    mask[bottom:] = 0
    p = cv.goodFeaturesToTrack(a, 300, .005, 5, mask=mask)
    if p is None or len(p) < 10:
        raise ValueError('Too few landmarks around vanishing point')
    q, ok, error = cv.calcOpticalFlowPyrLK(a, b, p, None)
    rev, back, _ = cv.calcOpticalFlowPyrLK(b, a, q, None)
    good = ((ok == 1) & (back == 1) & (np.linalg.norm(rev-p, axis=2) < 1.8) &
            (error < 42))
    if good.sum() < 10 or good.mean() < .35:
        raise ValueError('Insufficient overlap between photos')
    xy, motion = p[good]-centre, (q-p)[good]
    radius = np.linalg.norm(xy, axis=1)
    normal = xy[:, ::-1]*[-1, 1]/np.maximum(1, radius[:, None])
    observed = (normal*motion).sum(axis=1)
    delta = np.median(motion, axis=0)
    for _ in range(3):
        residual = observed-normal @ delta
        w = 1/np.sqrt(1+(residual/1.7)**2+(radius/65)**2)
        delta, _, rank, _ = np.linalg.lstsq(normal*w[:, None], observed*w, rcond=None)
    if rank < 2 or np.linalg.norm(delta) > 15 or np.median(abs(residual)) > 3:
        raise ValueError('Camera turn or gap: split this sequence')
    return delta, xy, motion-delta


def offsets(images, centre, bottom):
    """Brief camera shake at every photo, without the slow drift of a bending road."""
    greys = [cv.cvtColor(cv.resize(im, SIZE), cv.COLOR_BGR2GRAY) for im in images]
    track = [np.zeros(2)]
    for a, b in zip(greys, greys[1:]):
        track.append(track[-1]+fit_shift(a, b, centre, bottom)[0])
    raw = np.array(track)
    return raw-cv.GaussianBlur(raw, (1, 11), 2.5, borderType=cv.BORDER_REPLICATE)


def framing(centre, shifts, bottom):
    """One fixed crop for all frames. Reserve a margin for subpixel sampling."""
    positions = centre+shifts
    left, top = positions.min(axis=0)
    right, low = positions.max(axis=0)
    room = min(left, 576-right)-4
    below = bottom-low-4
    if min(room, below, top-4) <= 0:
        raise ValueError('Camera falls outside the usable image')
    zoom = max(1.42, 288/room, 324*.22/below, 324*.55/(top-4))
    if zoom > 2.4:
        raise ValueError('Too little visible road; check camera or crop')
    horizon = np.clip(centre[1]/324, .55, .70)
    horizon = max(1-below*zoom/324, min(horizon, (top-4)*zoom/324))
    return float(zoom), float(horizon)


def balance(images):
    """Smooth brief exposure changes, gently lift shadows without clipping lamps."""
    levels = np.array([np.mean(cv.cvtColor(cv.resize(frame, (96, 54)), cv.COLOR_BGR2GRAY))
                       for frame in images])
    trend = cv.GaussianBlur(levels, (1, 7), 1.5, borderType=cv.BORDER_REPLICATE).ravel()
    gamma = float(np.clip(.80+.20*np.median(levels)/90, .82, 1.))
    values = np.arange(256)/255
    for frame, gain in zip(images, np.clip(trend/np.maximum(levels, 1), .90, 1.10)):
        curve = values**gamma*(1+(gain-1)*(1-values))
        yield cv.LUT(frame, np.uint8(np.clip(curve*255+.5, 0, 255)))


def votes(greys, step=WINDOW//2):
    found = []
    for i in range(0, len(greys), step):
        try:
            x, y = vanishing_point(greys[i:i+WINDOW])
        except ValueError:
            continue
        if 150 < x < 426 and 120 < y < 270:
            found.append((i+WINDOW/2, x, y))
    return np.array(found).reshape(-1, 3)


def usual(groups):
    """The mounting direction of one photographer's camera, from several of their streets.

    None when no street shows a clear direction, so that one unusable camera
    does not cost the other photographers their part of the route.
    """
    found = np.concatenate([votes(g) for g in groups])
    return np.median(found[:, 1:], axis=0) if len(found) else None


def centres(greys, prior):
    """One direction per photo. Trees and slopes give false votes far from the usual one."""
    found = votes(greys)
    found = found[np.linalg.norm(found[:, 1:]-prior, axis=1) < DRIFT]
    if not len(found):
        return np.repeat([prior], len(greys), axis=0)
    return np.array([np.median(found[np.argsort(abs(found[:, 0]-i))[:9], 1:], axis=0)
                     for i in range(len(greys))])


def linked(a, b, centre):
    """Forward motion with a shared view, the condition the renderer relies on."""
    try:
        _, xy, expansion = fit_shift(a, b, np.float32(centre))
        check_forward(xy, expansion)
        return True
    except ValueError:
        return False


def survey(paths, prior):
    """The camera at every photo, and whether each photo connects to the next one."""
    greys = [load(p) for p in paths]
    centre = centres(greys, prior)
    return centre, [linked(a, b, c) for a, b, c in zip(greys, greys[1:], centre)]
