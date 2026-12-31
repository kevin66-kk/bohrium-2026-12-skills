"""Check a G03 delivery without writing to any delivered file."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import tempfile

from PIL import Image, ImageChops


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def invalid_number(value):
    raise ValueError(f"invalid JSON number {value}")


def read_object(path, issues):
    try:
        obj = json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=invalid_number)
        if not isinstance(obj, dict):
            raise ValueError("需要 JSON 对象")
        return obj
    except (OSError, ValueError, RecursionError) as exc:
        issues.append(f"json: {path.name} 缺失或无效 ({exc})")
        return {}


def check_contract(case, result, errors, warnings):
    if result.get("case_id") is None or not str(result["case_id"]).strip():
        errors.append("missing: result.json 缺 case_id")
    elif "case_id" in case and result["case_id"] != case["case_id"]:
        warnings.append("case_mismatch: case_id 与 case.json 不符")
    contract = case.get("output_contract")
    if not isinstance(contract, dict):
        warnings.append("contract: 无法读取 output_contract，需核对必填键")
        return
    for key, spec in contract.items():
        spec = spec if isinstance(spec, dict) else {}
        if key not in result:
            if spec.get("required", True):
                errors.append(f"missing: result.json 缺必填键 {key}")
        elif "value" in spec and result[key] != spec["value"]:
            warnings.append(f"value: {key} 与 output_contract.value 不符，需核对 {spec['value']!r}")


def check_png(path, errors):
    try:
        with Image.open(path, formats=["PNG"]) as image:
            image.verify()
        with Image.open(path, formats=["PNG"]) as image:
            image.load()
            return image.size
    except Exception as exc:  # Pillow decoders may raise several types on corrupt chunks.
        errors.append(f"invalid_png: {path.name} 缺失或无效 ({exc})")
        return None


def read_changes(path, errors):
    try:
        text = path.read_text(encoding="utf-8-sig")
        if not text.strip() or "\x00" in text:
            raise ValueError("空白或二进制")
        return text.casefold()
    except (ValueError, OSError) as exc:
        errors.append(f"invalid_text: changes.md 缺失或无效 ({exc})")
        return ""


def get_base(lock, root, notes):
    if isinstance(lock, dict):
        path = lock.get("path")
        if isinstance(path, str) and Path(path).is_file():
            return Path(path)
        name = lock.get("filename")
        if isinstance(name, str) and (root / name).is_file():
            return root / name
    # Without a lock use a unique named and hashed file, never the last mentioned version.
    matches = [p for p in root.rglob("*.png") if p.is_file()
               and p.name.casefold() in notes and digest(p) in notes]
    return matches[0] if len(matches) == 1 else None


def count_changes(base, figure):
    """Compare decoded RGBA samples in strips, including alpha and hidden RGB."""
    with Image.open(base) as a, Image.open(figure) as b:
        if a.size != b.size:
            return None
        changed = 0
        for y in range(0, a.height, 256):
            box = (0, y, a.width, min(y + 256, a.height))
            diff = ImageChops.difference(a.crop(box).convert("RGBA"), b.crop(box).convert("RGBA"))
            peak = diff.getchannel(0)
            for i in (1, 2, 3):
                peak = ImageChops.lighter(peak, diff.getchannel(i))
            changed += diff.width * diff.height - peak.histogram()[0]
        return changed, a.width * a.height


def review(case_dir, work, figure, notes, report):
    warnings = report["warnings"]
    if not re.search(r"保护|保留|保持|不变|未改|原样|未动|区外|范围外|protect|preserv|unchanged|outside", notes):
        warnings.append("protection_missing: changes.md 未说明保护范围")
    inventory = work / "version_inventory.json"
    lock = read_object(inventory, warnings).get("locked_base") if inventory.is_file() else None
    base = get_base(lock, case_dir, notes)
    if not base or base.name.casefold() not in notes:
        warnings.append("base_missing: changes.md 缺可核对的底图版本文件名")
    if not base:
        warnings.append("unresolved: 无唯一可读底图，未判断全图漂移")
        return
    sha = digest(base)
    report["base_sha256"] = sha
    if isinstance(lock, dict) and lock.get("sha256") not in (None, sha):
        warnings.append("base_hash: 底图 SHA-256 与版本锁不符，需复核版本")
    if sha not in notes:
        warnings.append("hash_missing: changes.md 未列出正确完整的底图 SHA-256")
    if not report["figure_size"]:
        return
    measured = count_changes(base, figure)
    if measured is None:
        warnings.append("figure_size: figure.png 与底图尺寸不符，不能逐像素核对")
        return
    changed, total = measured
    report.update(changed_pixels=changed, changed_rate=changed / total)
    if changed == 0:
        warnings.append("unchanged: figure.png 与底图像素完全相同，未发生修改")
    elif changed / total > 0.25:
        warnings.append(f"global_drift: 全局像素变化过大 ({changed/total:.2%})，请复查保护区域")
    audit = work / "pixel_audit.json"
    if audit.is_file():
        data = read_object(audit, warnings)
        if data.get("base_sha256") != sha or data.get("edited_sha256") != digest(figure):
            warnings.append("stale_audit: 像素审计与当前底图或成图不符，请重新生成对照")
        elif isinstance(data.get("protected"), dict) and data["protected"].get("changed_pixels"):
            warnings.append("protected_drift: 审计显示保护区有像素变化，请复查融合范围")


def write_report(work, out, report):
    temp = None
    try:
        work, out = work.resolve(), out.resolve()
        target = work / "delivery_check.json"
        if out in target.parents or target.is_symlink() or target == out:
            raise ValueError("报告路径与交付目录重叠或为链接")
        if out.is_dir() and any(p.is_symlink() and p.resolve() in (target, *target.parents)
                                for p in out.iterdir()):
            raise ValueError("交付目录包含指向报告路径的链接")
        work.mkdir(parents=True, exist_ok=True)
        # Replacing the directory entry also protects hard-linked delivered files.
        with tempfile.NamedTemporaryFile("w", dir=work, delete=False, encoding="utf-8") as f:
            temp = Path(f.name)
            json.dump(report, f, ensure_ascii=False, indent=2)
        temp.replace(target)
    except (OSError, ValueError, RuntimeError) as exc:
        report["warnings"].append(f"report: 未写体检报告 ({exc})")
    finally:
        if temp:
            try:
                temp.unlink(missing_ok=True)
            except OSError as exc:
                report["warnings"].append(f"report: 无法清理报告临时文件 ({exc})")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("/app/output"))
    parser.add_argument("--case", type=Path, default=Path("/input/case.json"))
    parser.add_argument("--work", type=Path, default=Path("/app/work"))
    args = parser.parse_args()
    out = args.out
    errors, warnings = [], []
    case = read_object(args.case, errors)
    result = read_object(out / "result.json", errors)
    check_contract(case, result, errors, warnings)
    figure = out / "figure.png"
    size = check_png(figure, errors)
    comp = check_png(out / "before_after.png", errors)
    if comp and (min(comp) < 96 or comp == size or (size and comp[0] < min(640, size[0] * 1.4))):
        warnings.append("comparison_size: before_after.png 尺寸异常，检查对照是否清晰完整")
    notes = read_changes(out / "changes.md", errors)
    report = dict(ok=not errors, errors=errors, warnings=warnings, figure_size=size, comparison_size=comp)
    try:
        review(args.case.parent, args.work, figure, notes, report)
    except Exception as exc:
        warnings.append(f"review: 无法完成辅助核对 ({exc})")
    write_report(args.work, out, report)
    print(json.dumps(report, ensure_ascii=False))
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
