"""Publish a selected GitHub commit through a Linux build and existing SSH."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import time
import uuid


def capture(args, **options):
    return subprocess.check_output(args, text=True, **options).strip()


def run(args, **options):
    subprocess.run(args, check=True, **options)


def wait_build(repo, branch, commit, request):
    run(['gh', 'workflow', 'run', 'fork-linux-release.yml', '-R', repo, '--ref', branch,
         '-f', 'commit=' + commit, '-f', 'request_id=' + request])
    deadline = time.monotonic() + 90
    run_id = None
    while time.monotonic() < deadline:
        runs = json.loads(capture(['gh', 'api', 'repos/' + repo + '/actions/workflows/fork-linux-release.yml/runs?per_page=30']))
        found = [item for item in runs['workflow_runs'] if item['display_title'] == 'Linux release ' + request]
        if len(found) == 1:
            run_id = found[0]['id']
            print('Build: ' + found[0]['html_url'], flush=True)
            break
        time.sleep(2)
    if run_id is None:
        raise RuntimeError('could not locate the requested build; inspect GitHub Actions before retrying')
    deadline = time.monotonic() + 50 * 60
    while time.monotonic() < deadline:
        value = json.loads(capture(['gh', 'api', 'repos/' + repo + '/actions/runs/' + str(run_id)]))
        if value['status'] == 'completed':
            if value['conclusion'] != 'success':
                raise RuntimeError('Linux release failed: ' + value['html_url'])
            return run_id
        print('Linux build: ' + value['status'], flush=True)
        time.sleep(20)
    raise RuntimeError('Linux build exceeded local waiting budget; inspect Actions')


def ssh(config, arguments):
    command = shlex.join(arguments)
    return ['ssh', '-F', config['ssh_config'], config['ssh_host'], command]


def publish(config, commit, run_id=None):
    repo = config['repository']
    if run_id is None:
        run_id = wait_build(repo, config['workflow_branch'], commit, uuid.uuid4().hex)
    else:
        value = json.loads(capture(['gh', 'api', 'repos/' + repo + '/actions/runs/' + str(run_id)]))
        if (value['conclusion'] != 'success' or value['path'] != '.github/workflows/fork-linux-release.yml'):
            raise RuntimeError('selected build is not a successful Linux release workflow')
    with tempfile.TemporaryDirectory(prefix='dsh-deployment-') as directory:
        destination = Path(directory)
        run(['gh', 'run', 'download', str(run_id), '-R', repo, '-n', 'dsh-linux-release', '-D', directory])
        metadata = json.loads((destination / 'release.json').read_text())
        if metadata['commit'] != commit:
            raise RuntimeError('downloaded build does not match the selected commit')
        archive = destination / 'runtime.tar.gz'
        checksum = hashlib.sha256()
        with archive.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                checksum.update(chunk)
        digest = checksum.hexdigest()
        if (destination / 'SHA256SUMS').read_text().strip() != digest + '  runtime.tar.gz':
            raise RuntimeError('downloaded release checksum mismatch')
        remote = capture(ssh(config, ['mktemp', '-d', '/opt/deepseek-harness/.upload-XXXXXXXX']))
        print('Uploading verified release: ' + commit, flush=True)
        run(['scp', '-F', config['ssh_config'], str(archive),
             config['ssh_host'] + ':' + remote + '/runtime.tar.gz'])
        # A remote tmux job keeps an accepted deployment alive across SSH disconnects.
        job = 'dsh-publish-' + uuid.uuid4().hex[:12]
        deploy_command = ['python3', config['server_tool'], '--config', config['server_config'], 'deploy',
                          '--archive', remote + '/runtime.tar.gz', '--sha256', digest, '--commit', commit]
        runner = ('set +e\n' + shlex.join(deploy_command) + ' > ' + shlex.quote(remote + '/deploy.log')
                  + ' 2>&1\nresult=$?\nprintf "%s\\n" "$result" > ' + shlex.quote(remote + '/exit-code') + '\n')
        script = destination / 'deploy.sh'
        script.write_text(runner)
        run(['scp', '-F', config['ssh_config'], str(script), config['ssh_host'] + ':' + remote + '/deploy.sh'])
        run(ssh(config, ['tmux', 'new-session', '-d', '-s', job, 'bash ' + shlex.quote(remote + '/deploy.sh')]))
        print('Server job: ' + job + '; log: ' + remote + '/deploy.log', flush=True)
        deadline = time.monotonic() + 10 * 60
        while time.monotonic() < deadline:
            result = capture(ssh(config, ['bash', '-c',
                             'if test -f ' + shlex.quote(remote + '/exit-code') + '; then cat '
                             + shlex.quote(remote + '/exit-code') + '; else echo running; fi']))
            if result != 'running':
                run(ssh(config, ['cat', remote + '/deploy.log']))
                if result != '0':
                    raise RuntimeError('server deployment failed; inspect retained log: ' + remote + '/deploy.log')
                run(ssh(config, ['rm', '-f', remote + '/runtime.tar.gz']))
                return
            print('Server deployment: running', flush=True)
            time.sleep(5)
        raise RuntimeError('server job still running; inspect retained log before starting another deployment')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', default=os.environ.get('DSH_DEPLOY_CONFIG', '.dsh-local/deploy.json'))
    sub = parser.add_subparsers(dest='command', required=True)
    command = sub.add_parser('publish')
    command.add_argument('--commit', default='HEAD')
    command.add_argument('--run-id', type=int)
    sub.add_parser('status')
    sub.add_parser('rollback')
    options = parser.parse_args()
    if not options.config:
        parser.error('set DSH_DEPLOY_CONFIG or pass --config with your local SSH deployment config')
    config = json.loads(Path(options.config).expanduser().read_text())
    if options.command == 'publish':
        commit = capture(['git', 'rev-parse', options.commit + '^{commit}'])
        if capture(['git', 'status', '--porcelain']):
            raise RuntimeError('commit or stash worktree changes before publishing')
        run(['gh', 'api', 'repos/' + config['repository'] + '/commits/' + commit,
             '--jq', '.sha'], stdout=subprocess.DEVNULL)
        publish(config, commit, options.run_id)
    else:
        run(ssh(config, ['python3', config['server_tool'], '--config', config['server_config'], options.command]))


if __name__ == '__main__':
    main()
