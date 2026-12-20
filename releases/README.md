# Release 发布归档目录（纯净通用版）

本目录用于存放 `zhproof` 纯净通用版正式发布的 Windows 安装包（`zhproof-Setup-<版本>.exe`）与校验文件（`SHA256SUMS.txt`）。

- 由于安装包体积较大，除本说明文件外，目录内的二进制文件与校验文件均已被 `.gitignore` 忽略，**不会提交到 Git 仓库**。
- 普通用户请前往 [GitHub Releases](https://github.com/VIIIANYF/zh-proofreader/releases/latest) 下载正式安装包。
- 开发者在本地构建并自动归档到本目录，可运行：

```powershell
powershell -ExecutionPolicy Bypass -File packaging/build-installer.ps1 -Release
```
