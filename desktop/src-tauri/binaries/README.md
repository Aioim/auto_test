# PyInstaller 产物（当前不打包）

桌面端不再伴随 Python sidecar：运行时由 Rust 宿主（`desktop/host-core`）接管文件、
项目配置、工作区、运行账本与运行执行，引擎适配器由宿主直接拉起。

- `tauri.conf.json` 没有 `bundle.externalBin`，不会打包或启动本目录里的可执行文件。
- 本目录只为历史参照保留；`desktop/sidecar` 的构建脚本仍可产出参照二进制，但产物
  不应再接入 Tauri 包。
- 生产打包只需要随包的 pytest 引擎资源，不需要 Python sidecar 二进制。
