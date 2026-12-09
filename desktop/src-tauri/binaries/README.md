# Sidecar binaries

PyInstaller output goes here, named by target triple:

```
autotest-core-x86_64-pc-windows-msvc.exe
autotest-core-aarch64-apple-darwin
autotest-core-x86_64-apple-darwin
autotest-core-x86_64-unknown-linux-gnu
```

Build from `desktop/sidecar`:

```powershell
.\build.ps1
# or
bash ./build.sh
```

Then add to `tauri.conf.json`:

```json
"bundle": {
  "externalBin": ["binaries/autotest-core"]
}
```
