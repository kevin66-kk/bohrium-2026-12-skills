"""Inspect a G03 input tree without changing it. Only write the two work notes."""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path

import numpy as np
from PIL import Image


def dump(value):
    return json.dumps(value, ensure_ascii=False, indent=2)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read(path, warnings, plain=False):
    try:
        content = path.read_bytes().decode("utf-8-sig")
        return content if plain else json.loads(content)
    except (OSError, UnicodeError, ValueError) as exc:
        warnings.append(f"{path.name}: {exc}")
        return "" if plain else {}


def compare(a, b):
    result = dict(a=a["relative_path"], b=b["relative_path"], comparable=False)
    if a["size"] != b["size"]:
        result["reason"] = "尺寸不同，不拉伸比较"
        return result
    w, h = a["size"]
    changed = total = 0
    bounds = [w, h, 0, 0]
    with Image.open(a["path"]) as left, Image.open(b["path"]) as right:
        for y in range(0, h, 256):
            box = (0, y, w, min(y + 256, h))
            x1 = np.asarray(left.crop(box).convert("RGBA"), dtype=np.int16)
            x2 = np.asarray(right.crop(box).convert("RGBA"), dtype=np.int16)
            diff = np.abs(x1 - x2)
            mask = diff.any(axis=2)
            changed += int(mask.sum())
            total += int(diff.sum())
            if mask.any():
                xs = np.flatnonzero(mask.any(axis=0))
                ys = np.flatnonzero(mask.any(axis=1))
                bounds = [min(bounds[0], int(xs[0])), min(bounds[1], y + int(ys[0])),
                          max(bounds[2], int(xs[-1])+1), max(bounds[3], y + int(ys[-1])+1)]
    result.update(comparable=True, changed_pixels=changed, changed_rate=changed/(w*h),
                  mad=total/(4*w*h), bbox=bounds if changed else None)
    return result


def tree(data, path=()):
    if isinstance(data, dict):
        yield path, data
        for key, val in data.items():
            yield from tree(val, path + (key,))
    if isinstance(data, list):
        for i, val in enumerate(data):
            yield from tree(val, path + (str(i),))


def key(s):
    return re.sub(r"[-_\s]", "", s.casefold())


def fields(data, names):
    if isinstance(data, dict):
        for name, val in data.items():
            if key(name) in names and val is not None:
                yield name, val


def first(data, names, default=""):
    return next((v for _, v in fields(data, names)), default)


FILE = {"path", "file", "image", "filename", "filepath", "imagepath", "imagefile", "png", "文件", "文件名"}
ID = {"versionid", "version", "id", "tag", "label", "name", "版本", "版本号"}
PARENT = {"parent", "parentid", "parentversion", "parentversionid", "basedon", "derivedfrom",
          "previousversion", "dependson", "父版本", "依赖版本"}
BASE = {"base", "baseid", "baseimage", "basefile", "basepath", "baseimagepath", "basefilename",
        "baseversion", "baseversionid", "baseforround", "requiredversion", "requiredbase", "baseforedit", "basesha256",
        "selectedbase", "designatedbase", "targetbase", "useasbase", "useversion", "editbase",
        "requestedbase", "baseversionfile", "requiredbaseversion", "requiredbaseimage", "requiredbasefile",
        "selectedbaseversion", "specifiedbase", "usebase", "thisroundbase", "currentroundbase",
        "sourceversion", "startfrom", "editfrom", "basedon", "versiontoedit", "editversion",
        "底图", "底图文件", "底图版本", "指定底图", "指定版本", "基于版本", "本轮底图"}


def norm(value):
    return str(value).strip().strip("`'\"").replace("\\", "/").removeprefix("/input/").casefold()


class Versions:
    """Keep aliases distinct from image roles. History is evidence, never a default base."""
    def __init__(self, images, versions):
        self.alias = defaultdict(set)
        self.records = {}
        self.labels = {}
        self.hashes = defaultdict(set)
        for i, row in enumerate(images):
            self.hashes[row["sha256"]].add(i)
            for name in (row["relative_path"], row["filename"], row["path"], Path(row["path"]).stem):
                self.alias[norm(name)].add(i)
        for path, obj in tree(versions):
            for k, v in obj.items():
                if isinstance(v, str) and norm(v).endswith(".png") and (
                        re.fullmatch(r"(?:v|ver|version|版本)?\d+|current|reference|original|latest", k, re.I)
                        or (path and key(path[-1]) in {"versions", "files", "versionmap", "images"})):
                    self.alias[norm(k)].update(self.resolve(v))
            matches = self.resolve(first(obj, FILE))
            if len(matches) != 1:
                continue
            index = next(iter(matches))
            labels = [str(v) for _, v in fields(obj, ID) if isinstance(v, (str, int))]
            keyed_record = len(path) > 1 and key(path[-2]) in {"versions", "history", "images", "versionmap"}
            if path and not path[-1].isdigit() and (keyed_record or re.fullmatch(r"v\d+", path[-1], re.I)):
                labels.append(path[-1])
            for label in labels:
                self.alias[norm(label)].add(index)
            if labels:
                self.labels[index] = labels[0]
            self.records[index] = obj
        # Some manifests keep the approved edits and dependencies only on completed rounds.
        for path, obj in tree(versions):
            if len(path) < 2 or key(path[-2]) not in {"rounds", "steps", "轮次"}:
                continue
            outputs = self.resolve(first(obj, {"output", "outputfile", "result", "outputversion", "产出"}))
            if len(outputs) == 1:
                index = next(iter(outputs))
                record = self.records.setdefault(index, {})
                merged = {**obj, **record}
                if not first(merged, PARENT | {"baseversion"}) and first(obj, BASE):
                    merged["parent"] = first(obj, BASE)
                self.records[index] = merged
        for alias, ids in self.alias.items():
            if re.fullmatch(r"v\d+", alias) and len(ids) == 1:
                self.labels.setdefault(next(iter(ids)), alias)

    def resolve(self, value):
        if isinstance(value, dict):
            return set().union(*(self.resolve(v) for _, v in fields(value, FILE | ID | {"sha256"})))
        if isinstance(value, list):
            return set().union(*(self.resolve(v) for v in value))
        version_ref = norm(value)
        return set(self.alias.get(version_ref, ())) | set(self.hashes.get(version_ref, ()))

    def chain(self, index, warnings):
        lineage = []
        while index is not None:
            if index in lineage:
                warnings.append("版本链有环，人工核对依赖")
                break
            lineage.append(index)
            parent = first(self.records.get(index), PARENT | {"baseversion"})
            if not parent:
                break
            ids = self.resolve(parent)
            if len(ids) != 1:
                warnings.append(f"需人工核对上游版本 {parent}")
                break
            index = next(iter(ids))
        return list(reversed(lineage))


def active_round(versions):
    active = first(versions, {"currentround", "activeround", "editround", "thisround", "本轮"})
    if isinstance(active, dict):
        return active
    rounds = first(versions, {"rounds", "steps", "轮次"}, [])
    if isinstance(rounds, dict):
        return rounds.get(str(active), {})
    if isinstance(rounds, list):
        for obj in rounds:
            number = first(obj, {"id", "round", "roundid", "number", "轮次"})
            if active != "" and str(active) == str(number):
                return obj
            if first(obj, {"status"}) in ("active", "current", "本轮"):
                return obj
    return {}


def text_evidence(task, lookup):
    names = sorted((n for n in lookup.alias if n and not n.isdigit()), key=len, reverse=True)
    if not names:
        return
    pattern = re.compile(r"(?<![a-zA-Z0-9_.-])(?:" + "|".join(map(re.escape, names)) +
                         r")(?![a-zA-Z0-9_-])", re.I)
    for sentence in re.split(r"[。！；，,;\n]", task):
        mentions = list(pattern.finditer(sentence))
        for j, mention in enumerate(mentions):
            before = sentence[mentions[j-1].end() if j else 0:mention.start()]
            after = sentence[mention.end():]
            left, right = (re.sub(r"[\s`*「」【】\[\]“”‘’\"'()（）]", "", s.casefold())
                           for s in (before, after))
            if (re.search(r"(不要|不应|不得|拒绝|禁止|并非|而非|切勿|不能|别用|不用|不以|不选|排除|"
                          r"而不是|不是|勿用|insteadof|ratherthan|donot|never|not)[^。]{0,20}$", left)
                    or re.match(r"(?:仅供|只供|仅作|不是底图|不可用|不得用|isnotthebase)", right)):
                yield "exclude", mention.group(), sentence.strip()
            elif re.match(r"(?:(?:中|上|里)?(?:提取|选取|截取|裁取|取出|复制|拷贝)|"
                          r"(?:仅|只|is|only)?(?:作为?|为|用作|是|as)?(?:the|a)?"
                          r"(?:参考|参照|替换素材|素材|色板|reference|donor|replacement))", right):
                yield "donor", mention.group(), sentence.strip()
            elif (re.search(r"(?:基于|沿用|接续|改用|继续使用|底图|起点|基础版本|指定(?:历史)?版本|以|"
                            r"在|base(?:file|image|version)?|startfrom|basedon|edit|workon)"
                            r"(?:版本|上一轮|已经?确认的?|历史版本|文件|指定的?|the|is|为|是|选用|使用|[:：=]|/input/)*$", left)
                  or re.match(r"(?:上(?:继续|修改|编辑)|(?:作为|用作|为|是)(?:本轮|唯一|指定|编辑|的)*"
                              r"(?:底图|基准|基础|起点|基底)|(?:as|is)(?:the)?base)", right)):
                yield "include", mention.group(), sentence.strip()
            elif (re.search(r"(?:使用|采用|选用|use|从)(?:the|[:：=]|/input/)*$", left)
                  and re.match(r"(?:$|上|进行|继续|修改|编辑|开始|作为起点|toedit|forediting|\.)", right)):
                yield "hint", mention.group(), sentence.strip()


def choose(images, versions, case, task, override, reason, warnings):
    lookup = Versions(images, versions)
    for i, row in enumerate(images):
        row["version"] = lookup.labels.get(i, Path(row["path"]).stem)
    active = active_round(versions)
    evidence, include, exclude, hints, donors = [], set(), set(), set(), set()
    groups = {"include": include, "exclude": exclude, "hint": hints, "donor": donors}

    def add(kind, value, source):
        matches = lookup.resolve(value)
        evidence.append(dict(kind=kind, source=source, value=value,
                             files=[images[i]["relative_path"] for i in sorted(matches)]))
        if not matches:
            warnings.append(f"未解析版本指向 {source} = {value}")
        if kind in groups:
            groups[kind].update(matches)
        return matches

    for source, obj in (("case", case), ("versions", versions), ("round", active)):
        for k, value in fields(obj, BASE):
            add("include", value, source + "." + k)
        for k, sub in fields(obj, {"task", "instruction", "selection", "edit", "request"}):
            for field, value in fields(sub, BASE):
                add("include", value, source + "." + k + "." + field)
    for i, rec in lookup.records.items():
        if (first(rec, {"isbase", "useasbase", "selectedbase"}) is True or
                key(str(first(rec, {"role"}))) in BASE):
            add("include", images[i]["relative_path"], "versions.role")
    for kind, value, sentence in text_evidence(task, lookup):
        add(kind, value, "task.md · " + sentence)
    if not include and re.search(r"上(?:一)?轮|已确认版|last (?:approved|confirmed)|previous round", task, re.I):
        prior = first(versions, {"lastconfirmed", "lastapproved", "lastconfirmedversion",
                                 "lastapprovedversion", "previousversion", "上一轮"})
        if prior:
            add("include", prior, "versions · 上轮")
        else:
            approved = [i for i, rec in lookup.records.items() if confirmed(rec)]
            if len(approved) == 1:
                add("include", images[approved[0]]["relative_path"], "versions · 唯一已确认版")
    selection = include - exclude
    if hints and not any(e["kind"] == "include" for e in evidence):
        selection = hints - exclude - donors
        warnings.append("仅有使用指示，请对照原文确认底图用途")
    if include & exclude or len(include) > 1:
        warnings.append("版本指令不一致，核实任务原文及本轮依赖后用 --base 明确指定")
        selection = set()
    if not evidence and len(images) == 1:
        selection = add("include", images[0]["relative_path"], "唯一输入图，请确认用途")
    if override:
        selection = add("override", override, reason or "人工依据原文复核")
    index = next(iter(selection)) if len(selection) == 1 else None
    if index is None:
        warnings.append("未唯一定位，请核对原文后用 --base 文件路径 --reason 依据 重跑，勿按文件名猜测")
    others = []
    for i, row in enumerate(images):
        if i != index:
            status = ("原文明确排除" if i in exclude else "参照或素材来源" if i in donors else "待复核" if index is None else
                      "复核后未选" if i in include else "非本轮指定底图")
            others.append(dict(file=row["relative_path"], reason=status))
    lineage = lookup.chain(index, warnings)
    decision = dict(evidence=evidence, alternatives=others,
                    lineage=[images[i]["relative_path"] for i in lineage])
    notes = constraints(task, versions, active, [lookup.records.get(i) for i in lineage])
    return images[index] if index is not None else None, decision, notes


def confirmed(obj):
    return (first(obj, {"confirmed", "approved"}) is True or
            str(first(obj, {"status"})).casefold() in {"approved", "confirmed", "accepted", "已确认"})


def constraints(task, versions, active, lineage):
    notes = dict(targets=[], protected=[], confirmed=[])
    tags = {
        "targets": r"替换|目标|修改|改为|改成|调整|换成|换色|重绘|变为|编辑|edit|replace|\bchange|target|recolou?r",
        "protected": r"保护|不得|禁止|保持|保留|不变|不动|不要|维持|不改|preserve|unchanged|protect|keep",
        "confirmed": r"已确认|前轮|上轮|继承|延续|上一轮|confirmed|approved|inherit",
    }
    # Split instructions at sentence or action boundaries, keeping comma-separated lists together.
    section = None
    for line in task.splitlines():
        if not line.strip():
            section = None
            continue
        if re.match(r"^\s*#|^.{1,16}[:：]\s*$", line):
            section = next((k for k, rx in tags.items() if re.search(rx, line, re.I)), None)
        fragments = re.split(r"[。；;]|(?<=\.)\s+|[，,]\s*(?=保持|保护|保留|禁止|不得|继承|只改|只将|"
                             r"preserve\b|keep\b|protect\b|replace\b)", line, flags=re.I)
        for part in fragments:
            part = part.strip()
            if not part:
                continue
            matched = [k for k, rx in tags.items() if re.search(rx, part, re.I)]
            if "targets" in matched and re.search(r"(?:不得|不要|禁止|严禁|不可)(?:修改|调整|替换|重绘)", part):
                matched.remove("targets")
            if not matched and section and re.match(r"^[-*+]|^\d+[.、)]", part):
                matched = [section]
            for label in matched:
                notes[label].append(part)
    for obj in [versions, active, *lineage]:
        if not isinstance(obj, dict):
            continue
        for name, value in obj.items():
            k = key(name)
            if re.search(r"protect|preserve|keep|immutable|保护|保留", k):
                notes["protected"].append({name: value})
            if (re.search(r"confirmedchanges|approvedchanges|inherit|已确认|继承", k)
                    or (confirmed(obj) and k in {"changes", "edits", "修改"})):
                notes["confirmed"].append({name: value})
            if (obj is versions or obj is active) and re.search(r"target|replacement|roi|目标|替换", k):
                notes["targets"].append({name: value})
    return notes


def probe(scope):
    commands = {"imagegen", "image_gen", "image-edit", "inpaint", "magick", "fc-list"}
    commands.update(re.findall(r"[a-zA-Z][\w.-]*(?:paint|image|edit|generate)[\w.-]*", dump(scope), re.I))
    paths = {name: shutil.which(name) for name in sorted(commands)}
    fonts = []
    if paths["fc-list"]:
        try:
            result = subprocess.run([paths["fc-list"], "--format=%{family}\t%{file}\\n"],
                                    capture_output=True, timeout=6)
            fonts = sorted(set(result.stdout.decode("utf-8", "replace").splitlines()))
        except (OSError, subprocess.TimeoutExpired):
            pass
    if not fonts:
        for folder in (Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), Path("C:/Windows/Fonts")):
            if folder.is_dir():
                fonts.extend(str(f) for f in folder.rglob("*") if f.suffix.lower() in {".ttf", ".ttc", ".otf"})
    return dict(executables=paths, fonts=fonts, note="仅探测本地路径。模型可用性以能力声明及实际工具面板为准。")


def inspect(root, work, override, reason):
    if root == work or root in work.parents:
        raise ValueError("work 必须在 input 之外")
    warnings = []
    case = read(root / "case.json", warnings)
    task = read(root / "task.md", warnings, plain=True)
    versions = read(root / "versions.json", warnings)
    scope = read(root / "capability_scope.json", warnings)
    manifest = case.get("input_files", []) if isinstance(case, dict) else []
    hashes = {}
    for item in manifest or []:
        if not isinstance(item, dict) or "path" not in item:
            continue
        rel = str(item["path"]).removeprefix("/input/")
        path = (root / rel).resolve()
        if root not in path.parents or not path.is_file():
            warnings.append(f"未找到清单文件 {rel}")
            continue
        hashes[rel] = digest(path)
        if item.get("sha256") and hashes[rel] != item["sha256"]:
            warnings.append(f"SHA-256 与清单不符，核对来源 {rel}")
    images = []
    paths = [(p, p.relative_to(root).as_posix()) for p in sorted(root.rglob("*"))
             if p.suffix.lower() == ".png" and p.is_file() and root in p.resolve().parents]
    # Include a locally completed round only when the operator explicitly names that file.
    if override and Path(override).is_absolute() and Path(override).suffix.lower() == ".png":
        prior = Path(override).resolve()
        if work in prior.parents and root not in prior.parents and prior.is_file():
            paths.append((prior, "@work/" + prior.relative_to(work).as_posix()))
            override = str(prior)
    for path, rel in paths:
        try:
            with Image.open(path) as im:
                im.load()
                images.append(dict(path=str(path), relative_path=rel, filename=path.name,
                                   size=im.size, width=im.width, height=im.height, mode=im.mode,
                                   sha256=hashes.get(rel) or digest(path)))
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            warnings.append(f"{rel}: {exc}")
    pairs = [compare(a, b) for i, a in enumerate(images) for b in images[i+1:]]
    locked, decision, notes = choose(images, versions, case, task, override, reason, warnings)
    inventory = dict(case=case, task=task, versions=versions, capability_scope=scope,
                     images=images, pairwise=pairs, metric="RGBA8, 变化率0..1, MAD每通道0..255, 半开框",
                     locked_base=locked, decision=decision, constraints=notes,
                     tools=probe(scope), warnings=warnings)
    blueprint = "\n".join([
        "先核对下列证据与完整原文。补齐实例位置、边界、材质、文字与排除区后再调用可用的编辑工具。",
        "唯一底图（原画布、原视角、原比例）", dump(locked), "选择证据与版本链", dump(decision),
        "核对事项", dump(warnings), "仅修改这些目标，素材只供指定对象使用", dump(notes["targets"]),
        "保护这些区域及目标以外全部像素、文字、标尺与数据", dump(notes["protected"]),
        "逐项继承并复核已确认修改，排除其他分支", dump(notes["confirmed"]),
        "保持照明、线宽、遮挡与边缘一致。不要添加解释标记或补造实验信息。",
        "能力与限制", dump(scope), "本轮任务全文", task])
    work.mkdir(parents=True, exist_ok=True)
    for filename, body in (("version_inventory.json", dump(inventory)), ("edit_blueprint.txt", blueprint)):
        dest = work / filename
        if dest.is_symlink() or (dest.exists() and dest.stat().st_nlink > 1):
            raise ValueError(f"work 中存在链接 {filename}")
        dest.write_bytes((body + "\n").encode("utf-8"))
    print(dump(dict(locked_base=locked, warnings=warnings, images=len(images), pairs=len(pairs),
                    inventory=str(work / "version_inventory.json"), blueprint=str(work / "edit_blueprint.txt"))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("/input"))
    parser.add_argument("--out", type=Path, default=Path("/app/work"))
    parser.add_argument("--base", help="经任务原文复核的唯一底图路径或版本 ID")
    parser.add_argument("--reason", help="人工选择依据")
    args = parser.parse_args()
    inspect(args.input.resolve(), args.out.resolve(), args.base, args.reason)
