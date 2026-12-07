# Develop this fork locally

English | [中文](fork-development.zh.md)

This tutorial runs the personal fork from source with separate local credentials and sessions. The development branch starts at `dsh-v0.2.2-rc.5`, matching the installed txcloud runtime version. The fork retains the official Git history and release tags.

## Prepare the checkout

Open the repository root in your editor. Install Node with nvm, then select the version recorded in [.nvmrc](../.nvmrc). The repository pins pnpm in [package.json](../package.json).

```sh
nvm install
nvm use
npm install --global pnpm@11.28.5
pnpm install --frozen-lockfile
pnpm run build --serial
```

The [upstream development guide](development.md) owns prerequisites, build stages and checks. A complete build checks packages, repository scripts and tests; it does not call a model.

## Run the local workbench

Use a repository-local Harness home and agent configuration directory. These directories hold local credentials, settings and sessions and are ignored by Git.

```sh
export DSH_HOME="$PWD/.dsh-local/home"
export DSH_AGENTS_HOME="$PWD/.dsh-local/agents"
pnpm dsh web --host 127.0.0.1 --port 13880
```

The launcher prints a startup URL and opens the local browser. Sign in to DeepSeek from this local workbench, or configure a model provider in settings. The txcloud account grant remains on txcloud; local development requires its own login or model configuration.

For frontend development, stop the previous process and run the following command in the same terminal:

```sh
pnpm run dev:web --skip-build --host 127.0.0.1 --port 13880
```

The [development guide](development.md) describes the watcher and Host rebuild behavior. Stop the watcher before a separate build writes the same artifacts.

## Keep changes on your fork

`origin` points to your personal fork; `upstream` points to the official repository. `codex/local-development` is the personal development base, while `master` retains the upstream branch. Use a new branch for each feature and target the personal development base when opening a pull request.

```sh
git switch codex/local-development
git pull --ff-only origin codex/local-development
git switch -c codex/my-feature
```

After making changes, run the checks required by [AGENTS.md](../AGENTS.md), commit and push the feature branch to `origin`. The repository pre-push hook runs typecheck. Read [the pre-push workflow](../.agents/skills/dsh-pre-push-checks/SKILL.md) for selecting behavior checks.

Fetch official updates with `git fetch upstream --tags`; inspect their version and migration requirements before merging a selected tag or `upstream/master` into a feature branch. Fetching does not change the working tree.

The [real DeepSeek API workflow](../.github/workflows/e2e.yml) is manual-only in this fork. Configure the repository secret `DEEPSEEK_API_KEY_EXTERNAL` before dispatching it; a missing key fails preflight. Its tests consume API quota and run independently of the txcloud release build.

## Publish to txcloud

Run the [deployment command](../scripts/fork-deploy/deploy.py) from a clean checkout after pushing your commit. Its local configuration is `.dsh-local/deploy.json`, or the path in `DSH_DEPLOY_CONFIG`. This machine has that configuration; other machines need their own existing SSH access and GitHub CLI authorization.

```sh
python3 scripts/fork-deploy/deploy.py publish
python3 scripts/fork-deploy/deploy.py status
```

The command selects `HEAD`, triggers [Fork Linux release](../.github/workflows/fork-linux-release.yml), waits for the Linux build and isolated Web smoke, and sends a temporary artifact download URL to the server over local SSH. The server downloads and verifies the commit and checksum. GitHub authorization stays local. Use `publish --commit <ref>` for another pushed commit. Push alone does not deploy; GitHub receives no server SSH key. A failed build can be inspected in Actions. After a local interruption, `publish --run-id <successful-run-id>` reuses its artifact for the selected commit.

The server first tests the release with separate temporary state. It then stops the service, backs up server state, switches its version directory, starts the service and runs website admission, assets and WebSocket checks. Activation failure restores the previous release and its backup. A changed Session or SQLite schema version blocks deployment and needs an explicit migration plan; equal version numbers do not establish compatibility for arbitrary source changes.

Use rollback to restore the previous release and its pre-deployment data snapshot. Data created after that deployment is retained in a separate recovery directory, but is absent from the restored workbench. Rollback also recovers an interrupted server switch; inspect the server job log before using it.

```sh
python3 scripts/fork-deploy/deploy.py rollback
```

The website integration is maintained in the website workspace. Keep server credentials, startup tokens, SSH configuration and live account/session data outside this public repository. Local runtime data belongs under `.dsh-local/`.
