# 脚本资源声明

`config/script_resources.yml` 保存随助手发布的备份范围、游戏路径落点、背景和链接。`script_resources.py` 只读取、校验和缓存声明，不初始化或写入原生配置。

用户安装目录仍在用户配置或原生配置中，手填 `game_path` 优先；日常、周常、任务开关的落点留在各自声明。

## 格式

```yaml
version: 1
scripts:
  ok-ef:
    backup_paths:
      - data/apps/ok-ef/working/configs
    game:
      config: data/apps/ok-ef/working/configs/devices.json
      keys: [pc_full_path]
    links:
      homepage: https://endfield.hypergryph.com/
      bilibili: https://space.bilibili.com/1265652806
      github: https://github.com/AliceJump/ok-end-field
```

| 字段 | 规则 |
| --- | --- |
| `scripts` 键 | 全链路 `script_name` |
| `backup_paths` | 必填、非空、不重复的相对文件或目录列表 |
| `game.config/keys` | 可省略整个 game；声明时须同时提供配置文件与键路径 |
| `background` | 可选默认背景相对路径 |
| `cmd_launcher` | 可选的 Windows CMD 入口文件名。识别安装目录时兼容同名 EXE，保存 CMD 路径后仍使用本条目的脚本标识。 |
| `download.repo/assets` | GitHub 仓库与按优先级排列的正式版附件名称模式。ZIP 和 7z 自动解压。 |
| `download.exe_installer` | NSIS 安装程序声明为 `nsis`，下载并核对官方 SHA-256 后静默安装。 |
| `links` | 必含 homepage、bilibili、github 三个 HTTP(S) URL，不含凭据 |

路径相对脚本根目录，以 `/` 分隔，禁止绝对路径、盘符、`..`、空段和变量插值。校验格式，不检查目标是否安装；未知字段、重复 YAML 键、缺少必填项或不支持的版本直接报错。

## 使用

子脚本配置中的「下载安装」将脚本安装在助手的 `installed/<脚本标识>/` 下。每个发布附件有独立目录，重复安装同一附件会复用已完成的安装。确认启动文件存在后，前端回填路径，点「保存」后生效。取消配置编辑会保留已安装的文件。

`get_script_resources(script_name)` 返回共享只读字典，未声明脚本返回 `None`；已注册适配器必须有声明。可选字段不补默认值，特殊机制仍由 Python 实现。

游戏统一使用 `launch_game()` 接口：`ScriptConfig` 基类直接打开游戏；终末地和异环在各自适配器中覆盖该方法，共用启动器定位流程。终末地传入父进程和签名证书以创建游戏；异环仅通过注册表定位启动器并传 `/autoplay`，不读取游戏路径。用户 `game_path` 指向游戏本体，`game_arguments` 用于游戏本体；异环暂不支持传递自定义游戏参数，填写时会记录警告。

声明按文件位置缓存，修改后重启；不支持用户覆盖或热加载。源码经 `get_root_dir()` 定位，发布包从 EXE 同级 `config/` 读取。新增声明必须提交到 Git 才会被打包，缺失或损坏不回退硬编码。

日志位置另见 [日志声明](../log/README.md)。
