# Street2Ride

[![CI](https://github.com/stdll00/Street2Ride/actions/workflows/ci.yml/badge.svg)](https://github.com/stdll00/Street2Ride/actions/workflows/ci.yml)
[日本語](README.ja.md)

Turn open street photos into smooth ride videos for any route.

**[Try the demo: Hakodate, Tokyo and New York](https://stdll00.github.io/Street2Ride/)**

Give Street2Ride a GPX file. It finds [Mapillary](https://www.mapillary.com/) photos along the way, works out how the camera was mounted, and renders the metres between the photos. The result is a set of videos indexed by distance, so an indoor bike or treadmill can play them at exactly the speed you ride.

It uses classic computer vision, needs no GPU, and runs on a Raspberry Pi.

## Quick start

You need Python 3.10 or later, [FFmpeg](https://ffmpeg.org/) with libx264, and a free [Mapillary access token](https://www.mapillary.com/dashboard/developers).

```sh
pip install git+https://github.com/stdll00/Street2Ride
export MAPILLARY_ACCESS_TOKEN='MLY|...'
street2ride make route.gpx work
street2ride view route.gpx work
```

`view` opens a player at http://127.0.0.1:8000/. The finished ride is in `work/ride`. Any static file server can host that folder.

To try it, use the short route in [`examples/hakodate.gpx`](examples/hakodate.gpx).

## What to expect

- **Coverage decides everything.** Only places with forward-facing photos at most 6 m apart become video. Expect gaps, even in large cities.
- **It is slow.** On a Raspberry Pi 4, allow about 10 seconds of CPU time per photo. You can stop and resume at any time.
- **It is not perfect.** Poles, trees and passing cars can show faint double images. Season and time of day change where one photographer's drive ends and another's begins. Look at the clips and drop bad ones with `--reject`.
- 360° photos are not used yet.

## Step by step

`make` runs these steps. You can also run them one at a time.

| Step | What it does |
|---|---|
| `scan` | Search for photos near the route |
| `fetch` | Download the photos worth using |
| `survey` | Estimate each photographer's camera and find where the photos connect |
| `render` | Render and stabilise the clips |
| `export` | Write the videos, `clips.json` and the player to `work/ride` |

Useful options:

- `--first M --last M` works on a part of the route, in metres.
- `--jobs N` sets how many clips are rendered at the same time.
- `--crop-bottom AUTHOR=ROW` cuts off a date or position that a dashcam wrote into the picture. `ROW` is the first row to drop, with the picture 324 rows high.
- `--lang ja` shows messages in Japanese. The default follows your system.

## Use it in your own app

Embed `index.html` and call this with every reading of your bike or treadmill:

```js
street2ride.update({metres: 1234.5, kmh: 21.3})
```

Or read `clips.json` yourself. Each clip has a `track` of `[metres along the route, metres in the video, photo id]`. The videos run at 4 metres per second, so the playback rate is `kmh / 14.4`. Neighbouring clips share one photo and join without a jump.

## Experiment: drawing in the browser

`python -m street2ride.scene clip.json photos/ out/` exports one clip as photos and motion data instead of video. [`site/scene.mjs`](site/scene.mjs) then draws it with WebGL 2, so a slow ride has as many frames as a fast one. [Compare both](https://stdll00.github.io/Street2Ride/live/). The format may still change.

## Development

```sh
pip install -e .
python -m unittest discover -v -s tests
node --test tests/player.test.mjs
```

The tests draw their own street, so they need no token. Every CI run publishes the package and a demo of that street as artifacts. The *Demo site* workflow renders the routes in `examples` from real photos and publishes them with GitHub Pages. In a fork, add the `MAPILLARY_ACCESS_TOKEN` secret and select GitHub Actions as the Pages source.

## License

The code is under the [MIT License](LICENSE).

Mapillary photos are under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/), and so are the videos made from them. If you share a video, credit the photographers, link the license, and say that the pictures were changed. The player shows these credits. The Hakodate and Tokyo example routes are © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), under the ODbL.

Street2Ride is not affiliated with Mapillary.
