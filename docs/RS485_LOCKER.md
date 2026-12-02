# RS485 锁控板核心模块（实米 8A/80 协议）

本目录是智能失物招领柜的 RS485 锁控板核心模块，独立于现有主程序，便于先验证硬件、
再整合进 `Lost-And-Found-System-Client`。

![锁控台界面](RS485_LOCKER.png)

> 当前分支只新增模块和调试工具，**尚未改动** 现有的 `open_lock.py`。
> 现有 `open_lock.py` 使用的是 Modbus RTU（8 路、`/dev/ttyUSB0`、地址 0x00），
> 与本模块的实米 8A/80 协议（12 路、地址 1、`COM3`）不是同一套协议，整合时需替换。

## 1. 实测硬件与协议

本机实测通过（2026-12-02）：

| 项目 | 实测值 |
| --- | --- |
| 锁控板 | 实米 / SHMi 系列锁控板（24 路协议） |
| 电脑串口 | `COM3`，CH340 USB-RS485（VID_1A86 / PID_7523） |
| 串口参数 | `9600, 8, N, 1` |
| 板地址 | `1` |
| 实际柜门 | `12` 个（协议仍返回 3 个状态字节） |
| 状态含义 | **1 = 关闭，0 = 打开** |
| 开锁方式 | 脉冲开锁，锁板通电一段时间后自动断电，柜门需物理关闭 |

实测关键帧：

```text
查询全部  TX  80 01 00 33 B2
          RX  80 01 00 0C 00 33 BE   -> 11、12 号关闭，其余打开
          RX  80 01 00 08 00 33 BA   -> 11 号打开，12 号关闭
          RX  80 01 00 00 00 33 B2   -> 全部打开
查询单锁  TX  80 01 0B 33 B9
          RX  80 01 0B 11 9B         -> 11 号关闭（11 = 关，00 = 开）
开锁 11   TX  8A 01 0B 11 91
          RX  8A 01 0B 00 80         -> 锁板接受
```

已通过“关 11/12 号门 → 状态变为关 → 开 11 号门 → 状态变为开”的完整过程验证，
因此状态位极性按 **1=关、0=开** 处理，不需要反转。

## 2. 快速开始

```bash
# 在仓库根目录
pip install -r requirements.txt

# 读取 12 路状态
python locker_cli.py status

# 打开 5 号柜门（--yes 跳过交互确认）
python locker_cli.py open 5 --yes

# 图形界面
python locker_gui.py
```

配置默认保存在 `files/locker_gui.json`（`files/` 已被 `.gitignore` 忽略）。
首次运行会自动生成，不会提交到仓库。

## 3. 核心 API

```python
from locker import LockBoard

board = LockBoard(
    port="COM3",        # 串口
    baudrate=9600,      # 实测 9600
    address=1,          # 板地址拨码
    channels=12,        # 实际柜门数
)

board.connect()         # 打开串口并读取一次状态，确认板子在线

status = board.read_status()
for channel, state in enumerate(status.states, 1):
    print(channel, state.label)       # 已打开 / 已关闭

print(status.closed_count, status.open_count)
print(status.raw.hex(" "))            # 原始帧，便于排查

result = board.open_lock(5)
print(result.accepted)                # 锁板是否应答接受
print(result.opened)                  # 回读是否确认门已打开
print(result.message)

board.disconnect()
```

### 主要对象

| 对象 | 说明 |
| --- | --- |
| `LockBoard` | 一块锁控板。线程安全，内部用 `RLock` 串行化串口事务。 |
| `board.read_status()` | 读全部通道，返回 `BoardStatus`。 |
| `board.read_lock(n)` | 只读单个通道，返回 `LockState`。 |
| `board.open_lock(n)` | 开指定柜门，返回 `OpenResult`。 |
| `board.open_all()` | 开全部柜门（危险操作，主程序应二次确认）。 |
| `board.scan_addresses()` | 只读扫描 1..32 地址，返回有应答的板地址。 |
| `BoardStatus.states` | `list[LockState]`，下标 0 对应 1 号锁。 |
| `BoardStatus.as_dict()` | 可直接 JSON 序列化，适合给前端/接口返回。 |
| `OpenResult.accepted` | 锁板是否回了 `8A ... 00` 接受帧。 |
| `OpenResult.opened` | 回读状态是否确认变为“打开”。 |

异常：`LockBoardError`、`NoResponseError`、`ProtocolError`，均继承自 `LockBoardError`。

### 整合进主程序

1. 主程序当前 `take_ui.py` / `store_ui.py` 调用 `open_lock.open_lock(lock_number)`；
   后续可把该函数替换为 `LockBoard.open_lock()` 的适配层。
2. 主程序界面目前固定循环 8 个柜子；新锁控板实际为 12 路，整合时需同步调整柜门数量和映射。
3. 全局只保留一个 `LockBoard` 实例，用后台线程每 `0.5~1.0s` 调一次 `read_status()`。
4. 业务柜门编号与物理通道号的映射放在主程序配置里，不要硬编码。
5. 退出时调用 `board.disconnect()` 释放 COM 口。

## 4. 协议细节

### 4.1 帧格式

所有帧为 16 进制，最后 1 字节为前面所有字节的 **异或校验（XOR/BCC）**。

```text
查询全部：80 板地址 00 33 XOR
查询单锁：80 板地址 锁地址 33 XOR
开锁：    8A 板地址 锁地址 11 XOR     （锁地址 00 = 全部）
```

### 4.2 查询全部的状态应答

```text
80 板地址 s1 s2 s3 33 XOR
```

- `s3`：1~8 号，bit0=1 号，bit7=8 号
- `s2`：9~16 号，bit0=9 号，bit7=16 号
- `s1`：17~24 号，bit0=17 号，bit7=24 号
- 位值：**1=关闭，0=打开**

12 路柜子只用 `s3` 和 `s2` 的低 4 位；`s1` 保留。

### 4.3 开锁应答

```text
8A 板地址 锁地址 00 XOR    -> 锁板接受
```

开锁后建议再读一次 `read_status()`，以门状态反馈为准。

### 4.4 时序

- 状态查询应答通常在几十毫秒内返回。
- 开锁后门状态变化可能有 100~300ms 延迟，核心模块默认轮询约 1.4s。
- 串口超时默认 `0.35s`；无应答会抛 `NoResponseError`。

## 5. 命令行工具

```bash
python locker_cli.py status
python locker_cli.py status --json
python locker_cli.py status --verbose
python locker_cli.py open 5 --yes
python locker_cli.py open-all --yes
python locker_cli.py monitor --interval 0.8
python locker_cli.py scan
```

常用参数：`--port COM3 --baud 9600 --address 1 --channels 12 --invert`。

`status --json` 输出示例（节选）：

```json
{
  "address": 1,
  "channels": 12,
  "raw": "80 01 00 08 00 33 BA",
  "closed": 1,
  "open": 11,
  "locks": [
    {"channel": 1, "state": "open", "label": "已打开"}
  ]
}
```

## 6. 图形界面

`python locker_gui.py`：

- 自动列出串口，默认 `COM3 / 9600 / 地址 1 / 12 路`
- 连接后每 0.75s 自动刷新
- 12 个柜门卡片，绿色“已关闭”、橙色“已打开”
- 单击“开锁”可二次确认；支持全部开锁
- 只读扫描板地址
- 底部显示 TX/RX 原始帧，便于现场排查

## 7. 文件结构

```text
locker/
├─ __init__.py
├─ protocol.py          帧构造/解析、状态位映射（无串口依赖，易单测）
└─ board.py             串口通信、开锁、扫描、线程安全封装
locker_cli.py           命令行工具
locker_gui.py           调试用图形界面
tests/
└─ test_locker_protocol.py
docs/
├─ RS485_LOCKER.md      本文件
└─ RS485_LOCKER.png     界面截图
```

## 8. 测试

```bash
python -m unittest discover -s tests -v
```

当前 14 个协议单元测试全部通过，覆盖校验、组帧、12/24 路状态解码、
连续帧/拆包/杂散字节解析，以及“整板帧前 5 字节恰好也能通过单锁校验”的歧义场景。

## 9. 现场排查

| 现象 | 检查 |
| --- | --- |
| `NoResponseError` / 扫描不到 | COM 口是否正确、是否被串口助手占用、波特率 9600、板地址拨码、A/B 是否接反、12V 供电、共地 |
| 能开锁但状态不变 | 柜门是否已打开、门磁/反馈线是否接好、锁型是否为特殊反馈型 |
| 状态全为 0 但门是关的 | 反馈线未接或极性相反；本项目实测硬件不需要反转，其他锁型可试 `--invert` |
| 打开串口报 `PermissionError` | 关闭串口调试助手/其他占用 COM 口的程序 |
| 开锁有应答但门不开 | 锁线、锁电源、锁体机械结构；用万用表确认开锁脉冲 |
| 多块板 | 每块板拨不同地址，程序对每块板各建一个 `LockBoard`，共用一条总线时不要同时打开多个串口对象 |

## 10. 安全说明

- 开锁会让柜门弹开，主程序必须做权限校验和二次确认。
- “全部开锁”风险更高，建议只在维护模式使用，并记录操作日志。
- 开锁是脉冲动作，不会自动关门；关门后状态才会回到“已关闭”。
- 本模块只负责锁控板通信，不包含业务层的失物登记、取件码、用户鉴权等逻辑。
