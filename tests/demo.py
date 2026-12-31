"""Render the computer-drawn street: python tests/demo.py FOLDER"""
import json
from pathlib import Path
import sys

from street2ride.cli import main
from street import drive, gpx

if __name__ == '__main__':
    folder = Path(sys.argv[1])
    images = drive(folder/'photos', count=21)
    gpx(folder/'route.gpx', 70)
    (folder/'images.json').write_text(json.dumps(images))
    for step in ('survey', 'render', 'export'):
        main([step, str(folder/'route.gpx'), str(folder), '--lang', 'en'])
