"""Read the input once. Offsets refer to decoded source text, including CRLF."""
import hashlib
import json
import re
import sys
from functools import lru_cache
from pathlib import Path

ID = re.compile(r'(?i)(?:material[_ -]?id|材料(?:编号|ID))["* ]*[:：=]\s*["* ]*([\w./-]+)')
NUM = r"(?:\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)(?:(?:[eE]|[×x]10\^?)[+−-]?\d+)?\s*[%％‰]?"
VAL = rf"[+−-]?{NUM}"
NUMBER = re.compile(rf"(?:(?:[pP]\s*)?(?:[<>=]=?|[≤≥])\s*)?(?:(?<![\d%％])[+−-])?{NUM}")
SPAN = re.compile(rf"(?<![×x\d]){VAL}\s*(?:±|\+/-|至|到|to|[−–—~～-])\s*{VAL}|"
                  rf"(?:[\[(（]|CI|IQR|置信区间|四分位距)\s*{VAL}\s*[,，]\s*{VAL}", re.I)
UNIT = re.compile(rf"{VAL}\s*(?:百分点|分钟|小时|个月|人次|[名人例分岁项次天周月年秒块个间]|"
                  r"℃|°[CF]|(?:[µμa-zA-Z]+[²³]?(?:[·/][µμa-zA-Z]+[²³]?)+|"
                  r"[mkcnuµμM]?(?:g|m|L|l|s|mol|Hz|W|Pa|J|V)[²³]?|mmHg|lx|NTU|dB|h|days?|weeks?|years?)(?![a-zA-Z]))")
NEG = re.compile(r"未(?:见|发现|观察到|达|检出|显著|改善|显示)|无(?:统计学|显著|明显|差异)|"
                 r"不(?:显著|具有统计学)|阴性|无统计|no (?:\w+ ){0,3}(?:difference|effect|evidence)|"
                 r"non[- ]?significant|not (?:statistically )?significant|did not differ", re.I)
LIMITS = {
    "allocation": r"非随机|未(?:经|采用|进行)?随机|non[- ]?random|not (?:assigned )?random",
    "site": r"单[一家个]?(?:中心|站点|医院|机构)|同一(?:试验站|中心|校区|医院)|single[- ](?:cent|site)",
    "design": r"观察性|回顾性|横断面|observational|retrospective|cross-sectional",
    "sample": r"小样本|样本量?(?:偏小|较小|有限|不足)|small sample",
    "time": r"随访|观察期|follow[- ]?up",
    "untested": r"未(?:曾|经)?(?:测|评估|验证|覆盖|涵盖|纳入|考察|调查|检测|记录)|not (?:assess|measur|test)",
    "power": r"功效|把握度|检验效能|underpowered|power(?:ed)?\b",
    "causal": r"因果|causal|causation",
    "equivalence": r"等效|equivalence",
    "scope": r"外推|推广至|extrapolat|generali[zs]",
    "bias": r"混杂|偏倚|失访|confound|bias",
}
LIMITS = {k: re.compile(v, re.I) for k, v in LIMITS.items()}
SOFT = r"(?:可能|或许|大概|似乎|也许|在一定程度上|初步|谨慎地)"
FLAGS = {
    "stacked_hedges": rf"{SOFT}[，、 ]*{SOFT}|(?:may|might|could) (?:possibly|perhaps|potentially)",
    "inflated_denial": r"(?:并非|并不|不能|并未|无法|绝非|不意味|不敢|不代表|不声称|不等于|does not|cannot|do not)"
                       r"[^。；，.!?\n]{0,48}(?:任何|一切|所有|全部|普适|必然|彻底|完全解决|\b(?:all|every|always|universal)\b)",
    "speculative_doubt": r"(?:不能|无法|尚难|未能)(?:完全|彻底)?排除|(?:可能|也许|或许)[^。；\n]{0,36}"
                         r"(?:干扰|影响|所致|造成|源于|导致)|cannot (?:exclude|rule out)|may be due to",
    "ritual_caution": r"不得不(?:再次)?承认|仅供参考|不足挂齿|谨慎(?:解读|解释)|(?:必须|仍需).{0,10}(?:承认|指出|强调)|"
                      r"有待进一步(?:深入)?研究|it should be noted|with (?:great|extreme) caution",
}
FLAGS = {k: re.compile(v, re.I) for k, v in FLAGS.items()}


def blocks(text):
    line = r"^[ \t]*\S[^\r\n]*"
    if re.search(r"\n[ \t]*\r?\n", text):
        line += r"(?:\r?\n(?=[ \t]*\S)[^\r\n]+)*"
    for i, m in enumerate(re.finditer(line, text, re.M), 1):
        yield f"P{i}", m


def sentences(line):
    return filter(None, map(str.strip, re.split(r"(?<=[。！？!?])|(?<=\.)\s+(?=[A-Z])|\r?\n", line)))


@lru_cache(512)
def facts(line):
    line = ID.sub("", line)
    row = {"numbers": [n.strip() for n in NUMBER.findall(line)],
           "intervals": [x.strip() for x in SPAN.findall(line)], "units": [u.strip() for u in UNIT.findall(line)],
           "boundaries": [k for k, v in LIMITS.items() if v.search(line)]}
    if re.search("对照|相比|组间|高于|低于|比.{0,16}组|较[高低]|versus|compared|than", line, re.I):
        row["comparison"] = True
    if NEG.search(line):
        row["negative"] = True
    if re.search("建议|后续|未来|recommend|should", line, re.I):
        row["advice"] = True
    return {k: v for k, v in row.items() if v}


def locked(cues, keys):
    fixed = set()
    for line in cues:
        s = re.sub(r"\s+", "", line.lower())
        s = s.translate(str.maketrans("一二三四五六七八九", "123456789"))
        nums = re.findall(r"(?:第?([\d、,，]+)段|(?:paragraph|p)(\d+))", s)
        refs = {"P" + n for pair in nums for v in pair for n in re.findall(r"\d+", v)}
        if re.search("首段|第1段|firstparagraph", s):
            refs.add("P1")
        if re.search("末段|最后1段|lastparagraph", s):
            refs.add(f"P{len(keys)}")
        if re.search("(?:只|仅)(?:可|允许|限)?(?:改|修改|润色)|onlyedit", s):
            if refs and not re.search("至|到|[-–]|句", s):
                fixed.update(keys - refs)
            continue
        fixed.update(refs & keys)
        for pattern, tag in [("标题|题名|title", "title"), ("末句|最后1句|lastsentence", "last"),
                             ("首句|firstsentence", "first")]:
            if re.search(pattern, s):
                fixed.add(tag)
    return sorted(fixed)


def inventory(root):
    files, hashes, issues = {}, {}, []
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if path.is_symlink():
            issues.append("link: " + name)
        elif path.is_file():
            try:
                raw = path.read_bytes()
                hashes[name] = hashlib.sha256(raw).hexdigest()
                files[name] = raw.decode("utf-8-sig")
                if not files[name].strip():
                    issues.append("empty: " + name)
            except (OSError, UnicodeError) as e:
                issues.append(f"{name}: {e}")
    try:
        case = json.loads(files["case.json"])
        if not isinstance(case, dict):
            raise ValueError("expected object")
    except (KeyError, ValueError) as e:
        issues.append(f"case.json: {e}")
        case = {}
    if case.get("case_id") is None or not str(case["case_id"]).strip():
        issues.append("missing case_id")
    rows = case.get("materials")
    if isinstance(rows, dict):
        rows = [{"id": k, **v} if isinstance(v, dict) else dict(path=v, id=k)
                for k, v in rows.items()]
    if not isinstance(rows, list) or not rows:
        issues.append("check materials")
        rows = []
    materials = {}
    for row in rows:
        if isinstance(row, str):
            row = dict(path=row)
        if not isinstance(row, dict):
            issues.append("invalid material")
            continue
        path = next((row[k] for k in ("path", "file", "relative_path", "file_path", "filename") if row.get(k)), "")
        key = str(path).replace("\\", "/").removeprefix("/input/").removeprefix("./")
        if key not in files and "materials/" + key in files:
            key = "materials/" + key
        if key not in files:
            issues.append(f"missing: {path}")
        materials[key] = (str(path), row.get("material_id") or row.get("id"), row.get("role", ""))
    for path in files:
        if path not in ("case.json", "task.md", "output-contract.md", "resources.yaml"):
            materials.setdefault(path, (path, None, ""))
    sources, paragraphs, anchors, flags = [], {}, {}, []
    rules = [str(case.get("task", "")), files.get("task.md", "")]
    rules += [f"{k}={v}" for k, v in case.items() if k not in ("task", "materials", "case_id", "question_id")]
    for path, (label, ident, role) in materials.items():
        body = files.get(path, "")
        tag = f"{role} {Path(path).stem}".lower()
        draft = bool(re.search("original|manuscript|draft|原稿|原文", tag))
        lines = body.splitlines()
        headers = "\n".join(dict.fromkeys(lines))
        ids = ([str(ident)] if ident else []) + ID.findall(headers)
        sources.append(dict(path=path, ids=list(dict.fromkeys(ids)) or [label], draft=draft))
        if not draft:
            rules.extend(re.findall(r"(?im)^.*(?:锁定|逐字|原样|(?:只|仅)(?:改|修改|润色)|编辑要求|字数|中文|英文|verbatim|locked|do not edit|words?).*$", headers))
        if not body.strip() or re.search("instruction|request|要求|task", tag):
            continue
        if not draft:
            anchors[path] = {f"L{i}": a for i, s in enumerate(lines, 1) if (a := facts(s))}
            continue
        anchors[path], paragraphs[path], seen = {}, {}, {}
        for p, m in blocks(body):
            paragraphs[path][p] = m.span()
            for j, s in enumerate(sentences(m[0]), 1):
                loc = f"{p}.S{j}"
                a = facts(s)
                if a:
                    anchors[path][loc] = a
                kinds = [k for k, v in FLAGS.items() if v.search(s)]
                for topic in a.get("boundaries", []):
                    if topic in ("site", "time", "design") and not re.search("仅|限|单|仅有|only|limit|single", s, re.I):
                        continue
                    first = seen.setdefault(topic, loc)
                    if first.split(".")[0] != p:
                        kinds.append("repeated_boundary@" + first)
                if kinds:
                    flags.append(dict(path=path, loc=loc, kinds=list(dict.fromkeys(kinds))))
    clauses = re.split(r"[。；;\r\n]", "\n".join(rules))
    edit = {k: list(dict.fromkeys(s.strip() for s in clauses if re.search(pattern, s, re.I)))
            for k, pattern in {
                "scope": "改|润色|授权|编辑|保留|译|edit|revise|translate|scope",
                "locks": "锁定|逐字|原样|勿改|only edit|保留(?:标题|末句|首句)|不变|不[得可]改|(?:只|仅)(?:可|允许|限)?(?:改|修改|润色)|原封|verbatim|lock|unchanged|do not",
                "language": "中文|英文|汉语|英语|语言|language|中译|英译|Chinese|English",
                "length": r"字数|word_limit|length|\d\s*(?:个?字|词|words?|characters?)",
            }.items()}
    edit["protected"] = {path: locked(edit["locks"], set(ps)) for path, ps in paragraphs.items()}
    if not paragraphs and not any(x["draft"] for x in sources):
        issues.append("no readable draft identified")
    return dict(case_id=case.get("case_id"), materials=sources, sha256=hashes, issues=issues,
                editing=edit, files=files, paragraphs=paragraphs, fact_and_boundary_anchors=anchors,
                defensive_candidates=flags, note="候选仅作导航，必须回读原句与证据再决定。")


def paths(*required):
    args = sys.argv[1:]
    pairs = dict(zip(args[::2], args[1::2]))
    if len(pairs) * 2 != len(args) or not all(pairs.get(k) for k in required):
        sys.exit("Required paths: " + " ".join(required))
    return {k: Path(v) for k, v in pairs.items()}


def main():
    args = paths("--input", "--out")
    root, work = args["--input"].resolve(), args["--out"].resolve()
    if any(x == root or x.name == "output" for x in (work, *work.parents)):
        sys.exit("Use a separate work directory")
    data = inventory(root)
    work.mkdir(parents=True, exist_ok=True)
    target = work / "hedging_inventory.json"
    if target.is_symlink() or target.exists() and target.stat().st_nlink > 1:
        sys.exit("Linked inventory")
    target.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(dict(case_id=data["case_id"], materials=len(data["materials"]),
                          candidates=len(data["defensive_candidates"]), issues=data["issues"]), ensure_ascii=False))


if __name__ == "__main__":
    main()
