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

## Keep deployment state separate

The current txcloud service runs the npm distribution. Pushing this fork does not replace that installation. A future source deployment needs a built release, server backup and validation through the existing website gateway.

The website integration is maintained in the website workspace. Keep server credentials, startup tokens, SSH configuration and live account/session data outside this public repository. Local runtime data belongs under `.dsh-local/`.
