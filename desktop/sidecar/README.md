# Sidecar

桌面端的 JSON-RPC sidecar 入口。

- 只放**桌面相关**的 IPC / 进程封装；
- 数据引擎（DB/Git/脱敏/基线）复用 `../../engine` 的 Python 包；
- 不要把 `engine/src` 复制一份进来。

开发：

```powershell
cd desktop\sidecar
pip install -e ..\..\engine
# 或临时指定：
$env:PYTHONPATH = "..\..\engine\src"
python -m autotest_core
```

打包：

```powershell
pyinstaller --onefile --name autotest-core --paths ..\..\engine\src autotest_core\__main__.py
```

产物按 target triple 放到 `../src-tauri/binaries/`。
