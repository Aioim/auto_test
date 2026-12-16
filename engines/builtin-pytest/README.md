# builtin-pytest

从原 `engine/` 抽出的精简 pytest 引擎分析包，也是这份精简包在仓库里的唯一正式来源。
它只保留分析链路，不包含用例生成模板、测试项目资产或供测试代码 import 的框架库。

## 目录

```text
engines/builtin-pytest/
├── autotest.engine.yaml          # v2 引擎清单：语言、运行时探测、分析、执行声明
└── scripts/
    ├── __init__.py
    ├── adapter_v2.py             # NDJSON + JSON-RPC 2.0 分析适配器
    └── semantic/
        ├── __init__.py
        ├── cache.py              # 语义单元的磁盘缓存
        ├── cases.py              # pytest 收集 → cases units（行号、标记、数据绑定）
        ├── data.py               # YAML 数据组 → data units
        ├── junit.py              # 从 JUnit 读取最近一次运行结果
        ├── model.py              # 语义单元信封（kind/uri/version/inputs/payload）
        └── yaml_min.py           # 没有 PyYAML 时的标准库 YAML 子集解析器
```

保留范围：

- `analysis` 指向 `scripts.adapter_v2`，包含 `hello`、`analyze`、`rows`、`validate`、`doctor`、`shutdown`；
- 保留 `authoring.roots` 与 `authoring.validate`，用于已有用例的编辑边界与语法校验；
- **不包含** `authoring.create` 与 `templates/case.py.tmpl`，不提供模板生成用例；
- **不包含** `src/`、`pages/`、`pyproject.toml`、`requirements.lock`、`tests/`、`test_data/`、
  环境文件或各类缓存；这些属于完整开发/样例工程、用户项目或本机环境；
- 适配器仍通过项目解释器调用 pytest 收集，需要目标环境提供 Python 3.11+、pytest 7.0+
  以及项目自身的依赖；本包不附带解释器或第三方库，也不包含无 Python 环境的静态分析实现。

## 与 V5 的关系

当前 develop 分支的 V5 桌面运行时使用 `desktop/host-core/src/v5/adapters/pytest/` 中内嵌的
pytest 适配器，`desktop/src-tauri/tauri.conf.json` 也还没有声明引擎资源映射，因此**本目录
目前是独立保留的精简引擎包，V5 宿主不会加载它，也不随 V5 安装包复制**。后续接入时需要同时
增加白名单资源映射与宿主查找（或按 V5 的 in-process 适配器方案处理），不要在运行时直接
复制整个 `engines/` 目录或把 `__pycache__` 带进安装包。

旧的 `engine/`、`desktop/sidecar/`、`desktop/resources/engines/` 与 `desktop/scripts/pack_engine.py`
在 V5 中已删除；本目录不恢复这些旧运行时。
