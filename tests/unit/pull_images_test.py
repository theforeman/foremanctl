import shutil
from pathlib import Path

import obsah

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def test_pull_images_accepts_flavor(monkeypatch, tmp_path):
    # This check only needs the option from the community metadata.
    playbooks = tmp_path / 'src' / 'playbooks'
    shutil.copytree(
        REPOSITORY_ROOT / 'src' / 'playbooks',
        playbooks,
        ignore=shutil.ignore_patterns('_vendor_overrides'),
    )
    monkeypatch.setenv('OBSAH_DATA', str(playbooks.parent))
    monkeypatch.setenv('OBSAH_STATE', str(tmp_path))
    parser = obsah.obsah_argument_parser(obsah.ApplicationConfig, targets=[])

    assert parser.parse_args(['pull-images', '--flavor', 'katello']).flavor == 'katello'
