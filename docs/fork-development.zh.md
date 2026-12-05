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

## 单独维护部署状态

当前 txcloud 服务运行 npm 分发包。推送这个 fork 不会替换该安装。未来部署源码版本需要构建发布产物、备份服务器并通过现有网站网关验收。

网站集成在个人网站工作区维护。服务器凭证、启动 token、SSH 配置以及真实账号与会话数据应保留在此公开仓库之外。本机运行数据放在 `.dsh-local/`。
