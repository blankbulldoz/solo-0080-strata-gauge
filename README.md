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
| `POST /api/layers/{id}/flatten` | 空对象，返回保持当前可读内容的独立封存层 |
| `GET /api/layers/{id}/packet` | 可下载的层链 JSON，交接包上限 112 MiB |
| `POST /api/packets/verify`、`/receive` | 同一个层链 JSON，分别核验与入仓 |

## 编译与演练

```sh
python3 -m compileall -q stratagauge examples
python3 -m examples.fieldwalk all
```

演练启动临时卷仓和真实回环服务，逐项输出完成的业务动作。可把 `all` 替换为其中一个工作流标识。程序会把暂存仓放在系统临时目录内。自动化测试套件暂缓。

`python3 -m examples.fieldwalk shared-rules` 是共享覆盖判断的专项演练：用北线三层链和一条「工作层覆写后恢复继承」的卷，核对区间读、来源图、逐层追查三个入口共享同一套清零、继承与首次命中规则，并打印可观察的覆盖窗口查询记录，证明整卷来源图按层批量取数、两种受限读取窗口仍各按所需地址取数。
