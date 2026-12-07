# 层尺

层尺通过浏览器操作稀疏块卷，按逻辑地址检查真实字节、清零覆盖和继承来源。

## 启动

需要 Python 3.11 或更新版本，运行仅使用标准库。进入项目目录，执行：

```sh
python3 -m stratagauge --port 8765 --db state/stratagauge.sqlite3
```

浏览器访问 `http://127.0.0.1:8765`。可通过「交接接收」打开 `examples/north-lane.json`，选择「接收入仓」。样例顶层的前三个零读例子分别在块 1（显式清零）、块 2（存放全零字节）和块 3（未分配）。通过来源条带选中区段，逐层追查会立即刷新，也可以展开区间读取查看完整十六进制。可从任意封存层派生工作卷，编辑后封存，再与父层比较。

## HTTP 接口

JSON 写入使用 `Content-Type: application/json`。路径中的 `{id}` 取自创建回执或目录。工作层标识为 32 位，封存层标识为 64 位。

| 方法和路径 | 输入与产物 |
|---|---|
| `GET /api/inventory` | 工作层和封存层目录 |
| `POST /api/drafts` | `label` 与 `blocks`，或 `label` 与封存 `parent` |
| `POST /api/drafts/{id}/edit` | `revision` 与有序 `ops`。数据项为 `{"kind":"data","lba":0,"hex":"…"}`（1024 个十六进制字符）；其余为 `{"kind":"zero","start":1,"count":2}` 或 `kind: inherit` |
| `POST /api/drafts/{id}/seal`、`/abandon` | `revision`。完成后返回工作层状态，封存返回 `sealed` |
| `GET /api/{drafts\|layers}/{id}/map` | 来源条带、卷头、层链与覆盖计量 |
| `GET /api/{drafts\|layers}/{id}/read?start=0&count=4` | 每块的完整字节、类型和来源 |
| `GET /api/{drafts\|layers}/{id}/trace?lba=1` | 从顶到底的访问路径和首次命中 |
| `POST /api/compare` | `left` 与 `right` 两个封存 ID，可选 `start`、`count`。两字段省略时比较整卷。只指定 `start` 时应明确给出 `count` |
| `POST /api/layers/{id}/flatten` | 空对象，返回保持当前可读内容的独立封存层（仍为 512 字节几何，现有交接方式不变） |
| `POST /api/layers/{id}/projection` | `{"start":1,"length":11,"block_size":4096}`：截取源 512 网格的逻辑起始块与保留源块数，按 1024/4096 目标块长生成自包含段投影产物（`stratagauge-segment` v1，含摘要） |
| `GET /api/layers/{id}/projection?start=…&length=…&block_size=…` | 下载同一份段投影 JSON（`Content-Disposition` 附件名含起点、块数与目标块长） |
| `GET /api/layers/{id}/packet` | 可下载的层链 JSON，交接包上限 112 MiB |
| `POST /api/packets/verify`、`/receive` | 同一个层链 JSON，分别核验与入仓 |

## 段投影：交给 1024/4096 块长旧设备

`/flatten` 仍交出完整的 512 字节独立层并走层链核验/接收；段投影是它的扩展：只截选一段，
按旧设备的目标块长交出**单个自包含 JSON 产物**，产物不是层链包，不进入卷仓目录，
也不能提交给 `/api/packets/*`。

- `start` 是源卷 512 字节逻辑起始块（含），`length` 是保留的源块数；`start+length` 不得越卷。
- `block_size` 仅支持 `1024` 或 `4096`（均为 512 的整数倍）。输出块从所选起点重新编号：
  输出块 `b` 的字节区间是产物镜像的 `[b*block_size, (b+1)*block_size)`。
- 起点相对源卷目标块网格、以及段尾相对输出目标块都可能切在块中间；末尾不足一个目标块时
  补零，`valid_length` 记录原有效字节数（=`length*512`），`padding_bytes` 记录补零数。
- 产物 `image` 是完整镜像十六进制；`map` 是覆盖镜像的子区间运行，逐段区分四种来源：
  `data`（原数据，包含实际存放的全零块，附来源层与原卷块范围）、`zero`（显式清零）、
  `hole`（沿层链未分配的空洞）、`pad`（末尾补零）。信封 `digest` 是规范 JSON 的 SHA-256，
  离线读取前先核验摘要与几何自洽。

只拿到产物文件即可复读，无需卷仓或服务：

```sh
python3 -m stratagauge project verify examples/north-segment-4096.json
python3 -m stratagauge project read  examples/north-segment-4096.json --block -1
```

`read` 输出指定块（`--block` 支持负数，默认最后一块）的完整十六进制、块内有效/补零长度、
裁剪到该块的子区间和零来源计量（显式清零 / 存放的全零数据 / 空洞 / 补零各多少字节）。
`examples/north-segment-4096.json` 是从 `examples/north-lane.json` 顶层截取
`start=1, length=11, block_size=4096` 的随样产物：最后一块为 lba 9–11 空洞 1536 字节加
末尾补零 2560 字节，全部读零但来源可分；`python3 -m examples.fieldwalk segment-projection`
会经真实 HTTP 接口生成同样产物、写临时文件并用子进程离线复读最后一块、篡改产物验证拒识。

## 编译与演练

```sh
python3 -m compileall -q stratagauge examples
python3 -m examples.fieldwalk all
python3 -m examples.fieldwalk segment-projection   # 仅段投影与离线复读演示
```

演练启动临时卷仓和真实回环服务，逐项输出完成的业务动作。可把 `all` 替换为其中一个工作流标识
（含 `flatten-layer` 与扩展的 `segment-projection`）。程序会把暂存仓放在系统临时目录内。
自动化测试套件暂缓。
