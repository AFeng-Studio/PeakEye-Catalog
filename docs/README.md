# PeakEye 商城 · 静态目录运营与部署说明

> 更新时间：2026-12-24
>
> **对外口径**：核心摄像头功能离线可用；商城推荐目录会在启动后后台更新，可关闭。
>
> 本文面向项目所有者 / 运维：说明联盟申请与 App 渠道备案、如何生成并填写真实推广链接、
> 编辑与校验 `catalog.json`、部署 GitHub Pages、如何关闭预取，以及隐私与安全边界。
> 所有联盟推广链接、PID/rid 与商品素材都**只能来自项目所有者手动复制或经其授权的官方联盟 API 返回**；
> Agent 不得编造、猜测、拼接、改写任何 PID、rid、推广链接或素材。

---

## 1. 这套东西由哪些文件组成

| 路径 | 作用 |
| --- | --- |
| `docs/catalog.json` | 公开静态目录（GitHub Pages 内容）。**初始 `items: []`**，没有真实链接前不得填假数据 |
| `docs/fallback_catalog.json` | 文档镜像用的兜底目录，空数组 |
| `docs/catalog.schema.json` | JSON Schema（Draft 2020-12），定义顶层与商品字段 |
| `scripts/validate_catalog.py` | 校验脚本：schema、字段、链接白名单、占位符、密钥字段扫描；非零退出码表示失败 |
| `.github/workflows/validate-catalog.yml` | push / PR 自动校验；官方仓库 main push 时可选部署 `docs/` 到 Pages |
| `CamLink-Phone/app/src/main/assets/mall_config.json` | App 内置商城配置（网址、延迟、超时、TTL、白名单） |
| `CamLink-Phone/app/src/main/assets/fallback_catalog.json` | App 内置兜底目录（初始 `items: []`） |
| `CamLink-Phone/app/src/main/java/com/camlink/streamer/mall/` | 商城数据层：配置、解析、链接校验、缓存、HTTP、仓库/预取、外链跳转 |
| `CamLink-Phone/app/src/main/java/com/camlink/streamer/store/` | 商城页 UI（仍是原来的独立 Activity + 双列卡片/分类/顶栏） |

App 侧已删除旧的 `ads/` 包（`AdRouter`、Custom Tabs、`AdMetrics`、`DeviceId`、`RemoteAdSource`）、
旧 `assets/store.json` 与 12 张演示占位图；**没有内置任何假商品占位**。

---

## 2. 数据流与性能（App 侧）

```
正常启动 → 核心摄像头功能初始化（原流程不变）
        → 商城模块排队一个延迟任务（prefetch_delay_ms 默认 3000ms）
        → 延迟到点后在后台线程：按 catalog_urls 顺序 HTTPS GET（每个超时 prefetch_timeout_ms）
        → 成功：整份校验通过 → 原子写 filesDir/mall/catalog.json + cache-meta.json
          失败：静默保留旧缓存；没有缓存就用内置 fallback
用户打开商城 → 立即渲染内存/磁盘缓存（不等待网络）
        → 缓存过期（cache_ttl_hours 默认 24h）且网络可用：后台刷新一次，失败保留旧内容
        → 顶栏“刷新推荐”按钮：手动重新拉取（同样单飞、静默失败）
```

- **不阻塞启动**：`schedulePrefetchIfNeeded()` 只做判断并在调度器排队，马上返回；真正的 GET 在后台线程。
- **不弹窗、不自动打开商城、不轮询、不高频重试**：只有一次延迟预取；没有后台定时器。
- **缓存优先**：读路径永远只碰内存 → 磁盘缓存 → 内置 fallback。
- **整份失败 vs 单条跳过**：JSON 解析失败或顶层 schema 不合法（`schemaVersion != 1`、缺 `updatedAt`/`items` 等）
  整份不采用；单个 item 字段缺失/类型不对只跳过这一条。
- **外链不合法**：字段本身合法但 `url` 不是 https / 域名不在白名单 / 含占位符时，卡片保留，
  按钮禁用并显示“链接不可用”；点击不跳转。
- **请求头**：`Accept: application/json`、`Cache-Control: no-cache`；缓存来源 URL 与当前镜像一致时带
  `If-None-Match: <ETag>`；304 视为未变化（刷新 fetchedAt、保留正文）。
  **不携带 Cookie、账号或任何设备标识**；`?v=<updatedAt>` 可选（本实现用 ETag 条件请求，不追加参数到联盟链接）。
- **重定向**：不自动跟随；手动最多 3 跳，每一跳必须是 https。
- **响应上限** 256KB；连接/读取受 `prefetch_timeout_ms` 约束（另检查整体截止时间）。
- **空目录**：商城页只显示一行小字 **“空空如也~~~”**；不报错、不放假商品。
- **核心功能不受影响**：断网、JSON 失败、全部 URL 失败、非法链接都只影响商城展示层；
  摄像头局域网推流/预览与商城模块无依赖。隐私同意前或 `mall_enabled=false` 时一次商城请求都不发。

### 跳转顺序（产品口径：优先打开购物 App）

1. 点击时再次校验目录里的**原始 URL**（只允许 https + `allowed_link_domains` 白名单 + 无占位符）；
2. 按 `merchant` 映射到客户端写死的购物 App 包名（**不从目录 JSON 读包名**）：
   - `taobao` → `com.taobao.taobao`
   - `jd` → `com.jingdong.app.mall`
   - `pdd` → `com.xunmeng.pinduoduo`
   用 `Intent.ACTION_VIEW` + `setPackage(该包名)` 加载**同一个原始 URL**；
3. 没装/不接受（`ActivityNotFoundException` 等）→ 同一个 `Uri`、不带包名交给系统默认浏览器；
4. 都失败或校验不通过 → 不跳转，提示“链接不可用”。

**绝不**：使用自建 redirect、WebView、Custom Tabs、自拼 deeplink（`taobao://` 等）、追加 UTM 或任何参数、
改写联盟链接、保存支付/地址信息、内置广告或统计 SDK、做站内支付。
购物 App 是否接管某条短链由平台自己的 App Links 决定；个别链接可能只能走浏览器。

---

## 3. 项目所有者要先人工完成的事（Agent 不替代）

- 注册淘宝联盟 / 京东联盟 / 多多进宝，完成**实名认证与收款绑定**。
- 将推广渠道备案为 **App 客户端**（不是网站），按各联盟的媒体/渠道报备流程提交 App 信息。
- 在联盟后台选择要推广的商品，生成带你的 PID/rid 的**推广链接**；
  保存/下载联盟后台提供的**官方商品素材（图片）**。
- 把真实链接与官方图片地址填入 `docs/catalog.json` 并校验、提交、推送（手工从联盟后台复制，或在项目所有者授权下用官方联盟 API 搜索并取回；不改变原始链接参数）。
- 收入依法申报纳税；未来身份/合规要求变化时，按规则停止或剥离营利性推广功能。

> 联盟后台的具体入口、资质要求、佣金规则会变，以各平台官方文档/后台为准。

### 关于素材与链接的红线

- `url` 必须是原始联盟推广链接，带上你的 PID/rid，**原样复制**（官方联盟 API 返回的 `//...` 链接只补 `https:` 前缀，不改参数）；不得自己拼参数或改写。
- `image_url` 只能使用**该商品在对应联盟后台提供的官方素材地址（https）**（含官方联盟 API 返回的 `item_basic_info.pict_url`）；不盗图、不跨商品用图、
  不使用非联盟官方图；也不要内嵌 base64。
- 不得把 `appSecret`、`privateKey`、`accessToken`、`password` 等任何密钥字段写进客户端/静态目录；
  静态目录是公开的，只放公开的联盟推广链接与图片地址。
- 示例/演示链接（`example.com`、`REPLACE_WITH`、`YOUR_PID`、`file:///android_asset/...`）一律不可上线；
  校验脚本会把它们判为错误。

---

## 4. 编辑 `docs/catalog.json`

顶层：

```json
{
  "schemaVersion": 1,
  "updatedAt": "2026-12-24T00:00:00Z",
  "items": []
}
```

`items[]` 每条商品：

| 字段 | 必填 | 类型 | 说明 |
| --- | --- | --- | --- |
| `id` | 是 | string | 唯一，不含空格/空白 |
| `title` | 是 | string | 商品标题，不虚假夸大 |
| `description` | 否 | string | 简短场景说明 |
| `category` | 否 | string | 分类标签，如 支架 / 补光灯 / 麦克风 |
| `image_url` | 是 | string | https，对应商品的联盟官方素材地址 |
| `price_text` | 是 | string | 价格提示，**必须含“以平台页面为准”** |
| `merchant` | 是 | string | `taobao` / `jd` / `pdd` |
| `url` | 是 | string | 原始联盟推广链接（含 PID/rid），必须 https 且域名在白名单内 |
| `enabled` | 是 | boolean | 只有 `true` 才展示（必须真布尔，不能是字符串） |
| `sort` | 是 | number | 越小越靠前 |
| `updated_at` | 否 | string | 带时区的 ISO-8601 时间 |

编辑步骤：

1. 把 `updatedAt` 改成当前 UTC 时间（例如 `2026-12-24T01:30:00Z`）；改动的那一条填 `updated_at`（可选）。
2. 从联盟后台**逐条原样复制**推广链接 → `url`（或使用项目所有者授权的官方联盟 API 返回的 `publish_info.coupon_share_url` / `click_url`）；官方素材地址 → `image_url`；填标题/说明/分类/价格提示；
   `price_text` 统一写成「预估到手 ¥X」（2026-12-29 口径；不带“以平台页面为准”）。
3. `sort` 小的在前；App 展示目录里全部 `enabled:true` 的商品，**不再有全目录总条数 `max_items` 截断**；
   每个 `category` 至少 3 条（无上限；2026-12-30 用户取消每类数量上限，校验脚本只检下界）；`enabled:false` 只是隐藏。
4. 运行校验：

   ```powershell
   python scripts/validate_catalog.py
   # 或显式：python scripts/validate_catalog.py docs/catalog.json docs/fallback_catalog.json
   ```

   依赖：`pip install jsonschema`。校验通过会打印 `[OK] ...` 与 `全部 N 个 catalog 校验通过`；
   失败会列出每条错误并以非零码退出。
5. `git add docs/catalog.json` → 提交并推送（或提 PR，Actions 自动再校验）。

校验脚本会尝试读 `CamLink-Phone/app/src/main/assets/mall_config.json` 里的 `allowed_link_domains`；
公开的 `PeakEye-Catalog` 仓库没有源码时会自动用脚本内置的白名单（与 App 默认值一致）。
改白名单时请用 `--config <配置文件>` 指定与 App 同步的 `mall_config.json`。

---

## 5. 部署 GitHub Pages（目录放在公开的 `PeakEye-Catalog` 仓库）

> **三个独立仓库的分工（2026-12-24 明确）：**
> - `PeakEye-1`：**私有源码仓库**，绝对不要设为公开；里面这份 `docs/` 只是开发/校验副本。
> - `PeakEye-Release`：**公开用户下载仓库**（只放安装包/Release，不放目录）。
> - `PeakEye-Catalog`：**公开静态商品目录仓库**，Pages 从它自己的 `docs/` 发布。
> - App 只访问 `PeakEye-Catalog` 的公开静态地址；私有源码仓库不参与对外分发。

1. 公开仓库 `PeakEye-Catalog` 根目录需要三样东西（本私有仓库的 `docs/` 是同一份模板）：
   `docs/`（`catalog.json` + `catalog.schema.json` + `fallback_catalog.json`）、
   `scripts/validate_catalog.py`、`.github/workflows/validate-catalog.yml`。
   以后目录的日常修改直接发生在 `PeakEye-Catalog`（那里是唯一发布源）。
2. 在 `PeakEye-Catalog` 仓库 **Settings → Pages → Build and deployment → Source：GitHub Actions**。
3. push 到 `PeakEye-Catalog` 的 `main` 且改动 `docs/**` 等路径时，workflow：
   - `validate` job 先跑 `scripts/validate_catalog.py`；
   - 通过后 `deploy` job（条件写死 `github.repository == 'AFeng-Studio/PeakEye-Catalog'`，
     私有仓库 `PeakEye-1` 和下载仓库 `PeakEye-Release` 永远不会部署）用官方 Actions
     上传 `docs/` 并 deploy 到 Pages。
4. 目录地址（已写入 App 的 `catalog_urls`，按顺序尝试）：
   - `https://afeng-studio.github.io/PeakEye-Catalog/catalog.json`
   - `https://cdn.jsdelivr.net/gh/AFeng-Studio/PeakEye-Catalog@main/docs/catalog.json`
   - `https://raw.githubusercontent.com/AFeng-Studio/PeakEye-Catalog/main/docs/catalog.json`

私有仓库 `PeakEye-1` 里同样有一份 workflow：它只会在 push 时跑校验（deploy 条件不匹配私有仓库），
不会对外发布任何东西。若 Pages 还没开启、或改了仓库名/自定义域名：前一个镜像失败会自动尝试下一个；
同时改 `CamLink-Phone/app/src/main/assets/mall_config.json` 的 `catalog_urls` 与
`docs/catalog.schema.json` 的 `$id`（必须全部 https）。
push/PR 只做 JSON 校验，**不抓取联盟链接**（避免平台风控），也不做定时巡检。
`PeakEye-Release` 只用于放 Windows/Android 安装包和 Release 资产，不放商品目录。

---

## 6. App 内置配置（`assets/mall_config.json`）

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `mall_enabled` | `true` | 官方构建默认开。false → 隐藏商城入口、无任何商城请求 |
| `prefetch_on_start` | `true` | false → 启动后不自动预取（零请求）；打开商城时缓存过期的后台刷新/手动“刷新推荐”仍可用 |
| `prefetch_delay_ms` | `3000` | 启动后延迟多久排预取（0..60000） |
| `prefetch_timeout_ms` | `3000` | 每个镜像请求的超时（500..30000） |
| `cache_ttl_hours` | `24` | 缓存新鲜度（1..720） |
| `background_poll` | `false` | **固定 false**（写 true 也会被忽略） |
| `auto_open_mall` | `false` | **固定 false**（写 true 也会被忽略） |
| `catalog_urls` | 上述三个 https 镜像 | 按顺序尝试；非 https/不合法的条目会被忽略 |
| `allowed_link_domains` | 淘宝/天猫/京东/拼多多官方域名（见文件） | 命中规则：`host == 域名` 或 `host.endswith("." + 域名)`（含子域名） |

### 构建开关（Gradle 属性，覆盖 JSON）

```powershell
# 开源构建 / 不想要商城的构建：隐藏入口 + 商城零请求
gradle :app:assembleRelease -PmallEnabled=false

# 仅关闭启动预取（手动刷新仍可用）
gradle :app:assembleRelease -PprefetchOnStart=false
```

（在 `CamLink-Phone/` 目录用 Gradle 8.7 + JDK 17 + Android SDK；本项目没有 `gradlew` wrapper。
正式发版仍走 `tools/build_release.ps1`，它会把 `-PmallEnabled` / `-PprefetchOnStart` 透传给 Gradle。）

- 官方构建默认启用（`mall_enabled` 与 `prefetch_on_start` 均为 `true`）。
- **企业内网 / 气隙模式**：设置 `mall_enabled=false` 与 `prefetch_on_start=false`（或 `-PmallEnabled=false -PprefetchOnStart=false`）。
  商城模块不会发起任何商城网络请求。版本更新检查另有独立地址（`-PupdateJsonUrl=`；为空时 `UpdateConfig.JSON_URL` 为空，不发请求），
  需要彻底不出网时也别传该地址和 `-PadsBaseUrl=`。
- 开源构建去掉商城入口不需要 DRM/反修改；本项目不做任何反修改手段，也**未修改现有开源许可证**。

---

## 7. 隐私、宣传口径与合规

- 隐私政策（App 内 `assets/privacy_policy.txt`，v1.2，2026-12-24）已写明：
  - 同意且启动完成后，会**延迟异步请求公开托管的静态商品目录**（GitHub Pages / jsDelivr / raw），
    请求不携带 Cookie、账号、设备标识或任何个人信息；也不会后台轮询。
  - 目录会在启动后后台更新，**可在构建/配置里关闭**（`mall_enabled` / `prefetch_on_start`）。
  - 点击商品会使用原始联盟链接跳转第三方平台（优先购物 App，回退浏览器）；平台行为由平台负责；
    App 不收集支付信息、地址或订单信息，不做站内支付。
  - 不收集手机号、地址、支付信息；不生成安装 UUID；不做商品点击统计（已删除本地 `ad_events.jsonl` 写入）；
    不内置广告 SDK，不集成第三方统计 SDK。
- 宣传口径统一为：**“核心摄像头功能离线可用；商城推荐目录会在启动后后台更新，可关闭。”**
- `ConsentStore.POLICY_VERSION` 已在 2026-12-24 从 4 升到 5：隐私政策实质变化，老用户升级后会重新确认。
- 若以后要做点击统计：只能本地匿名记录且不上传；**当前默认不做**。
- 软件全免费、无需登录（2026-12-24 起）：
  - PC 端 `camlink/features.py`：`WATERMARK_ENABLED = False`（所有人不显示水印）、`ACCOUNT_ENABLED = False`
    （隐藏登录入口，不发起账号检查/登录请求；账号相关代码保留，把开关改回 True 即恢复）。
  - 隐私/协议中不再有“免费版带水印、开通 VIP 去水印”的承诺；不要求注册或登录。

---

## 8. 测试与验收速查

```powershell
# Android 本地 JVM 单测（含新增 mall 解析/链接校验/缓存/预取/镜像回退/304 等）
cd CamLink-Phone
gradle :app:testDebugUnitTest --console=plain

# 校验 catalog + fallback
python scripts/validate_catalog.py
```

覆盖的场景：断网启动仍可用、预取不阻塞（只排延迟任务）、关闭预取零请求、`mall_enabled=false` 零请求、
JSON 失败回退/保留旧缓存、单条字段错误只跳过该条、非法 URL 拒绝、空列表“空空如也~~~”、
镜像按顺序回退、ETag/304、缓存优先、TTL 过期等。详见 `CamLink-Phone/app/src/test/java/com/camlink/streamer/mall/`。

上架前提醒：`docs/catalog.json` 初始为空是**有意为之**。等你在联盟后台拿到真实推广链接后
（或经项目所有者授权，用私有仓库 `PeakEye-1/tools/taobao_union/tb_union.py` 调用官方升级版物料搜索 API），
按第 4 节填写 → 运行校验 → 推送 → 等 Pages 部署完成，再在 App 打开商城（或手动刷新）验证。
