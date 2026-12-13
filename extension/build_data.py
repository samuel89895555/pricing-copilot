"""
把 CSV 和政策文档打包成 extension/data.js, 让插件离线可用。

每次改了 data/ 下的东西, 重新跑一次:
    python extension/build_data.py
"""
import csv, json, re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent / "data.js"


def parse_front_matter(raw):
    meta, body = {}, raw
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) >= 3:
            for line in parts[1].strip().splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip()
            body = parts[2]
    return meta, body


def split_by_heading(body):
    blocks, heading, buf = [], "Introduction", []
    for line in body.splitlines():
        if line.startswith("## "):
            if "".join(buf).strip():
                blocks.append((heading, "\n".join(buf).strip()))
            heading, buf = line[3:].strip(), []
        elif line.startswith("# "):
            continue
        else:
            buf.append(line)
    if "".join(buf).strip():
        blocks.append((heading, "\n".join(buf).strip()))
    return blocks


products = []
with open(ROOT / "data" / "products.csv", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        products.append([r["sku"], r["name"], r["category"], r["brand"], r["tier"]])

# 列式存储, 比一行一个对象小很多
pricing = []
with open(ROOT / "data" / "pricing.csv", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        pricing.append([r["sku"], r["country"], r["month"],
                        float(r["list_price"]), float(r["net_price"]),
                        float(r["unit_cost"]), int(r["qty"])])

chunks = []
for path in sorted((ROOT / "data" / "policies").glob("*.md")):
    meta, body = parse_front_matter(path.read_text(encoding="utf-8"))
    countries = [c.strip() for c in meta.get("countries", "ALL").split(",")]
    audience = [a.strip() for a in meta.get("audience", "").split(",") if a.strip()]
    for i, (heading, text) in enumerate(split_by_heading(body)):
        chunks.append({
            "chunk_id": f"{meta.get('doc_id', path.stem)}#{i}",
            "doc_id": meta.get("doc_id", path.stem),
            "title": meta.get("title", path.stem),
            "heading": heading,
            "text": text,
            "countries": countries,
            "audience": audience,
            "updated": meta.get("updated", ""),
        })

strings = json.loads((ROOT / "data" / "strings.json").read_text(encoding="utf-8"))

payload = {
    "strings": strings,
    "product_fields": ["sku", "name", "category", "brand", "tier"],
    "pricing_fields": ["sku", "country", "month", "list_price",
                       "net_price", "unit_cost", "qty"],
    "products": products,
    "pricing": pricing,
    "policy_chunks": chunks,
}

js = ("// 自动生成, 不要手改。改 data/ 下的源文件后运行:\n"
      "//   python extension/build_data.py\n"
      "export const DATA = " + json.dumps(payload, ensure_ascii=False) + ";\n")
OUT.write_text(js, encoding="utf-8")
print(f"{OUT.name}: {len(products)} 产品, {len(pricing)} 价格行, "
      f"{len(chunks)} 政策块, {len(strings['languages'])} 种语言, "
      f"{OUT.stat().st_size/1024:.0f} KB")
