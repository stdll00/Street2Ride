from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from street2ride import select
from street2ride.geo import METRES_PER_DEGREE as M, headings, read_gpx


def road(metres):
    """A route due north, one point every five metres."""
    return [dict(lat=35+i*5/M, lon=139.) for i in range(metres//5+1)]


def drive(first, last, *, step=3, aside=0., angle=0., name='a', at=0, author='someone'):
    return [dict(id=f'{at}{i:04d}', lat=35+m/M, lon=139+aside/M/.819, angle=angle, at=at*10**7+i*1000,
                 author=author, sequence=name, flat=True) for i, m in enumerate(range(first, last, step), 1)]


class Routes(unittest.TestCase):
    def read(self, text):
        with TemporaryDirectory() as folder:
            path = Path(folder)/'route.gpx'
            path.write_text(text)
            return read_gpx(path)

    def test_gpx_tracks_become_points_every_five_metres(self):
        spots = ''.join(f'<{{0}} lat="{35+m/M}" lon="139"/>' for m in (0, 3, 3, 12, 100.5))
        for tag in ('trkpt', 'rtept'):
            points = self.read('<gpx>'+spots.format(tag)+'</gpx>')
            self.assertEqual(len(points), 21)
            for i, p in enumerate(points):
                self.assertAlmostEqual((p['lat']-35)*M, 5*i, places=3)
            self.assertEqual(set(headings(points)), {0.})

    def test_routes_cross_the_date_line(self):
        points = self.read('<gpx><trkpt lat="0" lon="179.9999"/><trkpt lat="0" lon="-179.9999"/></gpx>')
        self.assertEqual(len(points), 5)
        self.assertTrue(all(abs(p['lon']) > 179.9 for p in points))
        self.assertAlmostEqual(headings(points)[2], 90)

    def test_unusable_routes_are_refused(self):
        for text in ('<gpx/>', '<gpx><trkpt lat="1" lon="1"/></gpx>',
                     '<gpx><trkpt lat="1" lon="1"/><trkpt lat="99" lon="1"/></gpx>'):
            with self.assertRaises(ValueError):
                self.read(text)


class Selection(unittest.TestCase):
    def spans(self, images):
        return [(round(r[0][0]), round(r[-1][0])) for r in select.choose(select.runs(images, road(600)))]

    def test_runs_need_forward_views_close_to_the_route(self):
        self.assertEqual(self.spans(drive(0, 100)), [(0, 99)])
        self.assertEqual(self.spans(drive(0, 100, angle=358)), [(0, 99)])
        for wrong in (dict(aside=12), dict(angle=180), dict(angle=40), dict(step=9), dict(author='../x')):
            self.assertEqual(self.spans(drive(0, 100, **wrong)), [], wrong)
        # Reversing past the same buildings is not a forward ride.
        images = drive(0, 100)
        for image, at in zip(images, reversed([i['at'] for i in images])):
            image['at'] = at
        self.assertEqual(self.spans(images), [])
        # A wait at a light repeats one place without ending the run.
        images = drive(0, 100)
        images.append(dict(images[10], id='99', at=images[10]['at']+300))
        self.assertEqual(self.spans(images), [(0, 99)])

    def test_longer_runs_win_and_others_fill_the_gaps(self):
        images = drive(0, 200, name='long', at=1)+drive(150, 300, name='late', at=2)+drive(400, 415, name='short', at=3)
        self.assertEqual(self.spans(images), [(0, 198), (198, 297)])

    def test_clips_share_their_boundary_photo(self):
        run = select.choose(select.runs(drive(0, 400), road(600)))[0]
        parts = select.cut(run)
        self.assertGreater(len(parts), 1)
        self.assertLessEqual(max(map(len, parts)), select.MAX_PHOTOS)
        self.assertEqual([p[-1] for p in parts[:-1]], [p[0] for p in parts[1:]])
        clip = select.manifest(parts[1], (300, 220), 304)
        self.assertRegex(select.key_of(clip), r'^\d{7}$')
        self.assertEqual((clip['centre'], clip['bottom']), ([300., 220.], 304))
        self.assertNotIn('bottom', select.manifest(parts[0]))


if __name__ == '__main__':
    unittest.main()
