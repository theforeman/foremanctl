import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROLES = Path(__file__).resolve().parents[2] / 'src' / 'roles'


@pytest.fixture
def storage(tmp_path):
    pulp = tmp_path / 'pulp'
    (pulp / 'media' / 'exports').mkdir(parents=True)
    (pulp / 'media' / 'exports' / 'excluded').touch()
    for name in ('database_fields.symmetric.key', 'django_secret_key', 'media/base'):
        (pulp / name).write_text(name)
    (tmp_path / 'backup').mkdir()
    return pulp


def run_backup(storage, *, online=True, volume_size=''):
    root = storage.parent
    play = [{
        'hosts': 'localhost', 'gather_facts': False, 'connection': 'local',
        'vars': {'backup_online': online, 'backup_pulp_storage_path': str(storage),
                 'backup_dir_full': str(root / 'backup'), 'tar_volume_size': volume_size,
                 'backup_pulp_consistency_retry_delay': 0},
        'tasks': [{'ansible.builtin.include_role': {'name': 'backup', 'tasks_from': 'pulp_content'}}],
    }]
    playbook = root / 'backup.yml'
    playbook.write_text(yaml.safe_dump(play))
    return subprocess.run(
        ['ansible-playbook', '-i', 'localhost,', str(playbook)], capture_output=True, text=True, timeout=60,
        env=os.environ | {'ANSIBLE_ROLES_PATH': str(ROLES), 'PATH': f"{root}:{os.environ['PATH']}"},
    )


def wrap_tar(storage, after_tar):
    wrapper = storage.parent / 'tar'
    wrapper.write_text(f'#!/bin/sh\n{shutil.which("tar")} "$@" || exit $?\necho tar >> ../calls\n{after_tar}\n')
    wrapper.chmod(0o755)


@pytest.mark.parametrize('volume_size', ['', '100'], ids=['single', 'split'])
def test_retry_preserves_incremental_snapshot(storage, volume_size):
    backup = storage.parent / 'backup'
    base = run_backup(storage, online=False)
    assert base.returncode == 0, base.stdout + base.stderr
    (backup / 'pulp-content.tar.gz').unlink()
    (storage / 'media' / 'first').write_text('before backup')
    wrap_tar(storage, 'printf "%s\\n" ../backup/.pulp-* >> ../stages\n'
                      'test -e media/second || echo changed > media/second')

    result = run_backup(storage, volume_size=volume_size)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (storage.parent / 'calls').read_text().splitlines() == ['tar', 'tar']
    # Each attempt saw only its own staging directory.
    stages = (storage.parent / 'stages').read_text().splitlines()
    assert len(stages) == 2 and stages[0] != stages[1]
    assert not list(backup.glob('.pulp-*'))
    parts = sorted(backup.glob('pulp-content.tar.gz*'))
    if volume_size:
        assert len(parts) > 1
    else:
        assert parts == [backup / 'pulp-content.tar.gz']
    archive = b''.join(part.read_bytes() for part in parts)
    members = subprocess.check_output(['tar', '-tzf', '-'], input=archive).decode().splitlines()
    assert {'media/first', 'media/second'}.issubset(members)
    assert 'media/base' not in members
    assert 'media/exports/excluded' not in members


@pytest.mark.parametrize('change', ['mktemp media/change-XXXXXXXX > /dev/null', 'exit 1'], ids=['mtime', 'tar'])
@pytest.mark.parametrize('volume_size', ['', '100'], ids=['single', 'split'])
def test_exhaustion_discards_all_attempts(storage, change, volume_size):
    backup = storage.parent / 'backup'
    wrap_tar(storage, change)
    result = run_backup(storage, volume_size=volume_size)
    assert result.returncode != 0
    assert 'Pulp content changed while archiving on all 3 attempts' in result.stdout
    assert (storage.parent / 'calls').read_text().splitlines() == ['tar'] * 3
    assert list(backup.iterdir()) == []


@pytest.mark.parametrize(('failure', 'online', 'status'), [
    ('missing_key', True, None), ('tar', True, 2), ('split', True, 1), ('tar', False, 1),
])
def test_hard_error_discards_attempt(storage, failure, online, status):
    backup = storage.parent / 'backup'
    base = run_backup(storage)
    assert base.returncode == 0, base.stdout + base.stderr
    snapshot = (backup / 'pulp.snar').read_bytes()
    (backup / 'pulp-content.tar.gz').unlink()
    if failure == 'missing_key':
        (storage / 'database_fields.symmetric.key').unlink()
    else:
        wrapper = storage.parent / failure
        wrapper.write_text(f'#!/bin/sh\necho failed >> ../calls\nexit {status}\n')
        wrapper.chmod(0o755)

    result = run_backup(storage, volume_size='100' if failure == 'split' else '', online=online)
    assert result.returncode != 0
    assert list(backup.iterdir()) == [backup / 'pulp.snar']
    assert (backup / 'pulp.snar').read_bytes() == snapshot
    if failure != 'missing_key':
        assert (storage.parent / 'calls').read_text().splitlines() == ['failed']
