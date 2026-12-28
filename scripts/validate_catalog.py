#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PeakEye 商城静态目录校验脚本。

用法（在仓库根目录或任意目录均可，默认路径按脚本位置解析）：
    python scripts/validate_catalog.py
    python scripts/validate_catalog.py docs/catalog.json docs/fallback_catalog.json
    python scripts/validate_catalog.py --schema docs/catalog.schema.json --config <mall_config.json> <catalog.json>

检查项：
  - JSON 可解析；jsonschema（Draft 2020-12）校验符合 docs/catalog.schema.json；
  - id 唯一、不含空白；必填字段齐全、类型正确（enabled 必须 bool、sort 必须 number）；
  - url / image_url 为 https，且结构合法（无 userinfo、非 443 端口、非 IP、无空白/控制字符）；
  - url 的 host 在 allowed_link_domains 白名单内（域名及其子域名）；
  - url 不含占位符（REPLACE_WITH / YOUR_PID / ${ / < 等）；
  - price_text 统一为「预估到手 ¥X」；updatedAt / updated_at 为带时区的 ISO-8601 时间；
  - 每个 category 3–4 条商品（最少 3、最多 4；不设全目录总上限）；
  - 递归扫描疑似密钥字段（appSecret / privateKey / accessToken / password / secret / token ...）；
  - 顶层 schemaVersion 为 1。

失败时打印错误列表并以非零退出码结束；通过时打印 OK。
需要 `jsonschema`：`pip install jsonschema`。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SCHEMA = ROOT / "docs" / "catalog.schema.json"
DEFAULT_CONFIG = ROOT / "CamLink-Phone" / "app" / "src" / "main" / "assets" / "mall_config.json"
DEFAULT_CATALOGS = [ROOT / "docs" / "catalog.json", ROOT / "docs" / "fallback_catalog.json"]

DEFAULT_ALLOWED_DOMAINS = [
    "taobao.com", "tmall.com", "s.click.taobao.com", "uland.taobao.com",
    "jd.com", "u.jd.com", "union-click.jd.com",
    "pinduoduo.com", "yangkeduo.com", "mobile.yangkeduo.com",
]

PLACEHOLDER_TOKENS = [
    "replace_with", "your_pid", "your_rid", "your_id", "your_union", "your_app",
    "your_site", "your_link", "placeholder", "todo", "${", "{{", "<", ">",
    "%3c", "%3e", "%24%7b",
]

SECRET_KEY_HINTS = [
    "appsecret", "app_secret", "privatekey", "private_key", "accesstoken", "access_token",
    "password", "passwd", "pwd", "apikey", "api_key", "apisecret", "api_secret",
    "secret", "token",
]

HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")


def load_allowed_domains(config_path: Path) -> list[str]:
    try:
        data = json.loads(config_path.read_text(encoding="utf-8-sig"))
        doms = data.get("allowed_link_domains")
        if isinstance(doms, list) and doms and all(isinstance(d, str) and d.strip() for d in doms):
            return [d.strip().lower() for d in doms]
    except Exception:
        pass
    return list(DEFAULT_ALLOWED_DOMAINS)


def host_allowed(host: str, allowed: list[str]) -> bool:
    h = host.lower()
    for d in allowed:
        d = d.strip().lower().strip(".")
        if d and (h == d or h.endswith("." + d)):
            return True
    return False


def has_placeholder(value: str) -> bool:
    low = value.lower()
    return any(tok in low for tok in PLACEHOLDER_TOKENS)


def is_iso_time(value: object) -> bool:
    if not isinstance(value, str):
        return False
    text = value.strip()
    if not text or not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$", text):
        return False
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return False
    return dt.tzinfo is not None


def check_url(raw: object, allowed: list[str] | None, where: str, errors: list[str]) -> None:
    """校验一条 https URL；allowed=None 表示不检查域名白名单（图片地址）。"""
    if not isinstance(raw, str) or not raw:
        return  # schema 已报必填/类型错误
    if not raw.startswith("https://"):
        errors.append(f"{where}: 必须使用 https://（当前：{raw[:60]}）")
        return
    if raw != raw.strip() or any(ch.isspace() or ord(ch) < 0x20 for ch in raw):
        errors.append(f"{where}: 含首尾空白或控制字符")
        return
    if "\\" in raw:
        errors.append(f"{where}: 含反斜杠，拒绝")
        return
    if has_placeholder(raw):
        errors.append(f"{where}: 含占位符（REPLACE_WITH / YOUR_PID 等）")
        return
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError as exc:
        errors.append(f"{where}: URL 解析失败（{exc}）")
        return
    if parts.scheme.lower() != "https":
        errors.append(f"{where}: scheme 不是 https")
        return
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        errors.append(f"{where}: 不允许 userinfo（@）")
        return
    if port not in (None, 443):
        errors.append(f"{where}: 不允许非 443 端口")
        return
    host = (parts.hostname or "").lower()
    if not host or host.endswith(".") or ":" in host:
        errors.append(f"{where}: host 不合法")
        return
    if host.replace(".", "").isdigit() or not HOST_RE.match(host):
        errors.append(f"{where}: host 不是合法域名（不能是 IP 字面量）")
        return
    if allowed is not None and not host_allowed(host, allowed):
        errors.append(f"{where}: 域名 {host} 不在 allowed_link_domains 白名单内")


def scan_secret_fields(node: object, path: str, errors: list[str]) -> None:
    if isinstance(node, dict):
        for key, val in node.items():
            norm = re.sub(r"[^a-z0-9]", "", str(key).lower())
            if any(h in norm for h in SECRET_KEY_HINTS):
                errors.append(f"{path}.{key}: 疑似密钥字段（禁止出现在客户端/静态目录里）")
            scan_secret_fields(val, f"{path}.{key}", errors)
    elif isinstance(node, list):
        for i, val in enumerate(node):
            scan_secret_fields(val, f"{path}[{i}]", errors)


def validate_file(catalog_path: Path, schema_path: Path, allowed: list[str]) -> list[str]:
    errors: list[str] = []
    try:
        raw_text = catalog_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        return [f"读不到文件：{exc}"]
    try:
        data = json.loads(raw_text)
    except Exception as exc:
        return [f"JSON 解析失败：{exc}"]

    size_kb = len(raw_text.encode("utf-8")) / 1024.0
    if size_kb > 200:
        print(f"[warn] {catalog_path}: {size_kb:.1f}KB 超过建议的 200KB（建议压缩，图片用 URL 不内嵌）")

    # 1) JSON Schema（Draft 2020-12）
    try:
        import jsonschema  # type: ignore
    except ImportError:
        errors.append("缺少 jsonschema 依赖：请先 `pip install jsonschema`")
        jsonschema = None
    if jsonschema is not None:
        try:
            schema = json.loads(schema_path.read_text(encoding="utf-8-sig"))
            validator = jsonschema.Draft202012Validator(schema)
            for err in sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path)):
                loc = ".".join(str(p) for p in err.absolute_path) or "$"
                errors.append(f"schema {loc}: {err.message}")
        except Exception as exc:
            errors.append(f"读取/应用 schema 失败：{exc}")

    # 2) 额外语义检查（schema 校验不过也尽量都跑，方便一次看全）
    if not isinstance(data, dict):
        errors.append("顶层不是 JSON 对象")
        return errors

    scan_secret_fields(data, "$", errors)

    if data.get("schemaVersion") != 1 or isinstance(data.get("schemaVersion"), bool):
        errors.append("schemaVersion 必须为数字 1")
    if not is_iso_time(data.get("updatedAt")):
        errors.append("updatedAt 必须是带时区的 ISO-8601 时间（如 2026-12-24T00:00:00Z）")

    items = data.get("items")
    if not isinstance(items, list):
        errors.append("items 必须是数组")
        return errors

    seen: dict[str, int] = {}
    for i, item in enumerate(items):
        where = f"items[{i}]"
        if not isinstance(item, dict):
            errors.append(f"{where}: 不是对象")
            continue
        item_id = item.get("id")
        if isinstance(item_id, str):
            if not item_id or any(ch.isspace() for ch in item_id):
                errors.append(f"{where}.id: 不能为空或含空白字符")
            if item_id in seen:
                errors.append(f"{where}.id: 重复，与 items[{seen[item_id]}] 相同（{item_id}）")
            else:
                seen[item_id] = i
        else:
            errors.append(f"{where}.id: 必填字符串")

        title = item.get("title")
        if not isinstance(title, str) or not title.strip():
            errors.append(f"{where}.title: 必填非空字符串")

        price = item.get("price_text")
        if not isinstance(price, str) or not re.fullmatch(r"预估到手 ¥[0-9]+(?:\.[0-9]+)?", price):
            errors.append(f"{where}.price_text: 必须为“预估到手 ¥X”格式，不带“以平台页面为准”")

        if not isinstance(item.get("enabled"), bool):
            errors.append(f"{where}.enabled: 必须是布尔值 true/false")

        sort = item.get("sort")
        if isinstance(sort, bool) or not isinstance(sort, (int, float)):
            errors.append(f"{where}.sort: 必须是数字")

        merchant = item.get("merchant")
        if merchant not in ("taobao", "jd", "pdd"):
            errors.append(f"{where}.merchant: 必须是 taobao / jd / pdd 之一")

        check_url(item.get("url"), allowed, f"{where}.url", errors)
        check_url(item.get("image_url"), None, f"{where}.image_url", errors)

        if "updated_at" in item and not is_iso_time(item.get("updated_at")):
            errors.append(f"{where}.updated_at: 出现时必须是带时区的 ISO-8601 时间")

        for opt in ("description", "category"):
            if opt in item and not isinstance(item.get(opt), str):
                errors.append(f"{where}.{opt}: 出现时必须是字符串")

    # 每个栏目 3–4 条（全目录不设总条数上限；每栏最少3、最多4）。
    category_counts: dict[str, int] = {}
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        category = item.get("category")
        if not isinstance(category, str) or not category.strip():
            continue
        category_counts[category] = category_counts.get(category, 0) + 1
    for category, count in sorted(category_counts.items()):
        if count > 4:
            errors.append(f"category {category!r}: 有 {count} 条商品，超过每栏目最多 4 条的上限")
        if count < 3:
            errors.append(f"category {category!r}: 只有 {count} 条商品，不足每栏目最少 3 条的要求")

    return errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Validate PeakEye mall static catalog JSON.")
    ap.add_argument("catalogs", nargs="*", help="要校验的 catalog 文件（默认：docs/catalog.json + docs/fallback_catalog.json）")
    ap.add_argument("--schema", default=str(DEFAULT_SCHEMA), help="JSON Schema 路径")
    ap.add_argument("--config", default=str(DEFAULT_CONFIG), help="读取 allowed_link_domains 的 mall_config.json")
    args = ap.parse_args(argv)

    schema_path = Path(args.schema)
    if not schema_path.exists():
        print(f"[FAIL] 找不到 schema：{schema_path}", file=sys.stderr)
        return 2
    allowed = load_allowed_domains(Path(args.config))
    catalogs = [Path(p) for p in args.catalogs] if args.catalogs else [p for p in DEFAULT_CATALOGS if p.exists()]
    if not catalogs:
        print("[FAIL] 没有可校验的 catalog 文件", file=sys.stderr)
        return 2

    failed = 0
    for cat in catalogs:
        errors = validate_file(cat, schema_path, allowed)
        if errors:
            failed += 1
            print(f"[FAIL] {cat} — {len(errors)} 个错误")
            for e in errors:
                print(f"  - {e}")
        else:
            try:
                n = len(json.loads(cat.read_text(encoding="utf-8-sig")).get("items", []))
            except Exception:
                n = 0
            print(f"[OK] {cat} — schema/字段/链接/密钥检查全部通过（{n} 条商品）")

    if failed:
        print(f"\n共 {failed}/{len(catalogs)} 个文件未通过校验", file=sys.stderr)
        return 1
    print(f"\n全部 {len(catalogs)} 个 catalog 校验通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
