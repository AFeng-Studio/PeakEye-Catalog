# PeakEye-Catalog

PeakEye 商城（Android App）使用的**公开静态商品目录**。本仓库只包含公开的目录 JSON、Schema、校验脚本与 CI；
不包含 PeakEye 源码（源码在私有仓库 `PeakEye-1`），也不包含安装包（下载在公开仓库 `PeakEye-Release`）。

- 对外目录：`docs/catalog.json`（初始 `items: []`，没有真实联盟推广链接时不填任何占位数据）
- Schema：`docs/catalog.schema.json`
- 空目录兜底副本：`docs/fallback_catalog.json`
- 校验脚本：`scripts/validate_catalog.py`
- CI / Pages：`.github/workflows/validate-catalog.yml`
- 完整运营说明：`docs/README.md`（联盟申请、App 媒体备案、生成链接、编辑目录、校验、Pages、隐私、跳转规则）

## App 拉取的地址（按顺序尝试）

1. `https://afeng-studio.github.io/PeakEye-Catalog/catalog.json`
2. `https://cdn.jsdelivr.net/gh/AFeng-Studio/PeakEye-Catalog@main/docs/catalog.json`
3. `https://raw.githubusercontent.com/AFeng-Studio/PeakEye-Catalog/main/docs/catalog.json`

App 启动后（核心功能初始化完成、延迟 3 秒）会在后台自动拉取；打开商城时优先显示本地缓存；
失败静默回退旧缓存或内置空目录（页面显示“空空如也~~~”）。可通过应用配置/构建开关关闭。

## 更新目录

1. 编辑 `docs/catalog.json`：把 `updatedAt` 改为当前 UTC 时间，新增/修改商品。
   **只使用你在淘宝联盟 / 京东联盟 / 多多进宝后台手动生成的原始推广链接与官方素材地址**；
   不要编造 PID/rid/链接/素材，不要写任何密钥字段，`price_text` 必须含“以平台页面为准”。
2. 本地校验（需要 `pip install jsonschema`）：

   ```powershell
   python scripts/validate_catalog.py
   ```

3. 提交并推送到 `main`。GitHub Actions 用同一脚本校验，通过后自动部署到 GitHub Pages。

## 仓库安全

本仓库为公开仓库，仅 owner 可直接 push；其他用户只能 fork / 提 PR，不能改动 `main` 或 Pages 站点。
请勿在本仓库或 App 中放入任何 GitHub Token、AppSecret、私钥或访问凭证。
