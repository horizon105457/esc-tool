# esc-tool

独立的 Linux SocketCAN / DroneCAN 维护命令，不依赖 Qt、GUI Tool、ROS 2、RK-Robot-SDK 或 AM32 源码，不安装常驻服务，也不配置 CAN。使用与 GUI Tool 相同的 DroneCAN 参数服务和 bootloader 文件服务。用于支持标准 DroneCAN 文件更新的 AM32 ESC；其他设备未验收。

## 安装

将本目录复制到端侧。已有对应模块时直接运行，否则用独立环境安装：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python esc-tool --help
```

## Debian 包

SDK 默认安装 `esc-tool`，不启动任何服务。独立构建可在已配置
`python3-dronecan` 和 `python3-intelhex` 包源的 Debian/Ubuntu 环境中执行
`dpkg-buildpackage -us -uc -b`，然后用 `apt install ./esc-tool_0.1.0_all.deb` 安装。
没有这些包源时，使用上面的独立 Python 环境，不要用 pip 写入系统 Python。

## 操作

使用已配置好的 SocketCAN 接口和总线上未占用的本机节点 ID，例如：

```sh
./esc-tool --iface can0 --local-id 120 --node 42 info
./esc-tool --iface can0 --local-id 120 --node 42 params > esc42-before.json
./esc-tool --iface can0 --local-id 120 --node 42 get PARAM
./esc-tool --iface can0 --local-id 120 --node 42 set PARAM '42' --uid "$ESC_UID" --apply
./esc-tool --iface can0 --local-id 120 --node 42 save --uid "$ESC_UID" --apply
./esc-tool --iface can0 --local-id 120 --node 42 flash /path/to/firmware.amj --uid "$ESC_UID" --apply
```

若用 venv，在这些示例中以 `.venv/bin/python esc-tool` 替换 `./esc-tool`。从 `info` 取 32 位十六进制 UID。写操作前停止控制进程、隔离动力并确认固件适配该 ESC 板型。工具不会发送油门，也不会自行停止其他进程或更改配置。不要同时运行多个更新实例。

- `params` 逐项拉取，输出名称、类型、当前值、默认值以及设备提供的上下限；`get` 读一个参数。
- `set` 接收 JSON 单值，如 `42`、`true` 或 `'"label"'`，按设备回报的类型写入并读回。每次只写一个参数；是否持久化由固件决定，`save` 显式调用标准保存服务。保存应答不等于下次上电复核。
- `flash` 接受 `.amj`、`.bin`、`.hex`、`.apj`、`.px4`；容器解包与 GUI Tool 一致，CAN 上仅传送二进制载荷。使用 7 字节别名，无需重命名本地文件。只为目标节点提供这一份固件；最多发送 4 次启动请求，发现文件读取或有效更新状态即停止发起。失败不会重开一个刷写会话。
- `--sha256` 可校验实际提供的二进制载荷（不是外层容器）；`--expect-crc` 可核对重启后设备报告的 16 位十六进制字符镜像 CRC。未指定预期 CRC 时，零退出表示读到 EOF 后同 UID 的应用恢复可响应，结果里的 `image_identity_verified` 为 `false`，不代表已确认运行镜像身份。不要误用普通压缩包校验值作为设备报告的镜像 CRC。
- 标准输出只返回一份 JSON；运行错误输出到 stderr，退出码 1，参数错误退出码 2。遇到超时，先读设备状态再决定是否重试，不要自动重跑写操作。

## 离线验收

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v
```

内存帧链路接入两个真实 pydronecan 节点，覆盖参数枚举、类型回读、保存、目标拒绝、AMJ 转换、首次应答丢失后重发、重复偏移、整块 EOF 和固件 CRC 核验。不打开 CAN 接口，尚无实物烧录验收。
