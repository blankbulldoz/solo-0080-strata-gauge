# 层尺

层尺通过浏览器操作稀疏块卷，按逻辑地址检查真实字节、清零覆盖和继承来源。

## 启动

需要 Python 3.11 或更新版本，运行仅使用标准库。进入项目目录，执行：

```sh
python3 -m stratagauge --port 8765 --db state/stratagauge.sqlite3
```

浏览器访问 `http://127.0.0.1:8765`。可通过「交接接收」打开 `examples/north-lane.json`，选择「接收入仓」。样例顶层的前三个零读例子分别在块 1（显式清零）、块 2（存放全零字节）和块 3（未分配）。通过来源条带选中区段，逐层追查会立即刷新，也可以展开区间读取查看完整十六进制。可从任意封存层派生工作卷，编辑后封存，再与父层比较。选中任意封存层后可点「换底」，把它改挂到另一条同几何的修订基底上：先看逐区间审签预览，确认后才生成新的封存子层。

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
| `POST /api/rebase/preview` | `source` 原封存 ID 与 `parent` 同几何新父层 ID；返回带 `preview_id` 的逐区间审签预览、冲突地址和将写入的覆写清单与计数 |
| `POST /api/rebase/commit` | `{source, parent, preview_id, decision}`；`decision` 为 `confirm`（无冲突时）、`accept-zero`（冲突地址接受显式清零）或 `cancel`；确认后安装挂在新父层下的最小封存子层，取消不写任何层 |
| `GET /api/layers/{id}/packet` | 可下载的层链 JSON，交接包上限 112 MiB |
| `POST /api/packets/verify`、`/receive` | 同一个层链 JSON，分别核验与入仓 |

## 编译与演练

```sh
python3 -m compileall -q stratagauge
python3 -m examples.fieldwalk all
```

演练启动临时卷仓和真实回环服务，逐项输出完成的业务动作。可把 `all` 替换为其中一个工作流标识。程序会把暂存仓放在系统临时目录内。自动化测试套件暂缓。

`rebase-layer` 工作流专门演练换底：在一个 16 块卷组里同时构造同值全零数据（块 0、9，类型仍为 `data`）、显式清零（块 2-3）、空洞（块 10、11、14、15）和非零覆写（块 6-8），另建一条修订新基底；它核对预览的覆写数（10）与发布后新子层来源图顶层拥有数（`own` 合计 10）及交接包顶层覆盖项数一致，逐地址比对换底前后的读值与覆盖类型（仅三个冲突空洞在审签接受后转为子层显式清零），并在取消换底后用全仓目录与层包指纹证明卷仓原样。
