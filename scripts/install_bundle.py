"""Entry point for the verified archive's command-line installer."""
import tempfile
from pathlib import Path

from mdpreview_core.release import install_named_bundle, verify_bundle
from scripts.install_update import _selfcheck


def install(source, destination):
    source, destination = Path(source), Path(destination)
    version = verify_bundle(source)
    with tempfile.TemporaryDirectory(prefix='mdcanvas-install-check-') as temporary:
        _selfcheck(source, temporary)
        install_named_bundle(source, destination,
                             lambda app: verify_bundle(app, expected_version=version),
                             lambda app: None, lambda app: True)
