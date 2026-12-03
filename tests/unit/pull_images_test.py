import shutil
from pathlib import Path

import obsah
import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def playbooks(tmp_path):
    playbooks_path = tmp_path / 'src' / 'playbooks'
    shutil.copytree(
        REPOSITORY_ROOT / 'src' / 'playbooks',
        playbooks_path,
        ignore=shutil.ignore_patterns('_vendor_overrides'),
    )
    return playbooks_path


@pytest.fixture
def satellite_overrides(playbooks):
    shutil.copytree(
        REPOSITORY_ROOT / 'vendor_overrides' / 'satellite',
        playbooks / '_vendor_overrides',
    )


@pytest.fixture
def state(tmp_path):
    state_path = tmp_path / 'state'
    state_path.mkdir()
    return state_path


@pytest.fixture
def parser_factory(monkeypatch, playbooks, state):
    monkeypatch.setenv('OBSAH_DATA', str(playbooks.parent))
    monkeypatch.setenv('OBSAH_STATE', str(state))
    monkeypatch.setenv('OBSAH_PERSIST_PARAMS', 'true')
    return lambda: obsah.obsah_argument_parser(obsah.ApplicationConfig, targets=[])


@pytest.fixture
def parser(parser_factory):
    return parser_factory()


@pytest.mark.parametrize(
    'command,flavor',
    [('deploy', 'katello'), ('deploy-proxy', 'foreman-proxy-content')],
)
def test_pull_images_accepts_community_deployment_flavor(parser, command, flavor):
    assert parser.parse_args([command, '--flavor', flavor]).flavor == flavor
    assert parser.parse_args(['pull-images', '--flavor', flavor]).flavor == flavor


@pytest.mark.usefixtures('satellite_overrides')
@pytest.mark.parametrize(
    'command,flavor',
    [('deploy', 'satellite'), ('deploy-proxy', 'capsule')],
)
def test_pull_images_accepts_vendor_deployment_flavor(parser, command, flavor):
    assert parser.parse_args([command, '--flavor', flavor]).flavor == flavor
    assert parser.parse_args(['pull-images', '--flavor', flavor]).flavor == flavor


@pytest.mark.parametrize('flavor', ['satellite', 'capsule'])
def test_pull_images_rejects_vendor_flavor_without_overrides(parser, flavor, capsys):
    with pytest.raises(SystemExit) as exc_info:
        parser.parse_args(['pull-images', '--flavor', flavor])

    assert exc_info.value.code == 2
    assert 'invalid choice' in capsys.readouterr().err


@pytest.mark.usefixtures('satellite_overrides')
def test_pull_images_accepts_iop_with_satellite(parser):
    args = parser.parse_args(
        ['pull-images', '--flavor', 'satellite', '--add-feature', 'iop']
    )

    assert args.flavor == 'satellite'
    assert 'iop' in args.features


def test_pull_images_uses_persisted_flavor(parser_factory, state):
    (state / 'parameters.yaml').write_text(
        'flavor: foreman-proxy-content\n',
        encoding='utf-8',
    )

    parser = parser_factory()
    assert parser.parse_args(['pull-images']).flavor == 'foreman-proxy-content'
    assert parser.parse_args(['pull-images', '--flavor', 'katello']).flavor == 'katello'
