#!/usr/bin/env python3
"""Build and run the full document app in an isolated, disposable app bundle."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
profile = Path(os.environ.get('MDPREVIEW_PREVIEW_DATA_DIR') or
               Path.home() / 'Library/Application Support/mdPreview Native Preview')
print('Preview profile (retained separately from the installed app):', profile, flush=True)
with tempfile.TemporaryDirectory(prefix='mdpreview-native-preview-') as temporary:
    session = Path(temporary)
    environment = dict(os.environ, MDPREVIEW_BUILD_DIR=str(session/'build'),
                       MDPREVIEW_DIST_DIR=str(session/'dist'))
    app = session/'dist/mdPreview.app'
    child = None
    try:
        subprocess.run(['bash', 'scripts/build.sh'], cwd=root, env=environment, check=True)
        environment.update(MDPREVIEW_DATA_DIR=str(profile), MDPREVIEW_DISABLE_UPDATES='1')
        child = subprocess.Popen([str(app/'Contents/MacOS/mdPreview'), *sys.argv[1:]],
                                 cwd=root, env=environment)
        raise SystemExit(child.wait())
    finally:
        if child is not None and child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        subprocess.run(['/System/Library/Frameworks/CoreServices.framework/Frameworks/'
                        'LaunchServices.framework/Support/lsregister', '-u', str(app)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
