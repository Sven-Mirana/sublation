# 依赖说明

## 运行时

- Python 3.10 或更高版本；
- 核心运行时只使用 Python 标准库；
- Unix-like 文件系统，用于文件锁和权限检查。

多 Agent 面板使用标准库 loopback HTTP 服务，只绑定项目本地入口。本仓库不会安装或启动外部群聊服务。

## 完整回归测试

完整回归测试需要 `requirements-test.txt` 中的 `jsonschema>=4,<5`。CI 固定使用 macOS 15 与 Python 3.12，因为受控 one-shot 编排依赖系统 `sandbox-exec`；缺少该隔离层时会按设计 fail closed。

## 可选集成

Agent provider、登录、API key、付费服务、网络访问、watcher、launchd、cron 与真实 host adapter 均不随本包安装或启用，必须由用户另行配置和授权。

`publish.sh` 只是一项带显式确认门的人工 GitHub 发布辅助脚本，不属于正常 Skill 执行路径。

## 项目群聊

使用 Python 3.10+ 和现代浏览器。群聊本地启动、查看与归档可离线运行。独立咨询按选择调用已登录的 claude、hermes、agy 等本机工具，支持使用环境变量指定可信的绝对路径。请先确认所用版本支持相应参数。查看历史与独立咨询的原生记录核对依赖各客户端本地格式。无法识别时保留未核实状态。反重力、Claude 与 Hermes 可用性均取决于宿主；部分桌面窗口操作只适用于 macOS。
