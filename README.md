# 猪猪防断联 · 校园网自动重连工具

面向校园网 SRun 认证门户的自动保持在线小工具：后台定时检测在线状态，掉线后自动重连，支持图形界面与无界面后台模式。

## 功能

- 定时检测在线状态，离线自动重新认证登录
- 在线时智能降频：电脑繁忙时拉长检测间隔，空闲时保持短间隔
- 可指定自动连接的 WiFi 名称
- 图形界面：账号 / 密码 / 门户地址配置、运行日志、手动断开
- 后台无界面模式（`--background`），可加入开机自启
- 账号密码仅保存在本机配置文件，不写入源码、不上传

## 目录结构

```
campus-net-autoconnect/
├── src/
│   ├── campus_net.py   # 认证核心逻辑（挑战/加密/登录/登出/在线检测）
│   ├── gui_app.py      # Tkinter 图形界面 + 后台模式入口
│   └── pig.ico         # 程序图标
├── dist/
│   └── 猪猪防断联.exe   # 打包好的 Windows 可执行程序
├── requirements.txt
└── README.md
```

## 直接使用（Windows）

最新打包版下载：[Releases · v1.1.0](https://github.com/qiangren10-hash/campus-net-autoconnect/releases/latest)
（历史版本可在 Releases 页面选择，仓库 `dist/` 目录里也留有当前版本的可执行文件）

1. 打开 `dist/猪猪防断联.exe`（或从 Releases 下载）
2. 在界面填写校园网账号、密码（WiFi 名称、登录网址按本机环境确认）
3. 点「保存并连接」；可勾选「开机自动运行」
4. 「后台运行(省内存)」会关闭窗口并以无界面模式常驻

配置与日志位置（打包后）：`%APPDATA%\猪猪防断联\`，其中 `config.json` 保存本机账号密码，不会提交到仓库。

## 从源码运行

```bash
pip install -r requirements.txt
python src/gui_app.py          # 图形界面
python src/gui_app.py --background   # 无界面后台模式
```

命令行核心模块（无 GUI）：

```bash
python src/campus_net.py --once --verbose   # 单次检测
python src/campus_net.py --logout            # 登出当前 IP
```

## 配置项（config.json）

| 字段 | 说明 | 默认值 |
|---|---|---|
| `Username` / `Password` | 校园网账号密码 | 空 |
| `WifiName` | 自动连接的 WiFi SSID | 本机 WiFi 名（界面填写） |
| `PortalBase` | 认证门户地址 | 本机门户地址（界面填写） |
| `AcId` | 认证接入标识 | `3` |
| `IntervalSeconds` | 在线空闲检测间隔（秒） | `60` |
| `BusyIntervalSeconds` | 系统繁忙时检测间隔（秒） | `600` |
| `BusyCpuThreshold` | 判定繁忙的 CPU 占用阈值（%） | `45` |
| `OfflineIntervalSeconds` | 离线重试间隔（秒） | `15` |
| `TimeoutSeconds` | 请求超时（秒） | `6` |
| `Md5Mode` | 摘要模式：`auto` / `hmac` / `plain` | `auto` |

## 版本记录

- 2026-12-08：修复打包版偶发启动失败——PyInstaller 单文件模式的临时解压目录被系统清理后，界面会给出提示并自动重启；后台子进程改用干净环境变量启动，各自独立解压，不再复用父进程目录而互相锁文件。
- 2026-12-06：移除源码中硬编码的门户地址与 WiFi 名，改为运行时填写。

## 说明

- 认证流程实现 SRun 门户的 `get_challenge` 挑战、XXTEA(`srun_bx1`) 加密与 chksum 校验。
- 本工具仅用于个人设备保持校园网在线；请遵守所在校园网的使用规定。
