"""Read-only checks of the actual contract, PNG and change log. No repair step."""

import argparse
import hashlib
import html
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True


def read_json(path):
    def invalid(value):
        raise ValueError("Invalid JSON number " + value)

    return json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=invalid)


def inside(path, root):
    return path == root or root in path.parents


def artifact(root, name, case):
    """Resolve relative and mounted paths without inspecting files outside output."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("缺少文件路径")
    name = name.replace("\\", "/")
    mount = str(case.get("output_root", "/app/output")).replace("\\", "/").rstrip("/")
    if mount and name.startswith(mount + "/"):
        name = name[len(mount) + 1:]
    path = (root / name).resolve()
    if not inside(path, root) or not path.is_file():
        raise ValueError("输出目录内找不到文件 " + name)
    if not path.stat().st_size:
        raise ValueError("文件为空 " + name)
    return path


def png_info(path, warnings):
    # Pillow's verify() stops before reading the final IEND checksum.
    raw = path.read_bytes()
    if not raw.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") or not raw.endswith(
        b"\x00\x00\x00\x00IEND\xaeB\x60\x82"
    ):
        raise ValueError("PNG 文件头或结束块不完整")
    w = int.from_bytes(raw[16:20], "big")
    h = int.from_bytes(raw[20:24], "big")
    if not w or not h or b"IDAT" not in raw:
        raise ValueError("缺少有效尺寸或图像数据")
    try:
        from PIL import Image
    except ImportError:
        warnings.append("缺 Pillow，仅检查了 PNG 文件头、尺寸、数据块标识和结束块")
    else:
        try:
            with Image.open(path, formats=["PNG"]) as im:
                im.verify()
            with Image.open(path, formats=["PNG"]) as im:
                im.load()
        except Image.DecompressionBombError:
            warnings.append("PNG 超出 Pillow 的安全解码范围，未验证像素")
    return {"width": w, "height": h, "sha256": hashlib.sha256(raw).hexdigest()}


def source_data(case_path, work, case, warnings):
    try:
        from inspect_diagram_case import inventory
        return inventory(case_path.parent)
    except Exception as exc:
        try:
            data = read_json(work / "diagram_inventory.json")
            if data.get("case_id", case.get("case_id")) == case.get("case_id"):
                return data
        except (OSError, ValueError, AttributeError):
            pass
        warnings.append(f"inventory 未能核对原图和清单（{exc}）")
        return {}


def clean(text):
    text = html.unescape(unicodedata.normalize("NFC", text))
    return re.sub(r"[ \t]+", " ", text.replace("`", "").replace("**", "").replace("\\|", "|"))


def token(name):
    """Keep short IDs like A distinct from ATP and AX."""
    name = clean(name).strip()
    left = r"(?<![A-Za-z0-9_])" if re.match(r"[A-Za-z0-9_]", name) else ""
    right = r"(?![A-Za-z0-9_])" if re.search(r"[A-Za-z0-9_]$", name) else ""
    return left + re.escape(name) + right


def relation_text(text):
    """Use corrected columns, skipping the old direction when explicitly headed."""
    header = []
    rows = []
    for line in text.splitlines():
        if "|" not in line:
            header = []
            rows.append(line)
            continue
        cells = [s.strip() for s in line.strip().strip("|").split("|")]
        if not header:
            header = [s.lower() for s in cells]
        if len(header) == len(cells):
            source = target = ""
            for i, title in enumerate(header):
                if title in ("source", "from", "起点", "源", "源节点", "出发节点"):
                    source = cells[i]
                elif title in ("target", "to", "终点", "目标", "目标节点", "靶点"):
                    target = cells[i]
                elif re.match(r"^(?:原图|原方向|原箭头|旧方向|误连|错误|修正前|before|wrong)", title):
                    cells[i] = ""
            if source and target:
                cells.append(source + " -> " + target)
        rows.append(" | ".join(cells))
    return "\n".join(rows)


def check_changes(text, data, warnings):
    text = clean(text)
    names = {}
    nodes = data.get("nodes", [])
    frequency = Counter(n["label"] for n in nodes)
    for n in nodes:
        key, label = n["id"], n["label"]
        label_re, id_re = token(label), token(key)
        if not re.search(label_re, text) or (frequency[label] > 1 and not re.search(id_re, text)):
            warnings.append(f"node 变更说明未找到节点原文或同名标识 {key}（{label}）")
        names[key] = id_re if frequency[label] > 1 else f"(?:{id_re}|{label_re})"

    body = relation_text(text)
    two = r"(?:<[-=]+>|↔|⇄|⇆|⇌|⟷|双向)"
    forward = r"(?:[-=]+>|→|⟶|⇒|↦|指向|到)"
    reverse = r"(?:<[-=]+|←|⟵|⇐)"
    bar = r"(?:⊣|┤|-+\s*\||抑制)"
    line = r"(?:—+|--+|连接)"
    counts = Counter((e["source"], e["target"], e["kind"]) for e in data.get("edges", []))
    for (src, dst, kind), expected in counts.items():
        a, b = names.get(src, token(src)), names.get(dst, token(dst))
        arrow = {"both": two, "line": line, "inhibit": f"(?:{bar}|{forward})"}.get(kind, forward)
        back = {"both": two, "line": line}.get(kind, reverse)
        note = r"\s*(?:[（(\[][^()（）\[\]\n]+[）)\]]\s*)?"
        pair = rf"(?:{a}{note}{arrow}\s*{b}|{b}{note}{back}\s*{a})"
        found = len(re.findall(pair, body))
        if found < expected:
            warnings.append(f"edge 变更说明未完整列出 {src} -> {dst} ({kind})，找到 {found}/{expected}")


def compare(data, stats, changes, warnings):
    layout = data.get("layout", {})
    wanted = layout.get("orientation", "unspecified")
    stats["target_orientation"] = wanted
    if "width" in stats:
        w, h = stats["width"], stats["height"]
        if (wanted == "portrait" and h <= w) or (wanted == "landscape" and w <= h):
            warnings.append(f"direction 输出方向不符，目标 {wanted}，实际 {w}×{h}")
        if stats["sha256"] == data.get("original", {}).get("sha256"):
            warnings.append("unchanged 输出图与原图字节完全相同，请复核是否已修改")
    if changes:
        check_changes(changes, data, warnings)


def verify(out, case_path, work):
    errors, warnings, stats = [], [], {}
    report = {"errors": errors, "warnings": warnings, "stats": stats}
    try:
        case = read_json(case_path)
        result = read_json(artifact(out, "result.json", {}))
    except (OSError, RuntimeError, ValueError) as exc:
        errors.append(f"JSON 缺失或非法（{exc}）")
        return report
    if not isinstance(case, dict):
        case = {}
        warnings.append("case.json 不是对象，无法提取契约")
    if not isinstance(result, dict) or not str(result.get("case_id") or "").strip():
        errors.append("result.json 缺 case_id")
        if not isinstance(result, dict):
            return report
    elif "case_id" in case and case["case_id"] != result["case_id"]:
        warnings.append("case_id 与输入不一致")

    contract = case.get("output_contract", {})
    if not isinstance(contract, dict):
        warnings.append("output_contract 不是字段映射，需人工对照")
        contract = {}
    changes = ""
    for key, spec in contract.items():
        spec = spec if isinstance(spec, dict) else {"value": spec}
        if spec.get("required", True) is False:
            continue
        if key not in result or result[key] is None or result[key] == "":
            errors.append(f"result.json 缺必填键 {key}")
            continue
        if spec.get("type") not in ("path", "file") and key not in ("figure", "changes"):
            continue
        try:
            path = artifact(out, result[key], case)
            if spec.get("value") and artifact(out, spec["value"], case) != path:
                warnings.append(f"{key} 路径与契约 {spec['value']} 不一致")
        except (OSError, RuntimeError, ValueError) as exc:
            errors.append(f"{key} 产物缺失或为空（{exc}）")
            continue
        if key == "figure" or path.suffix.lower() == ".png":
            try:
                info = png_info(path, warnings)
                if key == "figure" or "width" not in stats:
                    stats.update(info)
            except Exception as exc:
                errors.append(f"{key} 非有效 PNG（{exc}）")
        elif key == "changes" or path.name == "changes.md":
            try:
                changes = path.read_text(encoding="utf-8-sig")
                if not changes.strip():
                    errors.append(f"{key} 文件为空")
            except (OSError, ValueError) as exc:
                warnings.append(f"无法按 UTF-8 核对变更说明（{exc}）")
    try:
        compare(source_data(case_path, work, case, warnings), stats, changes, warnings)
    except Exception as exc:
        warnings.append(f"未能完成语义核对（{exc}）")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("--out", "--case", "--work"):
        parser.add_argument(arg, type=Path, required=True)
    args = parser.parse_args()
    out, work = args.out.resolve(), args.work.resolve()
    report = verify(out, args.case, work)
    report["ok"] = not report["errors"]
    destination = work / "delivery_check.json"
    try:
        if inside(work, out) or destination.is_symlink() or (
            destination.exists() and destination.stat().st_nlink > 1
        ):
            raise ValueError("报告路径不得位于输出目录或指向既有链接")
        work.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError) as exc:
        report["warnings"].append(f"无法写入工作区报告（{exc}）")
    print(json.dumps(report, ensure_ascii=False))
    return int(not report["ok"])


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")
    sys.exit(main())
