# 技能扬弃 Sublation V6.0

用可核对的证据决定一个技能该保留什么、改什么，以及何时可以替换正式版。V6.0 整合项目四方群聊，保留 V5.5 的任务分级方法、V5.0 的动态席位面板、影子路由和默认关闭的唤醒意图。按 [MIT](LICENSE) 发布。

## 安装

从 [v6.0.0 发行页](https://github.com/Sven-Mirana/sublation/releases/tag/v6.0.0) 下载完整 ZIP，解压后将唯一顶层目录 `skill-sublation` 放入目标宿主的技能目录。如已有同名版本，先备份并对照本地改动。重新载入技能后查询版本。仅安装不会启动群聊、注册常驻任务或修改其他技能。

Claude Code 用户可在 [插件市场仓库](https://github.com/Sven-Mirana/skill-plugins) 安装对应的独立插件。用 `/sublation:sublation status` 查询状态，用 `/sublation:sublation chat` 指定群聊操作与项目路径。

```text
/plugin install sublation --marketplace Sven-Mirana/skill-plugins
```

## 第一次使用

| 目标 | 操作 |
| --- | --- |
| 评估一个技能 | 指定技能和需要改进的场景。先整理观测、基线和候选，再按批准范围替换 |
| 建群协作 | 指定项目目录和成员，新群先确认分工。重启原群保留原分工 |
| 查看群聊 | 首页提供项目群聊、找回窗口、原话影子、双窗接手。旧页面仍可从 `/classic.html` 打开 |
| 迁移旧群 | 先按[操作指南](references/four-party-chat.md)做只读预检。识别不了的定制文件会保留并提示人工核对 |

以下示例在技能根目录运行。先创建一个空白练习项目。已有群跳过 `init`。

```bash
project="$(mktemp -d)"
python3 scripts/fourchat.py init --project "$project" --name '示例项目' --roster antigravity --json
python3 scripts/fourchat.py start --project "$project" --json
python3 scripts/fourchat.py verify-live --project "$project" --require-context --json
# 使用 start 返回的本机地址，结束时停止该群
python3 scripts/fourchat.py stop --project "$project" --json
```

默认 `--roster hermes` 包括用户、Codex、Claude Code、Hermes。改用 `antigravity` 可将第四席换成反重力，`both` 同时保留两者。席位登记不会自动安装或唤醒客户端。群聊记录保存在项目的 `.four-party-chat/` 下，与原动态面板分开。

## 发送前要知道的事

独立咨询由用户点名触发，可能调用外部模型并计费。可预览和取消默认勾选的本群上下文，首次附带前会提示确认。引用只取本群当前归档段内至多 24 条公开发言，合计至多 16,000 字。取消引用后仍会发送问题、任务名和定位编号。详见[隐私说明](PRIVACY.md)。

V6 不接受群内回复作为晋升授权。需要自动处理批准时，须有能验证用户身份并绑定报告的独立渠道。未接入时保留待决定状态。参见[治理方法](SKILL.md)、[批处理与投递](references/loop-engineering-v3-one-shot.md)和[升级说明](RELEASE-v6.0.md)。

## 环境与验证

Python 3.10+，建议 3.12。项目群聊使用 POSIX 文件锁。macOS 支持完整测试，Linux 仅测试项目群聊。受控批处理依赖 macOS 的 `sandbox-exec`，不支持原生 Windows。外部模型调用还需要用户自行安装和登录相应客户端。参见[依赖](DEPENDENCIES.md)。

```bash
shasum -a 256 --check SHA256SUMS.txt
python3 -m pip install -r requirements-test.txt
PYTHONPATH=scripts python3 -B -m unittest discover -s scripts -p 'test_*.py'
```
