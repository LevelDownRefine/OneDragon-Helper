# OneDragon-Helper

多游戏自动化脚本调度器：选择脚本与任务，统一配置副本、超时和运行顺序，执行后汇总结果。

![界面示例](assets/demo.png)

- 更改各脚本日常和周常配置
- 下载安装
- 集成多游戏脚本，形成脚本链一同运行
- 每日计划
- 失败重跑
- RDP 后台运行
- 动态背景

## 使用

从 [Releases](https://github.com/LevelDownRefine/OneDragon-Helper/releases) 下载并解压完整安装包，运行主程序。Windows 安装包为 `OneDragon-Helper-Rust.zip`。

Python/Qt 前端已停止维护，旧版本仍可从历史 Release 下载。Qt 用户请备份现有配置，再从 Releases 下载 Rust 包手动迁移。
源码目录中已有的 `launcher.bat` 快捷方式会启动 Rust 前端。

## 源码运行

Python 3.11+

```powershell
git submodule update --init --recursive
uv sync
.\launcher-rust.bat
```

源码运行还需 Rust 1.95+ 和 Windows MSVC 工具链。

## 开发导航

| 目录 | 职责 |
| --- | --- |
| [rust-gui](rust-gui/README.md) | Rust 界面 |
| [python-backend](python-backend/README.md) | 配置适配、业务服务、无 Qt CLI |
| [runner](runner/README.md) / [updater](updater/README.md) | 运行器 / 更新内核，均为独立子模块 |
| `config/`、`assets/` | 共享声明、模板与资源 |
| [tools](tools/README.md)、`deploy/` | 同步、构建与发布 |

开发前阅读 [项目约束](AGENTS.md)、[编码约定](docs/CONVENTIONS.md) 和 [测试指南](docs/TESTING.md)。
