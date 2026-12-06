"""Install, switch, verify and restore releases using a root-owned server config."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import uuid

from runtime import ENTRY, digest, smoke


def atomic_json(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + '.tmp-' + uuid.uuid4().hex)
    temporary.write_text(json.dumps(value, indent=2) + '\n')
    temporary.chmod(0o600)
    os.replace(temporary, path)


def set_current(current, target):
    current = Path(current)
    temporary = current.with_name(current.name + '.tmp-' + uuid.uuid4().hex)
    temporary.symlink_to(Path(target).resolve(), target_is_directory=True)
    os.replace(temporary, current)


def validate_archive(archive):
    """Reject traversal, external links, duplicate entries and non-file payloads."""
    members = archive.getmembers()
    paths = set()
    links = set()
    for member in members:
        path = PurePosixPath(member.name)
        if path.is_absolute() or '..' in path.parts or not path.parts or path.parts[0] != 'runtime':
            raise ValueError('archive path escapes runtime')
        if str(path) in paths:
            raise ValueError('duplicate archive path')
        paths.add(str(path))
        if not (member.isfile() or member.isdir() or member.issym() or member.islnk()):
            raise ValueError('unsupported archive entry')
        if member.mode & 0o6000:
            raise ValueError('privileged archive mode')
        if member.issym() or member.islnk():
            target = PurePosixPath(member.linkname)
            if target.is_absolute():
                raise ValueError('absolute archive link')
            base = list(path.parent.parts) if member.issym() else []
            for component in target.parts:
                if component == '..':
                    if len(base) <= 1:
                        raise ValueError('archive link escapes runtime')
                    base.pop()
                elif component != '.':
                    base.append(component)
            if not base or base[0] != 'runtime':
                raise ValueError('archive link escapes runtime')
            links.add(path)
    for member in members:
        if any(parent in links for parent in PurePosixPath(member.name).parents):
            raise ValueError('archive writes through link')
    return members


@contextmanager
def deployment_lock(root):
    with (Path(root) / 'deployment.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError('another release or rollback is running') from error
        yield


def validate_metadata(metadata, commit=None):
    if metadata.get('format') != 1 or metadata.get('platform') != 'linux-x64':
        raise ValueError('unsupported release manifest')
    if not re.fullmatch('[0-9a-f]{40}', metadata.get('commit', '')):
        raise ValueError('release manifest has invalid commit')
    if commit is not None and metadata['commit'] != commit:
        raise ValueError('release commit differs from requested commit')
    if not re.fullmatch(r'\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?', metadata.get('version', '')):
        raise ValueError('release manifest has invalid version')
    formats = metadata.get('persistence', {})
    if set(formats) != {'session', 'storage', 'session_query'} or any(type(v) is not int for v in formats.values()):
        raise ValueError('release manifest has invalid persistence versions')


def prepare(config, archive, expected_hash, commit):
    if not re.fullmatch('[0-9a-f]{64}', expected_hash) or digest(archive) != expected_hash:
        raise ValueError('release archive checksum mismatch')
    root = Path(config['root'])
    releases = root / 'releases'
    destination = releases / ('git-' + commit)
    if destination.exists():
        metadata = json.loads((destination / 'release.json').read_text())
        validate_metadata(metadata, commit)
        if (destination / 'archive.sha256').read_text().strip() != expected_hash:
            raise ValueError('installed commit was built from different bytes; use a new commit')
        smoke(destination, config['node'], ('runuser', '-u', 'dsh', '--'))
        return destination, metadata
    with tempfile.TemporaryDirectory(prefix='.release-staging-', dir=releases) as staging:
        Path(staging).chmod(0o755)
        with tarfile.open(archive) as tar:
            members = validate_archive(tar)
            tar.extractall(staging, members=members)
        runtime = Path(staging) / 'runtime'
        metadata = json.loads((runtime / 'release.json').read_text())
        validate_metadata(metadata, commit)
        for directory, subdirectories, files in os.walk(runtime, followlinks=False):
            for name in subdirectories + files:
                path = Path(directory) / name
                if not path.is_symlink():
                    os.chown(path, 0, 0)
        runtime.chmod(0o755)
        os.chown(runtime, 0, 0)
        smoke(runtime, config['node'], ('runuser', '-u', 'dsh', '--'))
        installed = subprocess.check_output([config['node'], str(runtime / ENTRY), '--version'], text=True).strip()
        if installed != metadata['version']:
            raise RuntimeError('installed release version mismatch')
        (runtime / 'archive.sha256').write_text(expected_hash + '\n')
        os.rename(runtime, destination)
    print('PASS release prepared: ' + commit)
    return destination, metadata


def wait_ready(config):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if Path(config['token_file']).is_file():
            subprocess.run(['python3', config['check']], check=True, timeout=180)
            return
        time.sleep(0.5)
    raise RuntimeError('service readiness timed out')


def stop(config):
    subprocess.run(['systemctl', 'stop', config['service']], check=True, timeout=45)


def start(config):
    subprocess.run(['systemctl', 'start', config['service']], check=True, timeout=45)
    wait_ready(config)


def backup_state(config, previous, selected):
    timestamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    backup = Path(config['backups']) / (timestamp + '-' + uuid.uuid4().hex[:10])
    backup.mkdir(parents=True, mode=0o700)
    with tarfile.open(backup / 'state.tar.gz', 'w:gz') as archive:
        archive.add(config['state'], arcname='state')
    atomic_json(backup / 'transaction.json', {'previous': str(previous), 'selected': str(selected)})
    return backup


def restore_state(config, backup):
    state = Path(config['state'])
    parent = state.parent
    with tempfile.TemporaryDirectory(prefix='.dsh-restore-', dir=parent) as temporary:
        with tarfile.open(Path(backup) / 'state.tar.gz') as archive:
            archive.extractall(temporary, numeric_owner=True)
        preserved = parent / ('.dsh-failed-state-' + uuid.uuid4().hex)
        os.rename(state, preserved)
        try:
            os.rename(Path(temporary) / 'state', state)
        except BaseException:
            os.rename(preserved, state)
            raise
    print('Retained pre-restore state at ' + str(preserved))


def activate(config, selected, metadata):
    root = Path(config['root'])
    current = root / 'current'
    previous = current.resolve(strict=True)
    if previous == Path(selected).resolve():
        wait_ready(config)
        print('ALREADY DEPLOYED ' + metadata['commit'])
        return
    previous_manifest = previous / 'release.json'
    formats = (json.loads(previous_manifest.read_text())['persistence'] if previous_manifest.exists()
               else config['legacy_persistence'])
    if formats != metadata['persistence']:
        raise ValueError('persistence version changed; deployment requires an explicit migration plan')
    stop(config)
    try:
        backup = backup_state(config, previous, selected)
    except BaseException:
        start(config)
        raise
    atomic_json(root / 'transaction.json', {'status': 'switching', 'previous': str(previous),
                                         'selected': str(selected), 'backup': str(backup)})
    try:
        set_current(current, selected)
        start(config)
    except BaseException:
        stop(config)
        set_current(current, previous)
        restore_state(config, backup)
        start(config)
        atomic_json(root / 'transaction.json', {'status': 'restored', 'current': str(previous),
                                             'failed': str(selected), 'backup': str(backup)})
        print('RESTORED previous release and state after failed activation')
        raise
    atomic_json(root / 'transaction.json', {'status': 'active', 'current': str(selected),
                                         'previous': str(previous), 'backup': str(backup),
                                         'commit': metadata['commit']})
    print('DEPLOYED ' + metadata['commit'])


def status(config):
    current = (Path(config['root']) / 'current').resolve(strict=True)
    manifest = current / 'release.json'
    value = json.loads(manifest.read_text()) if manifest.exists() else {'version': 'legacy-npm'}
    value['directory'] = str(current)
    value['service'] = subprocess.check_output(['systemctl', 'is-active', config['service']], text=True).strip()
    print(json.dumps(value, indent=2))


def rollback(config):
    root = Path(config['root'])
    transaction = json.loads((root / 'transaction.json').read_text())
    if transaction['status'] == 'switching':
        stop(config)
        set_current(root / 'current', transaction['previous'])
        restore_state(config, transaction['backup'])
        start(config)
        atomic_json(root / 'transaction.json', {'status': 'recovered',
                                             'current': transaction['previous'],
                                             'backup': transaction['backup']})
        print('RECOVERED interrupted deployment using its pre-deployment state')
        return
    if transaction['status'] != 'active':
        raise ValueError('no successful release is available to roll back')
    previous = Path(transaction['previous'])
    backup = Path(transaction['backup'])
    stop(config)
    try:
        safety = backup_state(config, root / 'current', previous)
    except BaseException:
        start(config)
        raise
    try:
        set_current(root / 'current', previous)
        restore_state(config, backup)
        start(config)
    except BaseException:
        stop(config)
        set_current(root / 'current', transaction['current'])
        restore_state(config, safety)
        start(config)
        raise
    atomic_json(root / 'transaction.json', {'status': 'rolled-back', 'current': str(previous),
                                         'backup': str(backup), 'safety_backup': str(safety)})
    print('ROLLED BACK release and its pre-deployment state')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    sub = parser.add_subparsers(dest='command', required=True)
    command = sub.add_parser('deploy')
    command.add_argument('--archive', required=True)
    command.add_argument('--sha256', required=True)
    command.add_argument('--commit', required=True)
    sub.add_parser('status')
    sub.add_parser('rollback')
    options = parser.parse_args()
    config = json.loads(Path(options.config).read_text())
    if options.command == 'status':
        status(config)
    else:
        if os.geteuid() != 0:
            raise RuntimeError('deployment must run as root using the existing SSH connection')
        with deployment_lock(config['root']):
            if options.command == 'rollback':
                rollback(config)
            else:
                transaction = Path(config['root']) / 'transaction.json'
                if transaction.exists() and json.loads(transaction.read_text())['status'] == 'switching':
                    raise RuntimeError('interrupted deployment requires rollback recovery before another release')
                if not re.fullmatch('[0-9a-f]{40}', options.commit):
                    raise ValueError('expected full Git commit')
                selected, metadata = prepare(config, Path(options.archive), options.sha256, options.commit)
                activate(config, selected, metadata)
