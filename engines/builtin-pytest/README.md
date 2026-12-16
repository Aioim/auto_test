# builtin-pytest

随 AutoTest Desktop 发布的内置 pytest 引擎包。这里是它在仓库里的**唯一正式来源**；
`desktop/src-tauri/target/**/engines/builtin-pytest` 只是构建产物，不要手工修改或提交。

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

当前只保留宿主“打开项目 → 列出已有用例 / 数据 → 展示信息”的链路：

- `analysis` 指向 `scripts.adapter_v2`，由宿主按项目解释器启动；
- 保留 `authoring.roots` 与 `authoring.validate`，用于已有用例的编辑边界和语法校验；
- **不包含** `authoring.create` 与 `templates/case.py.tmpl`，不再提供模板生成用例；
- **不包含** `src/`、`pages/`、`pyproject.toml`、`requirements.lock`，这些是开发/样例工程
  或测试代码自行引用的框架库，不是这个内置引擎包的运行时依赖；
- **不包含** `tests/`、`test_data/`、环境文件和各类缓存，它们属于用户项目或本机环境。

`execution` 段仍保留为下一步执行功能的声明；真正执行 pytest 仍需要用户项目的 Python
环境以及项目自己的依赖（pytest、Playwright 等），本包不附带解释器或第三方库。
当前适配器通过项目解释器执行 pytest 收集，因此“无 Python 环境也能列出用例”的静态分析
尚未实现。

## 打包与开发

- 桌面打包：`desktop/src-tauri/tauri.conf.json` 把本目录的清单、README 和 Python
  文件逐项（白名单）复制到 `<resources>/engines/builtin-pytest`，不会把
  `__pycache__` 等本地缓存带进安装包；
- 独立打包/校验：`python desktop/scripts/pack_engine.py --out <目录>`，
  加 `--check` 可校验产物；
- 调试构建：宿主在 `engines/builtin-pytest` 查找开发用内置引擎；
  设置 `AUTOTEST_BUILTIN_ENGINE` 可覆盖。

`engine/` 仍是完整的 Python 框架、示例项目和引擎开发/测试工程，不会被桌面安装包整体打包。
