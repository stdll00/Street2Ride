"""Command line of Street2Ride, in English and Japanese."""
import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import json
from multiprocessing import get_context
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import requests

from . import __version__, library, mapillary
from .geo import STEP, read_gpx
from .select import MIN_PHOTOS, choose, cut, key_of, long_enough, manifest, metres_of, runs

STEPS = ('scan', 'fetch', 'survey', 'render', 'export')
JAPANESE = {
    'Turn open street photos into a smooth ride video for any route.':
        '公開されている街の写真から、好きなコースの走行映像を作ります。',
    'make runs every step. Steps can also run one by one:': 'make は全工程を実行します。1工程ずつ実行することもできます:',
    'route as a GPX file': 'コースのGPXファイル',
    'working folder for photos and videos': '写真と映像を置く作業フォルダ',
    'start here, in metres along the route': '開始位置（コース上のm）',
    'stop here, in metres along the route': '終了位置（コース上のm）',
    'clips rendered at the same time': '同時に作る映像の本数',
    'video quality, lower is better': '映像の画質（小さいほど高画質）',
    'leave these clips out of the export': '書き出しから外す映像の番号',
    'crop captions burned into a photographer\'s pictures, as the first row to drop of 324':
        '写真に焼き込まれた文字を切り取る（撮影者名=切り取り始める行、全324行）',
    'file with a Mapillary token (default: $MAPILLARY_ACCESS_TOKEN)':
        'Mapillaryのトークンを書いたファイル（既定は環境変数 MAPILLARY_ACCESS_TOKEN）',
    'port of the player': 'プレーヤーのポート番号',
    'language of messages': 'メッセージの言語',
    'Set MAPILLARY_ACCESS_TOKEN or use --token-file.': '環境変数 MAPILLARY_ACCESS_TOKEN か --token-file でトークンを指定してください。',
    'Run "{0}" first.': '先に「{0}」を実行してください。',
    'ffmpeg with libx264 is required.': 'libx264に対応したffmpegが必要です。',
    '{0} areas could not be searched. Run scan again to retry.': '{0}か所を検索できませんでした。もう一度 scan を実行してください。',
    'Usable photos: {0} m of {1} m ({2} photos)': '使える写真: {1} mのうち{0} m（{2}枚）',
    'Downloaded {0} photos': '写真を{0}枚取得しました',
    'Skipped {0}: no clear road direction': '{0} の写真は道の向きが読み取れないため使いません',
    'Connected: {0} m in {1} clips': 'つながった区間: {0} m（{1}本）',
    'Clip {0} done ({1}/{2})': '映像 {0} 完成（{1}/{2}）',
    'Clip {0} failed, see {1}': '映像 {0} は作れませんでした。記録: {1}',
    'Video: {0} m in {1} clips, in {2}': '映像: {0} m（{1}本） 場所: {2}',
    'Open {0} (Ctrl+C to stop)': '{0} を開いてください（Ctrl+C で終了）',
    'No usable photos on this route.': 'このコースには使える写真がありません。',
}


def language(argv, env):
    for i, word in enumerate(argv):
        if word.startswith('--lang='):
            return word[7:]
        if word == '--lang' and i+1 < len(argv):
            return argv[i+1]
    chosen = env.get('LC_ALL') or env.get('LC_MESSAGES') or env.get('LANG') or ''
    return 'ja' if chosen.lower().startswith('ja') else 'en'


class Messages:
    def __init__(self, lang):
        self.lang = lang

    def __call__(self, text, *values):
        return (JAPANESE[text] if self.lang == 'ja' else text).format(*values)

    def say(self, text, *values):
        print(self(text, *values), flush=True)


def camera_of(paths):
    import cv2 as cv
    from .camera import load, usual
    cv.setNumThreads(1)
    return usual([[load(p) for p in group] for group in paths])


def survey_run(run, folder, prior, bottom):
    """Cut a run wherever two photos do not show one connected view."""
    import cv2 as cv
    import numpy as np
    from .camera import survey
    cv.setNumThreads(1)
    centre, links = survey([folder/(i['id']+'.jpg') for _, i in run], prior)
    clips, first = [], 0
    for k, link in enumerate([*links, False]):
        if not link:
            part = run[first:k+1]
            if long_enough(part):
                # Clips cut from one stretch keep one camera, so the framing holds across the join.
                middle = np.median(centre[first:k+1], axis=0)
                clips += [manifest(piece, middle, bottom) for piece in cut(part)]
            first = k+1
    return clips


def halves(clip):
    middle = len(clip['frames'])//2
    for frames in (clip['frames'][:middle+1], clip['frames'][middle:]):
        if MIN_PHOTOS <= len(frames) < len(clip['frames']):
            yield dict(clip, frames=frames)


class Ride:
    def __init__(self, args, say):
        self.args, self.say = args, say
        self.work = args.work
        self.photos, self.clips = self.work/'photos', self.work/'clips'
        self.route = read_gpx(args.route)
        self.first, self.last = args.first, min(args.last, (len(self.route)-1)*STEP)

    def token(self):
        path = self.args.token_file
        token = (path.read_text() if path else os.environ.get('MAPILLARY_ACCESS_TOKEN', '')).strip()
        if not token:
            raise SystemExit(self.say('Set MAPILLARY_ACCESS_TOKEN or use --token-file.'))
        return token

    def read(self, name, step):
        path = self.work/name
        if not path.is_file():
            raise SystemExit(self.say('Run "{0}" first.', step))
        return json.loads(path.read_text(encoding='utf-8'))

    def write(self, name, data):
        library.write(self.work/name, json.dumps(data, ensure_ascii=False).encode())

    def runs(self):
        images = self.read('images.json', 'scan')
        runs_ = choose(runs(images, self.route))
        return [r for r in runs_ if r[-1][0] >= self.first and r[0][0] <= self.last]

    def scan(self):
        images, missing = mapillary.search(self.route, self.token(), self.first, self.last)
        path = self.work/'images.json'
        old = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else []
        self.write('images.json', list({i['id']: i for i in old+images}.values()))
        if missing:
            self.say.say('{0} areas could not be searched. Run scan again to retry.', missing)
        found = self.runs()
        self.say.say('Usable photos: {0} m of {1} m ({2} photos)', round(sum(r[-1][0]-r[0][0] for r in found)),
                     round(self.last-self.first), sum(map(len, found)))

    def fetch(self):
        count = mapillary.fetch([i['id'] for run in self.runs() for _, i in run], self.photos, self.token())
        self.say.say('Downloaded {0} photos', count)

    def survey(self):
        chosen = [r for r in self.runs() if all((self.photos/(i['id']+'.jpg')).is_file() for _, i in r)]
        authors = defaultdict(list)
        for run in chosen:
            authors[run[0][1]['author']].append(run)
        bottoms = dict(self.args.crop_bottom)
        # A forked copy of a process that has used OpenCV can crash. Start fresh ones.
        with ProcessPoolExecutor(self.args.jobs, mp_context=get_context('spawn')) as pool:
            priors = {a: pool.submit(camera_of, [[self.photos/(i['id']+'.jpg') for _, i in run[:48]]
                                                 for run in sorted(group, key=len, reverse=True)[:6]])
                      for a, group in authors.items()}
            parts = []
            for author, prior in priors.items():
                if prior.result() is None:
                    self.say.say('Skipped {0}: no clear road direction', author)
                    continue
                parts += [pool.submit(survey_run, run, self.photos, prior.result(), bottoms.get(author))
                          for run in authors[author]]
            clips = sorted((clip for part in parts for clip in part.result()), key=key_of)
        self.write('survey.json', clips)
        self.say.say('Connected: {0} m in {1} clips', round(metres_of(clips)), len(clips))

    def render(self):
        clips = [c for c in self.read('survey.json', 'survey')
                 if c['frames'][-1]['r'] >= self.first and c['frames'][0]['r'] <= self.last]
        if not clips:
            raise SystemExit(self.say('No usable photos on this route.'))
        self.clips.mkdir(exist_ok=True)
        with ThreadPoolExecutor(self.args.jobs) as pool:
            for n, (clip, _) in enumerate(zip(clips, pool.map(self.render_clip, clips)), 1):
                self.say.say('Clip {0} done ({1}/{2})', key_of(clip), n, len(clips))

    def render_clip(self, clip):
        """Render in a separate process. Finished clips are kept, so a stopped run can resume."""
        key = key_of(clip)
        out, log, source = self.clips/key, self.clips/(key+'.log'), self.clips/(key+'.json')
        if (out/'ride.mp4').is_file():
            return
        source.write_text(json.dumps(clip), encoding='utf-8')
        with log.open('w') as output:
            code = subprocess.run([sys.executable, '-m', __package__+'.render', str(source), str(self.photos),
                                   str(out), str(self.args.crf)], stdout=output, stderr=subprocess.STDOUT).returncode
        source.unlink()
        if code:
            # A passing lorry can spoil one part. Keep the rest.
            parts = list(halves(clip))
            if not parts:
                self.say.say('Clip {0} failed, see {1}', key, log)
            for part in parts:
                self.render_clip(part)

    def export(self):
        index = library.export(self.clips, self.work/'ride', set(self.args.reject))
        metres = sum(c['track'][-1][0]-c['track'][0][0] for c in index['clips'])
        self.say.say('Video: {0} m in {1} clips, in {2}', round(metres), len(index['clips']), self.work/'ride')

    def view(self):
        if not (self.work/'ride'/library.PLAYER).is_file():
            raise SystemExit(self.say('Run "{0}" first.', 'export'))
        with library.serve(self.work/'ride', self.args.port) as server:
            self.say.say('Open {0} (Ctrl+C to stop)', f'http://127.0.0.1:{server.server_port}/')
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


def crop(text):
    author, sep, row = text.rpartition('=')
    if not sep or not re.fullmatch(r'[\w.-]+', author) or not 160 <= int(row) <= 324:
        raise argparse.ArgumentTypeError('AUTHOR=ROW, 160-324')
    return author, int(row)


def parser(say):
    p = argparse.ArgumentParser(
        prog='street2ride', description=say('Turn open street photos into a smooth ride video for any route.'),
        epilog=say('make runs every step. Steps can also run one by one:')+' '+', '.join(STEPS))
    p.add_argument('command', choices=('make', *STEPS, 'view'))
    p.add_argument('route', type=Path, help=say('route as a GPX file'))
    p.add_argument('work', type=Path, help=say('working folder for photos and videos'))
    p.add_argument('--first', type=float, default=0, metavar='M', help=say('start here, in metres along the route'))
    p.add_argument('--last', type=float, default=float('inf'), metavar='M',
                   help=say('stop here, in metres along the route'))
    p.add_argument('--jobs', type=int, default=max(1, (os.cpu_count() or 2)//2), metavar='N',
                   help=say('clips rendered at the same time'))
    p.add_argument('--crf', type=int, default=25, choices=range(15, 36), metavar='15-35',
                   help=say('video quality, lower is better'))
    p.add_argument('--reject', nargs='*', default=(), metavar='CLIP', help=say('leave these clips out of the export'))
    p.add_argument('--crop-bottom', type=crop, action='append', default=[], metavar='AUTHOR=ROW',
                   help=say("crop captions burned into a photographer's pictures, as the first row to drop of 324"))
    p.add_argument('--token-file', type=Path, metavar='FILE',
                   help=say('file with a Mapillary token (default: $MAPILLARY_ACCESS_TOKEN)'))
    p.add_argument('--port', type=int, default=8000, help=say('port of the player'))
    p.add_argument('--lang', choices=('en', 'ja'), help=say('language of messages'))
    p.add_argument('--version', action='version', version=__version__)
    return p


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    say = Messages(language(argv, os.environ))
    args = parser(say).parse_args(argv)
    if args.command in ('make', 'render') and not shutil.which('ffmpeg'):
        raise SystemExit(say('ffmpeg with libx264 is required.'))
    args.work.mkdir(parents=True, exist_ok=True)
    try:
        ride = Ride(args, say)
        for step in STEPS if args.command == 'make' else (args.command,):
            getattr(ride, step)()
    except (OSError, ValueError, RuntimeError, SyntaxError, requests.RequestException) as error:
        raise SystemExit(f'street2ride: {error}')
