from concurrent.futures import ThreadPoolExecutor as mapillary_pool
import contextlib
import gzip
import io
import json
from pathlib import Path
import re
import string
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
import urllib.request

import cv2 as cv

from street2ride import cli, library, mapillary, scene, select
from street import drive, gpx, view


def run(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        cli.main([str(a) for a in argv])
    return out.getvalue()


class WholeRide(unittest.TestCase):
    def test_photos_become_a_steady_attributed_video(self):
        with TemporaryDirectory() as folder:
            work, route = Path(folder)/'work', Path(folder)/'route.gpx'
            gpx(route)
            images = drive(work/'photos')
            # A second photographer whose pictures show no road must not stop the first.
            for i in images[:]:
                ident = '9'+i['id']
                cv.imwrite(str(work/'photos'/(ident+'.jpg')), view(0)*0+90)
                images.append(dict(i, id=ident, lat=i['lat']+30/111195, author='blank', sequence='b'))
            (work/'images.json').write_text(json.dumps(images))
            self.assertIn('Skipped blank', run('survey', route, work, '--jobs', 2, '--lang', 'en'))
            self.assertIn('(1/1)', run('render', route, work, '--jobs', 1, '--lang', 'en'))
            self.assertIn('24 m', run('export', route, work, '--lang', 'ja'))
            clip, = json.loads((work/'ride/clips.json').read_text())['clips']
            self.assertEqual((clip['author'], clip['license'], len(clip['track'])), ('synthetic', 'CC BY-SA 4.0', 9))
            movie = cv.VideoCapture(str(work/'ride'/(clip['key']+'.mp4')))
            frames = []
            while (read := movie.read())[0]:
                frames.append(cv.cvtColor(read[1], cv.COLOR_BGR2GRAY))
            # 24 metres at 4 m/s and 30 fps, plus the last photo.
            self.assertEqual((len(frames), frames[0].shape), (181, (360, 640)))
            steps = [cv.absdiff(a, b).mean() for a, b in zip(frames, frames[1:])]
            self.assertGreater(min(steps), .2)      # It never freezes on a photo.
            self.assertLess(max(steps), 4*sorted(steps)[90])    # Nor jumps between two.
            with library.serve(work/'ride', 0) as server:
                import threading
                threading.Thread(target=server.serve_forever, daemon=True).start()
                page = urllib.request.urlopen(f'http://127.0.0.1:{server.server_port}/').read().decode()
                server.shutdown()
            self.assertIn('Street2Ride', page)
            # Rejected clips disappear from the index and from disk. Other files stay.
            (work/'ride/mine.mp4').touch()
            run('export', route, work, '--reject', clip['key'])
            self.assertEqual([p.name for p in (work/'ride').glob('*.mp4')], ['mine.mp4'])


class Scene(unittest.TestCase):
    def test_a_clip_exports_everything_the_browser_needs(self):
        with TemporaryDirectory() as folder:
            photos, out = Path(folder)/'photos', Path(folder)/'scene'
            run_ = [(3.*i, image) for i, image in enumerate(drive(photos, count=6))]
            scene.export(select.manifest(run_, (288, 178)), photos, out)
            info = json.loads((out/'scene.json').read_text())
            self.assertEqual((info['frames'], info['ticks'][-1], len(info['track'])), (114, 113, 6))
            self.assertEqual((info['author'], info['license']), ('synthetic', 'CC BY-SA 4.0'))
            data = gzip.decompress((out/'scene.bin.gz').read_bytes())
            w, h = info['field']
            # Nine numbers a frame, flow and texture for five gaps, a join for six photos.
            self.assertEqual(len(data), 114*36+w*h*(5*2+6*2+5))
            self.assertEqual({p.stem for p in out.glob('*.webp')}, {p[2] for p in info['track']})


class Commands(unittest.TestCase):
    def test_every_message_has_a_japanese_form_with_the_same_values(self):
        source = Path(cli.__file__).read_text(encoding='utf-8')
        used = [m[1].replace("\\'", "'") for m in re.findall(r"say(?:\.say)?\(\s*(['\"])(.+?)(?<!\\)\1", source)]
        self.assertGreater(len(used), 20)
        self.assertEqual(set(used), set(cli.JAPANESE))
        fields = lambda text: sorted(f for _, f, _, _ in string.Formatter().parse(text) if f)
        for english, japanese in cli.JAPANESE.items():
            self.assertEqual(fields(english), fields(japanese), english)

    def test_language_follows_the_option_then_the_system(self):
        self.assertEqual(cli.language([], {'LANG': 'ja_JP.UTF-8'}), 'ja')
        self.assertEqual(cli.language([], {}), 'en')
        self.assertEqual(cli.language(['--lang', 'en'], {'LANG': 'ja_JP.UTF-8'}), 'en')
        self.assertEqual(cli.language(['--lang=ja'], {}), 'ja')

    def test_a_missing_token_or_step_is_explained(self):
        with TemporaryDirectory() as folder, patch.dict('os.environ', {'MAPILLARY_ACCESS_TOKEN': ''}):
            route = Path(folder)/'route.gpx'
            gpx(route)
            with self.assertRaisesRegex(SystemExit, 'MAPILLARY_ACCESS_TOKEN'):
                run('scan', route, folder, '--lang', 'en')
            with self.assertRaisesRegex(SystemExit, '「scan」'):
                run('fetch', route, folder, '--lang', 'ja')


class Downloads(unittest.TestCase):
    def test_searches_deduplicate_and_count_failed_areas(self):
        photo = dict(id=7, geometry=dict(coordinates=[139, 35]), compass_angle=1, captured_at=5,
                     creator=dict(username='a'), sequence='s', camera_type='perspective')
        points = [dict(lat=35+i*5/111195, lon=139.) for i in range(61)]
        answers = iter([[photo, dict(photo, id='../x')], [photo, {}], RuntimeError('down')]+[RuntimeError('down')]*3)

        def ask(*_, **__):
            answer = next(answers)
            if isinstance(answer, Exception):
                raise answer
            return dict(data=answer)

        with patch.object(mapillary, 'ask', ask), \
                patch.object(mapillary, 'ThreadPoolExecutor', lambda _: mapillary_pool(1)):
            images, missing = mapillary.search(points, 'secret', wait=0)
        self.assertEqual(([i['id'] for i in images], missing), (['7'], 1))

    def test_the_token_stays_out_of_urls_and_errors(self):
        with patch.object(mapillary.requests, 'get', return_value=Mock(status_code=401)) as get:
            with self.assertRaises(RuntimeError) as caught:
                mapillary.ask('images', 'secret', bbox='1')
        self.assertNotIn('secret', str(caught.exception)+str(get.call_args.args)+str(get.call_args.kwargs['params']))
        self.assertFalse(get.call_args.kwargs['allow_redirects'])

    def test_only_photos_from_mapillary_are_saved(self):
        with TemporaryDirectory() as folder, patch.object(mapillary.requests, 'get') as get:
            for url in ('http://a.fbcdn.net/x', 'https://example.org/x', 'https://evilfbcdn.net/x'):
                with self.assertRaises(ValueError):
                    mapillary.download(Path(folder), '1', url)
            get.assert_not_called()
            get.return_value = Mock(status_code=200, content=b'<html>')
            with self.assertRaises(RuntimeError):
                mapillary.download(Path(folder), '1', 'https://a.fbcdn.net/x')
            self.assertEqual(list(Path(folder).iterdir()), [])



if __name__ == '__main__':
    unittest.main()
