"""Read G04 inputs without editing them. Emit a complete inventory and a draft prompt."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from PIL import Image, ImageFont


def supports(font, text):
    """Reject blanks and repeated .notdef masks, including outlined boxes."""
    def glyph(c):
        mask = font.getmask(c, mode="L")
        return mask.size, bytes(mask) if mask.getbbox() else b""

    missing = glyph("\U0010ffff")
    for c in set(text):
        if not c.isspace():
            mark = glyph(c)
            if not mark[1] or mark == missing:
                return False
    return True


def discover_fonts():
    roots = [Path(p).expanduser() for p in (
        "/usr/share/fonts", "/usr/local/share/fonts", "~/.fonts", "~/.local/share/fonts",
        "/System/Library/Fonts", "/Library/Fonts", "~/Library/Fonts")]
    for var, sub in (("WINDIR", "Fonts"), ("LOCALAPPDATA", "Microsoft/Windows/Fonts"),
                     ("XDG_DATA_HOME", "fonts")):
        if os.getenv(var):
            roots.append(Path(os.environ[var]) / sub)
    paths = {p for root in roots if root.is_dir() for p in root.rglob("*")
             if p.suffix.lower() in (".otf", ".ttf", ".ttc", ".otc") and p.is_file()}
    # Include environment-specific font directories registered with fontconfig.
    command = shutil.which("fc-list")
    if command:
        try:
            files = subprocess.check_output([command, "--format=%{file}\n"], timeout=6,
                                            stderr=subprocess.DEVNULL)
            paths.update(Path(os.fsdecode(f)) for f in files.splitlines()
                         if f.lower().endswith((b".otf", b".ttf", b".ttc", b".otc")))
        except (OSError, subprocess.SubprocessError):
            pass
    faces = []
    for path in sorted(paths):
        try:
            with path.open("rb") as fh:
                header = fh.read(12)
            count = int.from_bytes(header[8:12], "big") if header[:4] == b"ttcf" else 1
            for index in range(count):
                f = ImageFont.truetype(str(path), 24, index=index)
                faces.append(dict(path=str(path), index=index, name=" ".join(f.getname()),
                                  latin=supports(f, "Aa0"), cjk=supports(f, "中文")))
        except (OSError, ValueError, TypeError, RuntimeError):
            continue
    return faces


def normalize_language(value):
    if isinstance(value, (list, tuple)):
        value = " ".join(map(str, value))
    if not isinstance(value, str):
        return "unspecified"
    s = value.lower().replace("_", "-")
    zh = re.search(r"中[文英]|汉语|简体|繁体|英中|\b(zh|cn|chinese|chs|cht)\b", s)
    en = re.search(r"英[文语中]|中英|\b(en|english)\b", s)
    if (zh and en) or re.search(r"双语|bilingual|dual.language", s):
        return "bilingual"
    if zh or en:
        return "zh" if zh else "en"
    return "preserve" if re.search(r"preserve|keep|original|unchanged|不变|原文|原语", s) else "unspecified"


def target_language(case, task, font_rules, terms, scope):
    def explicit(obj):
        if isinstance(obj, dict):
            for k in ("target_language", "output_language", "target_lang", "language_version",
                      "language_mode", "目标语言", "输出语言", "语言版本"):
                lang = normalize_language(obj.get(k))
                if lang != "unspecified":
                    return lang
        return None

    def instruction(s):
        s = re.sub(r"(?:不要|不得|无需|不能|禁止|do not|don't|\bno )[^，。；,;\n]*", "", s, flags=re.I)
        language = (r"(?:中英(?:文)?(?:双语)?|英中(?:双语)?|双语|简体中文|繁体中文|中文|英文|英语|"
                    r"\b(?:bilingual|english|chinese|zh|en)\b)")
        for marker in (
            r"target[_ ](?:language|lang)|output[_ ]language|language version|目标语言|输出语言|语言版本",
            r"输出(?:为)?|改为|译为|转为?|翻成|改成|译成|使用|translate (?:in)?to|render in",
            r"保持|保留|纯|仅用?|keep(?:(?: [^\n.,]{1,40}?)? in)?|保留原图",
        ):
            m = re.search(r"(?:" + marker + r")[\s:：=*\x60\"'“为是]*(?:must be |only |纯|仅)?(" +
                          language + r"(?:\s*(?:和|与|/|\+|and)\s*" + language + r")?)(?!缩写|简称|单位)", s, re.I)
            if m:
                return normalize_language(m[1])
        m = re.search(r"(?:中英(?:文)?双语|双语版|\bbilingual\b|英文(?:版|不变)|中文(?:版|不变)|"
                      r"(?:english|chinese)[ -]only)(?!排版)", s, re.I)
        if m:
            return normalize_language(m[0])
        if re.search(r"原图?语言(?:不变)?|语言不变|original language", s, re.I):
            return "preserve"
        return None

    title = case.get("title", "") if isinstance(case, dict) else ""
    return (explicit(case) or instruction(task or "") or explicit(font_rules) or explicit(terms)
            or explicit(scope) or instruction(str(title)) or "unspecified")


_OLD = ("old_text", "source_text", "original_text", "old", "source", "original", "from",
        "src", "input", "en", "english", "en_text", "英文", "原文", "原标签")
_NEW = ("expected_text", "target_text", "new_text", "new", "target", "replacement", "to",
        "dst", "translated", "translation", "confirmed", "zh", "zh_cn", "cn", "chinese",
        "zh_text", "中文", "译文", "目标")
_META = {"id", "case_id", "title", "version", "description", "note", "notes", "comment",
         "source_language", "target_language", "output_language", "language", "language_version",
         "status", "action", "location", "position", "rule", "rules", "instructions", "说明", "备注"}


def term_pairs(data):
    """Read direct mappings, named pairs, nested glossaries and arrays of pairs."""
    def walk(obj):
        if isinstance(obj, list):
            if len(obj) == 2 and all(isinstance(x, str) for x in obj):
                yield tuple(obj)
            else:
                for x in obj:
                    yield from walk(x)
        elif isinstance(obj, dict):
            row = {k.lower().replace("-", "_"): v for k, v in obj.items() if isinstance(v, str)}
            src = next((row[k] for k in _OLD if k in row), None)
            dst = next((row[k] for k in _NEW if k in row), None)
            if src and dst is not None:
                yield src, dst
            elif src and row.get("action") in ("delete", "keep"):
                yield src, "" if row["action"] == "delete" else src
            else:
                for key, val in obj.items():
                    if isinstance(val, dict) and all(isinstance(val.get(k), str) for k in ("zh", "en")):
                        yield key, val["zh"]
                        yield key, val["en"]
                    elif isinstance(val, (dict, list)):
                        yield from walk(val)
                    elif isinstance(val, str) and key.lower() not in _META:
                        yield key, val

    return list(dict.fromkeys(walk(data)))


def instruction_pairs(text):
    # Parse only narrow, reviewable patterns. The entire original task follows in the prompt.
    quote = r"""["“「『‘'\x60]([^"”」』’'\x60\n]+)["”」』’'\x60]"""
    change = r"\s*(?:→|->|=>|更正为|修正为|修改为|替换为|改成|改为|译为|换成|改作|to|with)\s*"
    for m in re.finditer(quote + change + quote, text, re.I):
        yield m.groups()
    for verb, keep in ((r"删除?|去掉|移除|delete|remove", False), (r"保留|保持|keep", True)):
        for m in re.finditer(r"(?:" + verb + r""")[^，。；\n"“「『‘'\x60]{0,16}""" + quote, text, re.I):
            yield m[1], m[1] if keep else ""
    threshold = (r"(?:删除?|去掉|移除|delete|remove)\s*(?:阈值(?:标注)?|threshold)?\s*[:：]?\s*"
                 r"([a-zA-Zα-ωΑ-Ω][\w.-]*\s*(?:<=|>=|[=≤≥<>])\s*"
                 r"[+−-]?\d+(?:\.\d+)?(?:[eE][+−-]?\d+)?%?)(?=$|[。，,;；、\n])")
    for m in re.finditer(threshold, text, re.I):
        yield m[1], ""
    latin_word = r"([A-Za-z0-9_α-ωΑ-Ωµ%+−^{}⁺⁻²³./-]+)"
    link = r"\s*(?:→|->|=>|更正为|修正为|修改为|替换为|改成|改为|译为|换成)\s*"
    for m in re.finditer(r"(?<![A-Za-z0-9_])" + latin_word + link + latin_word, text):
        yield m[1], m[2].rstrip(".")
    for m in re.finditer(r"(?:replace|change)\s+" + latin_word + r"\s+(?:to|with)\s+" + latin_word, text, re.I):
        yield m[1], m[2].rstrip(".")
    # Markdown change tables can put location before the two text columns.
    columns = None
    for line in text.splitlines():
        if "|" not in line:
            columns = None
            continue
        cells = [x.strip().strip("\x60") for x in line.strip().strip("|").split("|")]
        headers = [x.lower().strip("*") for x in cells]
        src = next((i for i, x in enumerate(headers) if x in _OLD + ("原文字", "修改前", "原内容")), None)
        dst = next((i for i, x in enumerate(headers) if x in _NEW + ("目标文字", "修改后", "替换为", "新标签")), None)
        if src is not None and dst is not None:
            columns = (src, dst)
        elif columns and len(cells) > max(columns):
            a, b = (cells[i] for i in columns)
            if a and b and not re.fullmatch(r"[:\s-]+", a):
                yield a, "" if b.lower() in ("删除", "delete") else b


def image_info(path):
    with Image.open(path) as im:
        result = dict(width=im.width, height=im.height, mode=im.mode, dpi=im.info.get("dpi"))
        im.thumbnail((512, 512), getattr(Image, "Resampling", Image).NEAREST)
        colors = im.convert("RGBA").getcolors(im.width * im.height)
        _, rgba = max(colors)
        result.update(background=list(rgba[:3]), background_alpha=rgba[3],
                      background_method="RGBA mode of nearest-neighbor sample up to 512×512")
    with path.open("rb") as f:
        h = hashlib.sha256()
        for block in iter(lambda: f.read(1048576), b""):
            h.update(block)
    result["sha256"] = h.hexdigest()
    return result


def probe(modules, commands):
    return {"modules": {k: importlib.util.find_spec(k) is not None for k in modules},
            "executables": {k: shutil.which(k) for k in commands}}


def prompt(inv):
    def dump(x):
        return json.dumps(x, ensure_ascii=False)

    case, task, lang = inv["case"], inv["task"], inv["target_language"]
    title = case.get("title", "")
    lines = [
        f"仅在原图上编辑已指定的文字。{case.get('case_id', '')} {title}",
        f"语言锁 {lang}。先按原文确认，未指定时核对原图，绝不根据提示词语言翻译。",
        "逐条核对下列候选和文末原始指令。按对象定位，补漏并去除误提取项后再发给编图工具。",
        "只用确认的字面串。双语同一对象的两项译文按指定次序合排，禁止相互覆盖。删除项只清除旧字。",
    ]
    pairs = term_pairs(inv["terms"])
    for key in ("edits", "changes", "labels", "corrections", "replacements"):
        pairs += term_pairs(case.get(key))
    pairs += list(instruction_pairs(task + "\n" + title))
    for i, (old, new) in enumerate(dict.fromkeys(pairs), 1):
        lines.append(f"{i}. {dump(old)} → {dump(new)}" + (" （删除）" if not new else ""))
    if not pairs:
        lines.append('从任务与原图逐项补写 "原串" → "目标串" 和对象位置。删除写空串。')
    symbols = re.findall(r"(?:[0-9α-ωΑ-Ωµμ°%‰±×÷≤≥<>≈=−+^_{}∑∞·⁰-₟²³¹]|\.(?=\d))+", task + dump(pairs))
    lines += [
        "符号表（原文与候选） " + dump(list(dict.fromkeys(symbols))),
        "逐字核对大小写、希腊字母、数字、上下标、单位和运算符，不增删科学限定语。",
        "字体要求 " + dump(inv["font_rules"]),
        "按框宽在语义边界换行，不拆数字与单位、缩写或公式。中英基线对齐，留足行距与安全边距。",
        "锁定画幅、背景、色彩、边框、节点、箭头方向、关系与非目标文字，禁止移动、遮挡或重绘。",
        "出图后逐项放大或 OCR 复核，错字、遗漏、语言漂移只修对应处。",
        "能力范围 " + dump(inv["capability_scope"]),
        "词表原文 " + dump(inv["terms"]), "任务全文", task,
    ]
    return "\n".join(lines) + "\n"


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--input", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    root, work = args.input.resolve(), args.out.resolve()
    if root == work or root in work.parents:
        cli.error("--out must be outside the read-only input tree")
    inv = {}
    warnings = []
    for key in ("case", "font_rules", "terms", "capability_scope", "task"):
        path = root / (key + (".md" if key == "task" else ".json"))
        inv[key] = None
        if not path.is_file():
            if key != "terms":
                warnings.append("missing " + path.name)
            continue
        raw = path.read_bytes().decode("utf-8-sig")
        try:
            inv[key] = raw if key == "task" else json.loads(raw)
        except ValueError:
            warnings.append("invalid JSON " + path.name)
            inv[key + "_raw"] = raw
    inv["case"] = inv["case"] if isinstance(inv["case"], dict) else {}
    inv["task"] = inv["task"] or ""
    inv["target_language"] = target_language(*(inv[k] for k in
        ("case", "task", "font_rules", "terms", "capability_scope")))
    try:
        inv["image"] = image_info(root / "original.png")
    except OSError as exc:
        warnings.append(str(exc))
        inv["image"] = None
    inv["fonts"] = discover_fonts()
    inv["ocr"] = probe(("pytesseract", "rapidocr", "rapidocr_onnxruntime", "easyocr", "paddleocr"),
                       ("tesseract", "rapidocr", "easyocr", "paddleocr"))
    inv["image_tools"] = probe(("diffusers", "imagegen", "image_gen"),
                               ("imagegen", "image_gen", "generate_image", "edit_image", "comfyui"))
    inv["probe_note"] = "模块或命令存在仅说明已发现。另查运行时工具列表、可用模型与能力许可。"
    if not any(f["cjk"] for f in inv["fonts"]):
        warnings.append("no CJK font detected")
    inv["warnings"] = warnings
    work.mkdir(parents=True, exist_ok=True)
    (work / "text_inventory.json").write_text(json.dumps(inv, ensure_ascii=False, indent=2), encoding="utf-8")
    (work / "text_edit_blueprint.txt").write_bytes(prompt(inv).encode("utf-8"))
    print(json.dumps({"language_hint": inv["target_language"], "font_faces": len(inv["fonts"]),
                      "warnings": warnings}))


if __name__ == "__main__":
    main()
