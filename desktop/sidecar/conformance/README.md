# Conformance（v2 Analyzer 契约）

这里的假适配器与运行器是 `docs/engine-extensibility-v2.md` 的 P0 交付物：
宿主与第三方 Analyzer 之间的契约先用可执行的金样固定下来，再往上建
workspace / run / 账本。

## 文件

| 文件 | 作用 |
|---|---|
| `fake_adapter.py` | 纯标准库 NDJSON 适配器，覆盖 `hello` / `analyze`（all、files、流式）/ `rows` / `validate` / `doctor` / `shutdown`，并带故障场景。 |
| `runner.py` | 启动适配器，逐项检查握手、unit 结构、流式 batch、分页、诊断、未知方法、退出。 |

## 运行

```bash
cd desktop/sidecar
python -m conformance.runner            # 假适配器
python -m conformance.runner --json     # 机器可读
python -m conformance.runner --adapter "go run ./cmd/analyzer"
python -m conformance.runner --adapter "python analyzer.py" \
  --project ../my-repo --profile conformance/go-profile.json
```

profile 是 JSON：

```json
{
  "project": "../my-repo",
  "roots": [{ "id": "cases", "kind": "testCase", "path": "pkg" }],
  "validate": {
    "invalid": { "uri": "pkg/bad_test.go", "text": "package pkg\nfunc TestA(t *testing.T) {\n" },
    "valid": { "uri": "pkg/good_test.go", "text": "package pkg\nfunc TestA(t *testing.T) {}\n" },
    "code": "GO_SYNTAX"
  }
}
```

`project` 相对 profile 文件解析；`--project` 可覆盖。`validate.invalid` 必须产生诊断，`validate.valid` 必须无诊断，`code` 可选。

仓库内置了三个可直接运行的 profile：

```bash
python -m conformance.runner \
  --adapter "python ../../engine/analyzer_v2_go/analyzer.py" \
  --profile profiles/go.json --json
```

| profile | 适配器 | fixture |
|---|---|---|
| `profiles/python.json` | `engine/analyzer_v2/analyzer.py` | `fixtures/python` |
| `profiles/go.json` | `engine/analyzer_v2_go/analyzer.py` | `fixtures/go` |
| `profiles/java.json` | `engine/analyzer_v2_java/analyzer.py` | `fixtures/java` |

CI 可以直接跑全部内置 profile：

```bash
cd desktop/sidecar
python -m conformance.run_all
# [PASS] python ...
# [PASS] go ...
# [PASS] java ...
```

任一 profile 失败时退出码为 1。

退出码：`0` 全部通过；`1` 有失败项。

## 检查项

- `hello`：protocol major=2、`capabilities` 含 `analyze`、`engine.id` 非空；
- `analyze-all`：`units` 非空、`case.key` 全局唯一、`resultKeys` 合法、data group id 唯一；
- `analyze-files`：只返回请求的文件，无法处理的路径放 `stale`；
- `analyze-stream`：先 ack，再按 `seq` 递增发 `analyze.batch`，最后 `done`；
- `rows`：`limit` 生效、`total` 与 `rowCount` 一致、未知 group 返回空；
- `validate`：诊断结构合法，合法文本无诊断；
- `unknown-method`：返回 JSON-RPC 错误而不是静默成功；
- `shutdown`：响应后进程在 5s 内退出。

没有 data / validate 能力的适配器对应项标记为 `SKIP`，不算失败。

## 参考 Analyzer

`tests/test_analyzer_conformance.py` 用同一个 runner 跑了三个参考适配器：

| 引擎包 | 项目根 | validate 金样 |
|---|---|---|
| `engine/analyzer_v2` | `tests/*.py` | `PY_SYNTAX` |
| `engine/analyzer_v2_go` | `go.mod` + `pkg/*_test.go` | `GO_SYNTAX` |
| `engine/analyzer_v2_java` | `src/test/java/**` | `JAVA_SYNTAX` |

runner 的 `project_root` / `roots` / `validate_fixture` 参数让同一套契约检查适用于不同语言，而不需要改动宿主。

## 故障场景

`fake_adapter.py --scenario ...` 用于负向测试宿主行为：

| 场景 | 宿主应表现 |
|---|---|
| `bad-major` | `hello` 协商失败，`E_ENGINE_PROTOCOL`，不再 spawn/analyze |
| `bad-unit` | 整批 `E_ENGINE_SCHEMA`，不写半份投影 |
| `crash` | `E_ENGINE_CRASH`，挂起请求全部失败 |
| `non-json` | `E_ENGINE_PROTOCOL`：以 `{` 开头但帧损坏（被截断的帧必须报错） |
| `noise` | 不报错：用户 conftest/引擎日志打到 fd 1 的行被跳过并记 WARN，随后仍拿到结果 |
| `slow` | 按 `limits.maxAnalyzeMs` 超时（`E_ENGINE_TIMEOUT`） |

这些场景由 `tests/test_conformance.py` 直接驱动，不要求第三方适配器实现。
