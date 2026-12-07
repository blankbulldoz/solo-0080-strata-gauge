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
| `GET /api/layers/{id}/packet` | 可下载的格式 1 完整层链 JSON，交接包上限 112 MiB；加 `?base={64位层ID}` 时改为导出格式 2 轻量后缀包，节省计量在 `X-Strata-Saved-*` 响应头 |
| `GET /api/layers/{id}/suffix?base={id}` | 格式 2 轻量包规划：`{packet, savings}`，`savings` 给出省略层数、省下的数据块数与块负载字节、完整/后缀包体字节 |
| `POST /api/packets/plan` | `{tip, base}`，同 `/suffix` 的 JSON 规划入口，返回 `{packet, savings}` |
| `POST /api/packets/verify`、`/receive` | 同一个层链 JSON，分别核验与入仓；同时接受格式 1 完整包与格式 2 后缀包。格式 2 会核验 `base` 边界身份及整段祖先可读性，缺口返回 `ancestry_gap` 与 `gap` 明细 |

### 轻量交接（格式 2 后缀）

同一接收仓反复交接时，发送方先从接收仓 `GET /api/inventory` 的目录声明中选出双方共有的最深祖先 `base`（省略边界），再用 `GET /api/layers/{tip}/suffix?base={base}` 或 `POST /api/packets/plan` 取得只含缺失后缀的格式 2 包：

```json
{"format": "stratagauge-chain", "version": 2, "tip": "<顶层>", "base": "<省略边界>", "layers": ["<边界之后的后缀层，基底至顶层排序>"]}
```

接收方核验后缀每层摘要与链接后，还会证明 `base` 在本仓且内容身份一致、沿父边到根的整段祖先逐层可读、几何相同，然后在一个写事务内安装后缀；重送同一份返回 `added: 0`。边界缺失或祖先残缺时返回 HTTP 400 `ancestry_gap`，响应 `gap.missing` 指出首个缺口层，事务回滚不留半条新链；随后接收格式 1 完整包即可无损恢复，字节与来源身份不变。

双仓可重现演示（源仓建共同基底 R→C 与分支甲/乙，暖仓先收基底再轻量收两分支并重送幂等，冷仓与部分祖先仓验证缺口拒绝和完整包恢复，共 44 项断言）：

```sh
python3 -m examples.light_handoff
python3 -m examples.fieldwalk incremental-handoff
```

## 编译与演练

```sh
python3 -m compileall -q stratagauge
python3 -m examples.fieldwalk all
```

演练启动临时卷仓和真实回环服务，逐项输出完成的业务动作。可把 `all` 替换为其中一个工作流标识（含 `incremental-handoff` 轻量后缀交接）。程序会把暂存仓放在系统临时目录内。`python3 -m examples.light_handoff` 是轻量交接的独立双仓演示，打印每步节省的块负载与缺口恢复证据。自动化测试套件暂缓。
