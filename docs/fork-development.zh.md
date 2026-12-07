# 在本机开发这个 fork

[English](fork-development.md) | 中文

本教程从源码运行个人 fork，并使用独立的本机凭证和会话。开发分支从 `dsh-v0.2.2-rc.5` 开始，与 txcloud 已安装运行时的版本一致。fork 保留官方 Git 历史和发布标签。

## 准备仓库

在编辑器中打开仓库根目录。使用 nvm 安装 Node，再选择 [.nvmrc](../.nvmrc) 记录的版本。[package.json](../package.json) 固定了 pnpm 版本。

```sh
nvm install
nvm use
npm install --global pnpm@11.28.5
pnpm install --frozen-lockfile
pnpm run build --serial
```

[上游开发指南](development.zh.md) 负责前置条件、构建步骤与检查说明。完整构建检查包、仓库脚本和测试的类型，不调用模型。

## 运行本机工作台

使用仓库内独立的 Harness home 和 agent 配置目录。这些目录保存本机凭证、设置与会话，已被 Git 忽略。

```sh
export DSH_HOME="$PWD/.dsh-local/home"
export DSH_AGENTS_HOME="$PWD/.dsh-local/agents"
pnpm dsh web --host 127.0.0.1 --port 13880
```

启动器打印启动地址并打开本机浏览器。在本机工作台登录 DeepSeek，或在设置中配置模型提供方。txcloud 的账号授权保留在 txcloud；本机开发需要独立登录或配置模型。

开发前端时，先停止上一个进程，再在同一终端运行：

```sh
pnpm run dev:web --skip-build --host 127.0.0.1 --port 13880
```

[开发指南](development.zh.md) 说明 watcher 与 Host 重建行为。单独构建会写入相同产物，需先停止 watcher。

## 在自己的 fork 维护改动

`origin` 指向个人 fork；`upstream` 指向官方仓库。`codex/local-development` 是个人开发基线，`master` 保留上游分支。每项功能使用新分支，创建 PR 时将个人开发基线设为目标。

```sh
git switch codex/local-development
git pull --ff-only origin codex/local-development
git switch -c codex/my-feature
```

完成改动后，运行 [AGENTS.md](../AGENTS.md) 要求的检查，再提交并将功能分支推送至 `origin`。仓库 pre-push hook 会运行 typecheck。[提交前工作流](../.agents/skills/dsh-pre-push-checks/SKILL.md) 负责选择行为检查。

使用 `git fetch upstream --tags` 获取官方更新；合并选定标签或 `upstream/master` 到功能分支前，先检查版本和迁移要求。fetch 不修改工作区文件。

[真实 DeepSeek API 工作流](../.github/workflows/e2e.yml) 在此 fork 中仅支持手动触发。触发前需配置仓库密钥 `DEEPSEEK_API_KEY_EXTERNAL`；缺少密钥会在预检查阶段失败。测试消耗 API 额度，与 txcloud 发布构建独立运行。

## 发布到 txcloud

推送提交后，从干净的仓库运行[发布命令](../scripts/fork-deploy/deploy.py)。本机配置位于 `.dsh-local/deploy.json`，也可通过 `DSH_DEPLOY_CONFIG` 指定。本机已具备配置；其他电脑需要独立配置已有 SSH 访问和 GitHub CLI 授权。

```sh
python3 scripts/fork-deploy/deploy.py publish
python3 scripts/fork-deploy/deploy.py status
```

命令选择 `HEAD`，触发 [Fork Linux release](../.github/workflows/fork-linux-release.yml)，等待 Linux 构建与独立 Web 检查，再通过本机 SSH 向服务器发送临时产物下载链接。服务器下载并校验提交和校验和。GitHub 授权留在本机。使用 `publish --commit <ref>` 发布其他已推送提交。单独 push 不发布；GitHub 不接收服务器 SSH 密钥。构建失败可在 Actions 检查。本机等待中断后，可用 `publish --run-id <successful-run-id>` 复用该提交的成功构建产物。

服务器先使用独立临时数据测试新版本，然后停服、备份服务器数据、切换版本目录、启动服务，并检查网站权限、资源与 WebSocket。上线检查失败会恢复上一版本及其备份。Session 或 SQLite 格式版本变化会阻止发布，需先明确迁移方案；版本号相同也不代表任意源码改动都兼容。

rollback 恢复上一版本和发布前的数据快照。该次发布后新增的数据会保留在独立恢复目录，但不会出现在恢复后的工作台。rollback 也可恢复中断的服务器切换；使用前先检查服务器任务日志。

```sh
python3 scripts/fork-deploy/deploy.py rollback
```

网站集成在个人网站工作区维护。服务器凭证、启动 token、SSH 配置以及真实账号与会话数据应保留在此公开仓库之外。本机运行数据放在 `.dsh-local/`。
