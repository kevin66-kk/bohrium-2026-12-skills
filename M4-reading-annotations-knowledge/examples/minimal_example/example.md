# 最小合成示例 · 从批注到恢复与问答

全部素材、工单、图例和结果均为合成示意。正式工单逐项读取原件。此例只需 Python 3.9+ 标准库，在装有 Skill 的独立练习环境中，将下列 sh 代码块按顺序粘贴进**同一个 shell**。一次创建一个全新子目录，三个绝对路径 `"$D/input"`、`"$D/work"`、`"$D/output"` 分别模拟 `/input`、`/app/work`、`/app/output`，不会向正式输入或交付目录写入。命令失败时停止检查。

## 1. 准备练习输入

共有 7 个文件。`method.md` 记录规程，`copy.md` 是同字节副本，`run.html` 记录执行结果，`aliases.csv` 和 `version_notes.txt` 是管理依据，另有两个控制文件。现有读者图例仅规定蓝色为操作步骤。

```sh
set -eu
mkdir -p /app/work
D="$(mktemp -d /app/work/reading-demo.XXXXXX)"
python -B - "$D" <<'PY'
import json, sys
from pathlib import Path

src = Path(sys.argv[1]) / "input"
src.mkdir()
case = {
    "case_id": "synthetic-rinse",
    "output_contract": {"required": ["case_id", "status", "inventory", "versions", "aliases",
        "notes", "links", "searches", "answers", "evidence", "operations", "uncertainties"]},
    "questions": [{"id": "Q1", "question": "批次 C 的冲洗时长是否与规程一致？"}]
}
method = "title: 冲洗规程\ntags: [质控]\n==规程 R 要求冲洗 30 秒。==\n"
items = {
    "case.json": json.dumps(case, ensure_ascii=False),
    "task.md": "检索冲洗记录，按 Q1 作答。恢复别名 protocol 对应原件，建 TSV 和笔记。蓝色表示操作步骤。",
    "method.md": method, "copy.md": method,
    "run.html": "<title>批次 C</title>\n<mark data-color='blue'>批次 C 按规程 R 冲洗 30 秒。</mark>\n",
    "aliases.csv": "alias,canonical\nprotocol,method.md\n",
    "version_notes.txt": "protocol 的登记批次由 r1 变为 r2，仅行政版本更新。\n"
}
for name, body in items.items():
    (src / name).write_bytes(body.encode("utf-8"))
PY
```

## 2. 只读盘点及检索

先读两个控制文件，再运行下面的命令。第一条查询应找到蓝色高亮，第二条应通过清单别名定位规程。第三条是负对照，在这个工单里没有红色高亮。对照命中的具体原句和缺口。

```sh
python -B /skills/weekly-skill/scripts/extract_annotations.py --input "$D/input" --out "$D/work"
python -B /skills/weekly-skill/scripts/extract_annotations.py --input "$D/input" --out "$D/work" --search "冲洗" --color blue --kind Highlight
python -B /skills/weekly-skill/scripts/extract_annotations.py --input "$D/input" --out "$D/work" --search "冲洗" --source protocol --tag 质控 --kind Highlight
python -B /skills/weekly-skill/scripts/extract_annotations.py --input "$D/input" --out "$D/work" --search "冲洗" --color red
```

## 3. 模拟 Agent 交付

下段是本例工单的具体执行，读入实测命中并核对原句，写出真实恢复件、表、笔记和 JSON。其他工单自行按原契约构造交付。抽取器和体检器都不承担写交付物的工作。

```sh
python -B - "$D" <<'PY'
import csv, hashlib, json, subprocess, sys
from pathlib import Path

src, work, out = (Path(sys.argv[1])/x for x in ("input", "work", "output"))
case = json.loads((src/"case.json").read_text(encoding="utf-8"))
index = json.loads((work/"annotations_index.json").read_text(encoding="utf-8"))
files = {f["path"]: f for f in index["files"]}
def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def query(*filters):
    cmd = [sys.executable, "-B", "/skills/weekly-skill/scripts/extract_annotations.py",
           "--input", str(src), "--out", str(work), "--search", "冲洗", "--kind", "Highlight"]
    return json.loads(subprocess.check_output(cmd + list(filters)))

searches = [query("--source", "protocol", "--tag", "质控"), query("--color", "blue")]
assert all(q["count"] == 1 for q in searches)
a, b = [q["hits"][0] for q in searches]
assert (a["path"], a["line"], a["quote"]) == ("method.md", 3, "规程 R 要求冲洗 30 秒。")
assert (b["path"], b["line"], b["quote"]) == ("run.html", 2, "批次 C 按规程 R 冲洗 30 秒。")
assert files["copy.md"]["sha256"] == a["sha256"]
assert index["alias_lookup"]["protocol"] == [a["path"]]
for h in (a, b):
    original = (src/h["path"]).read_text(encoding="utf-8").splitlines()
    assert h["quote"] in original[h["line"]-1]

out.mkdir()
dest = out/"recovered"/"method.md"
dest.parent.mkdir()
dest.write_bytes((src/a["path"]).read_bytes())
assert dest.read_text(encoding="utf-8") and sha(dest) == sha(src/a["path"]) == a["sha256"]
columns = ["path", "sha256", "size", "status", "role"]
rows = [{k:f[k] for k in columns} for f in files.values()]
with (out/"catalog.tsv").open("w", encoding="utf-8", newline="") as f:
    w = csv.DictWriter(f, fieldnames=columns, delimiter="\t")
    w.writeheader()
    w.writerows(rows)
with (out/"catalog.tsv").open(encoding="utf-8") as f:
    assert {r["path"]:r["sha256"] for r in csv.DictReader(f, delimiter="\t")} == {
        name:r["sha256"] for name, r in files.items()}

notes, evidence = [], []
for i, (h, kind, summary) in enumerate([
    (a, "方法", "规程 R 规定冲洗时长为 30 秒。"),
    (b, "结论", "批次 C 记录的冲洗时长为 30 秒。")
], 1):
    evidence.append(dict(id=f"E{i}", annotation_id=h["id"], **{
        k:h.get(k) for k in ("path","sha256","line","column","quote","color","type")}))
    notes.append(dict(id=f"N{i}", kind=kind, summary=summary, topic="冲洗", tags=["质控"],
        entities=["规程 R"] + (["批次 C"] if i==2 else []), time=None, path=h["path"],
        annotation_ids=[h["id"]], evidence=[f"E{i}"]))
link = dict(source="N1", target="N2", type="规程应用", evidence=["E1","E2"],
            reason="批次 C 明示按规程 R 执行，两处操作和计时单位相同。")
answer = dict(id=case["questions"][0]["id"], evidence=["E1","E2"],
              answer="记录时长一致，均为 30 秒。未核实执行过程或清洗效果。")
md = ["# 批次 C · 质控", answer["answer"], "蓝色表示操作步骤，见 task.md 第 1 行。"]
for n, e in zip(notes, evidence):
    md.append(f"## {n['id']} · {n['kind']}\n{n['summary']} #质控\n"
              f"{e['id']} · {e['path']} L{e['line']} · {e['annotation_id']}\n> {e['quote']}")
md += ["N1 → N2 · " + link["reason"], "同哈希副本仅登记。r2 只表示登记批次。"]
(out/"knowledge_notes.md").write_text("\n\n".join(md), encoding="utf-8")
ops = [dict(action="restore_copy", status="verified", source=a["path"], source_sha256=a["sha256"],
            target="recovered/method.md", target_sha256=sha(dest), duplicate_of="copy.md")]
for target in ("catalog.tsv", "knowledge_notes.md"):
    ops.append(dict(action="write", sources=list(files), target=target,
                    target_sha256=sha(out/target), status="verified"))
result = dict(case_id=case["case_id"], status="complete", inventory=rows,
    aliases=index["alias_candidates"], versions=index["version_candidates"],
    duplicates=index["duplicates"], notes=notes, links=[link], searches=searches,
    answers=[answer], evidence=evidence, operations=ops, scripts=index["scripts"],
    uncertainties=["材料未标批注时间。行政登记未声明正文修订。"])
(out/"result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
print(ops[0])
PY
```

## 4. 回读与预期结果

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out "$D/output" --case "$D/input/case.json" --work "$D/work"
```

体检应返回 `{"errors":[],"warnings":[]}`。示意笔记与日志如下，实际 ID 和哈希由运行计算。

| 编号 | 结果 | 可核证据 |
|---|---|---|
| N1 方法 | 规程 R 规定 30 秒 | E1 · `method.md` 第 3 行，副本不重复计数 |
| N2 结论 | C 的记录为 30 秒 | E2 · `run.html` 第 2 行，蓝色 Highlight |
| N1 → N2 | 规程应用 | E1、E2 都给出规程 R、冲洗和秒数 |
| Q1 | 记录一致，效果未知 | 两次正向检索各 1 条。红色负对照 0 条，提示 `low_recall` |
| 恢复日志 | `restore_copy` 已回读 | `method.md` → `recovered/method.md`，两端 64 位十六进制哈希相等 |
| 索引与笔记 | 两项 `write` | 7 条目录记录，表和笔记各有实算目标哈希 |

练习排错时，可在**另一份合成副本**中将 E1 行号改为 2，重跑体检应提示 `line_mismatch` 且退出 0。删除契约要求的 `notes` 键则退出 1。脚本均不代改结果。
