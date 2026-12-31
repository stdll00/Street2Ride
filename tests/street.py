"""A computer-drawn street, so tests and the CI demo need no photos and no token."""
from pathlib import Path

import cv2 as cv
import numpy as np

SIZE = (1024, 576)
FOCUS = 540


def textures():
    rng = np.random.default_rng(5)
    noise = cv.resize(rng.integers(0, 60, (512, 512), np.uint8), (1024, 1024), interpolation=cv.INTER_NEAREST)
    noise = cv.GaussianBlur(noise, (0, 0), 1.5)
    wall = np.full((1024, 4096, 3), (112, 140, 168), np.uint8)     # 16 x 64 metres
    for k in range(8):
        left = k*512
        wall[:, left:left+512] = rng.integers(90, 215, 3)
        for row in range(3):
            for col in range(3):
                x, y = left+50+col*150, 120+row*260
                cv.rectangle(wall, (x, y), (x+90, y+150), (88, 66, 48), -1)
                cv.rectangle(wall, (x, y), (x+90, y+150), (238, 238, 238), 8)
                cv.line(wall, (x+45, y), (x+45, y+150), (238, 238, 238), 5)
        cv.rectangle(wall, (left, 0), (left+14, 1024), (60, 60, 60), -1)
        cv.line(wall, (left, 90), (left+512, 90), (50, 50, 70), 12)
    road = np.full((1024, 1024, 3), 95, np.uint8)                   # 16 x 16 metres
    for x in (190, 834):
        cv.line(road, (x, 0), (x, 1024), (235, 235, 235), 12)
    for y in range(0, 1024, 256):
        cv.line(road, (512, y), (512, y+130), (235, 235, 235), 12)
        cv.line(road, (0, y), (170, y), (70, 70, 70), 5)
        cv.line(road, (854, y), (1024, y), (70, 70, 70), 5)
    return [cv.add(t, cv.merge([np.tile(noise, (1, t.shape[1]//1024))]*3)) for t in (wall, road)]


def view(at, shake=(0, 0)):
    """What a camera 1.6 m above the road sees after so many metres."""
    wall, road = textures()
    width, height = SIZE
    v, u = np.indices((height, width), np.float32)
    x = (u-width/2-shake[0])/FOCUS
    y = (v-height*.55-shake[1])/FOCUS
    side = 7/np.maximum(abs(x), 1e-4)
    down = 1.6/np.maximum(y, 1e-4)
    z = np.minimum(side, down)
    on_road = down < side
    sky = (y*z < -8) | (z > 260)
    walls = cv.remap(wall, np.float32(((z+at)*64+(x > 0)*777) % 4095), np.float32((8+y*z)*100 % 1023), cv.INTER_LINEAR)
    ground = cv.remap(road, np.float32((x*z+8)*64 % 1023), np.float32((z+at)*64 % 1023), cv.INTER_LINEAR)
    image = np.where(on_road[..., None], ground, walls).astype(np.float32)
    haze = np.minimum(1, z/150)[..., None]
    image = image*(1-haze)+np.float32([225, 210, 195])*haze
    image[sky] = (235, 205, 170)
    return np.uint8(image)


def drive(folder: Path, count=9, gap=3.):
    """Write photos and return their search records, heading north."""
    folder.mkdir(parents=True, exist_ok=True)
    rng, images = np.random.default_rng(3), []
    for i in range(count):
        ident = str(1000+i)
        cv.imwrite(str(folder/(ident+'.jpg')), view(i*gap, rng.uniform(-2, 2, 2)))
        images.append(dict(id=ident, lat=35+i*gap/111195, lon=139., angle=0., at=i*1000, author='synthetic',
                           sequence='s', flat=True))
    return images


def gpx(path, metres=60):
    path.write_text('<gpx xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
                    f'<trkpt lat="35" lon="139"/><trkpt lat="{35+metres/111195}" lon="139"/>'
                    '</trkseg></trk></gpx>')
