# Sidecar binaries

PyInstaller output goes here, named by target triple:

```
autotest-core-x86_64-pc-windows-msvc.exe
autotest-core-aarch64-apple-darwin
autotest-core-x86_64-apple-darwin
autotest-core-x86_64-unknown-linux-gnu
```

Then add to `tauri.conf.json`:

```json
"bundle": {
  "externalBin": ["binaries/autotest-core"]
}
```
