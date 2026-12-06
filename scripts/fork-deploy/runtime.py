"""Build a portable npm installation and verify its authenticated Web entry."""
import argparse
import hashlib
import html as html_lib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tarfile
import tempfile
import time
from urllib.parse import urlparse

ENTRY = Path('node_modules/@deepseek-ai/dsh/lib/bin.js')


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def read_manifest(tarball):
    with tarfile.open(tarball) as archive:
        with archive.extractfile('package/package.json') as stream:
            return json.load(stream)


def native_compatible(manifest):
    for key, selected in [('os', 'linux'), ('cpu', 'x64')]:
        values = manifest.get(key, [])
        if values and selected not in values and 'any' not in values:
            return False
    return True


def package_dependencies(packs, root):
    dependencies = {}
    for tarball in sorted(Path(packs).rglob('*.tgz')):
        manifest = read_manifest(tarball)
        if not native_compatible(manifest):
            continue
        name = manifest['name']
        if name in dependencies:
            raise ValueError('duplicate packed package: ' + name)
        for section in ['dependencies', 'optionalDependencies', 'peerDependencies']:
            if any(str(value).startswith('workspace:') for value in manifest.get(section, {}).values()):
                raise ValueError('unresolved workspace dependency: ' + name)
        dependencies[name] = 'file:' + tarball.relative_to(root).as_posix()
    for name in ['@deepseek-ai/dsh', '@deepseek-ai/cordis',
                 '@deepseek-ai/node-addon-system', '@deepseek-ai/node-addon-system-linux-x64']:
        if name not in dependencies:
            raise ValueError('missing packed runtime package: ' + name)
    return dependencies


def smoke(runtime, node, prefix=()):
    """Launch with private state, authenticate internally, and fetch HTML and assets."""
    runtime = Path(runtime).resolve()
    temporary = Path(tempfile.mkdtemp(prefix='dsh-release-smoke-'))
    process = None
    try:
        if prefix:
            shutil.chown(temporary, user='dsh', group='dsh')
        environment = dict(os.environ, DSH_HOME=str(temporary / 'home'),
                           DSH_AGENTS_HOME=str(temporary / 'agents'),
                           DSH_TELEMETRY_DISABLED='1')
        environment.pop('NODE_OPTIONS', None)
        environment.pop('NODE_PATH', None)
        log = temporary / 'startup.log'
        with log.open('w') as output:
            process = subprocess.Popen([*prefix, node, str(runtime / ENTRY), 'web',
                                        '--no-open', '--host', '127.0.0.1', '--port', '0'],
                                       cwd=runtime, env=environment, stdout=output,
                                       stderr=subprocess.STDOUT, start_new_session=True)
        endpoint = None
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError('release smoke exited before readiness; private log retained only during smoke')
            match = re.search(r'http://127\.0\.0\.1:\d+/\?token=[^\s\x1b]+', log.read_text(errors='replace'))
            if match:
                endpoint = urlparse(match.group())
                break
            time.sleep(0.25)
        if endpoint is None:
            raise RuntimeError('release smoke readiness timed out')
        connection = http.client.HTTPConnection('127.0.0.1', endpoint.port, timeout=15)
        try:
            connection.request('GET', '/?' + endpoint.query)
            response = connection.getresponse()
            cookies = [value.split(';', 1)[0] for key, value in response.getheaders()
                       if key.lower() == 'set-cookie' and value.startswith('dsh-auth-')]
            response.read()
            if response.status != 303 or len(cookies) != 1:
                raise RuntimeError('release smoke bootstrap exchange failed')
            connection.request('GET', '/', headers={'Cookie': cookies[0]})
            response = connection.getresponse()
            html = response.read().decode()
            if response.status != 200 or '<title>DeepSeek Harness</title>' not in html:
                raise RuntimeError('release smoke frontend unavailable')
            assets = re.findall(r'(?:src|href)="([^\"]+\.(?:js|css)[^\"]*)"', html)
            if not assets:
                raise RuntimeError('release smoke frontend has no assets')
            for asset in assets:
                asset = html_lib.unescape(asset)
                if asset.startswith(('http:', 'https:')):
                    continue
                connection.request('GET', '/' + asset.lstrip('./'), headers={'Cookie': cookies[0]})
                response = connection.getresponse()
                response.read()
                if response.status != 200:
                    raise RuntimeError('release smoke asset unavailable: ' + str(response.status) + ' ' + asset[:100])
        finally:
            connection.close()
        print('PASS isolated authenticated Web smoke')
    finally:
        if process is not None and process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=10)
        shutil.rmtree(temporary)


def source_formats(root):
    selected = {
        'session': ('packages/core/session/src/types.ts', 'SESSION_FORMAT_VERSION'),
        'storage': ('packages/storage/storage-sqlite/src/schema.ts', 'STORAGE_SQLITE_SCHEMA_VERSION'),
        'session_query': ('packages/session-query/session-query-sqlite/src/schema.ts', 'SESSION_QUERY_SQLITE_SCHEMA_VERSION'),
    }
    formats = {}
    for name, (filename, constant) in selected.items():
        match = re.search(r'export const ' + constant + r'\s*=\s*(\d+)', (root / filename).read_text())
        if match is None:
            raise ValueError('cannot identify persistence format: ' + constant)
        formats[name] = int(match.group(1))
    return formats


def build(packs, output):
    if os.uname().sysname != 'Linux' or os.uname().machine != 'x86_64':
        raise RuntimeError('release build requires Linux x86_64')
    root = Path.cwd().resolve()
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix='dsh-installed-release-') as directory:
        runtime = Path(directory) / 'runtime'
        runtime.mkdir()
        shutil.copytree(Path(packs), runtime / 'packs')
        dependencies = package_dependencies(runtime / 'packs', runtime)
        manifest = {'name': 'personal-dsh-release', 'private': True, 'version': '0.0.0',
                    'dependencies': dependencies,
                    'allowScripts': {'@deepseek-ai/dsh-subprocess-local': True, 'koffi': True,
                                     'node-pty': True, 'protobufjs': True, 'esbuild': True}}
        (runtime / 'package.json').write_text(json.dumps(manifest, indent=2) + '\n')
        subprocess.run(['npm', 'install', '--omit=dev', '--no-audit', '--no-fund'], cwd=runtime, check=True)
        node = shutil.which('node')
        version = subprocess.check_output([node, str(runtime / ENTRY), '--version'], cwd=runtime, text=True).strip()
        expected = json.loads((root / 'package.json').read_text())['version']
        if version != expected:
            raise RuntimeError('installed CLI version differs from source version')
        smoke(runtime, node)
        metadata = {'format': 1, 'commit': commit, 'version': version, 'platform': 'linux-x64',
                    'node': subprocess.check_output([node, '--version'], text=True).strip(),
                    'persistence': source_formats(root), 'packages': len(dependencies)}
        (runtime / 'release.json').write_text(json.dumps(metadata, indent=2) + '\n')
        archive = output / 'runtime.tar.gz'
        with tarfile.open(archive, 'w:gz') as tar:
            tar.add(runtime, arcname='runtime')
        (output / 'release.json').write_text(json.dumps(metadata, indent=2) + '\n')
        (output / 'SHA256SUMS').write_text(digest(archive) + '  runtime.tar.gz\n')
        print('PASS portable release built: ' + commit + ' (' + version + ')')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    command = sub.add_parser('build')
    command.add_argument('--packs', required=True)
    command.add_argument('--output', required=True)
    options = parser.parse_args()
    build(options.packs, options.output)
