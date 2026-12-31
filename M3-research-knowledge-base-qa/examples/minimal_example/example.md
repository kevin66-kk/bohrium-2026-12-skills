# 最小调用示例（虚构数据，仅演示接口）

在空白示例环境中准备以下五个文件。每个文件均为 UTF-8，无 BOM，正文末尾一个 LF。请 Agent 按工单检索、裁决库内版本并恢复可读副本。工单给的 K 与 k 仅用于本例。

|/input 下的路径|全部内容|
|---|---|
|case.json|`{"case_id":"demo-k","output_contract":{"required":["answers","evidence","status","operations","uncertainties"]}}`|
|task.md|Q1 库内现行保温时间是多少？Q2 有出版社修订证明吗？为 K（别名 k）重建 catalog.csv，将现行副本恢复到 restored/k.txt。|
|k_v1.txt|保温 6 min。|
|k_v2.txt|保温 8 min。|
|versions.md|采用 k_v2.txt，保留 k_v1.txt 供追溯。|

## 建库与核读

```sh
python -B /skills/weekly-skill/scripts/index_kb.py --input /input --out /app/work
python -B /skills/weekly-skill/scripts/index_kb.py --search '保温' --file 'k_v'
python -B /skills/weekly-skill/scripts/index_kb.py --diff k_v1.txt k_v2.txt
python -B /skills/weekly-skill/scripts/index_kb.py --show versions.md --lines 1-1
python -B /skills/weekly-skill/scripts/index_kb.py --search '出版|修订|勘误|erratum|publisher' --regex
```

保温时间查询命中两行。差异块 before 和 after 都指向第 1 行，逐字核读后依管理说明裁决。最后一条检索默认零命中，追加 `--include-control` 才会命中 task.md 中的问题。

## 由 Agent 实际交付

下段仅按本例工单运行一次。以独占方式新建，已有目标时先核对归属和哈希。恢复和重建由 Agent 执行，建库器和体检器都不写交付目录。

```python
import csv
from hashlib import sha256
from pathlib import Path

src, out = Path("/input"), Path("/app/output")
copy = out / "restored/k.txt"
catalog = out / "catalog.csv"
copy.parent.mkdir(parents=True, exist_ok=False)
def digest(p):
    return sha256(p.read_bytes()).hexdigest()

current = src / "k_v2.txt"
with copy.open("xb") as f:
    f.write(current.read_bytes())
assert digest(copy) == digest(current)
with catalog.open("x", encoding="utf-8", newline="") as f:
    w = csv.writer(f, lineterminator="\n")
    w.writerow(["id", "alias", "source_path", "source_sha256", "state", "target"])
    for name, state, dest in [("k_v1.txt", "historical", ""), ("k_v2.txt", "current", "restored/k.txt")]:
        w.writerow(["K", "k", name, digest(src / name), state, dest])
with catalog.open(encoding="utf-8", newline="") as f:
    rows = list(csv.DictReader(f))
found = [r for r in rows if r["id"] == "K" and r["alias"] == "k" and r["state"] == "current"]
assert len(rows) == 2 and len(found) == 1
assert (out / found[0]["target"]).read_text(encoding="utf-8") == "保温 8 min。\n"
print(digest(current), digest(copy), digest(catalog))
```

核对实际打印的哈希。以下是直接写入 `/app/output/result.json` 的示例输出。

```json
{
  "case_id": "demo-k",
  "status": "partial",
  "answers": [
    {"id":"Q1","answer":"管理说明 [E3] 指定库内采用 8 min [E2]。旧值 6 min [E1] 比现行值少 2 min，仅供追溯。"},
    {"id":"Q2","answer":"资料库无依据。管理说明 [E3] 没有出版商修订记录。"}
  ],
  "evidence": [
    {"id":"E1","file":"k_v1.txt","version":"v1","sha256":"b58b764a702729875df1c59bbc82fc4dbb37ded489c2cf355adba2e3b026d01d","line":1,"quote":"保温 6 min。"},
    {"id":"E2","file":"k_v2.txt","version":"v2","sha256":"215c56c3e76a51c14cd4bf350e12ba4468c86c12dc45f71f9cbf72d7e37eae1f","line":1,"quote":"保温 8 min。"},
    {"id":"E3","file":"versions.md","version":"unknown","sha256":"11e313b9098123dfe0fc02c3ff224daac306b7228e73095e7e1259312320c495","line":1,"quote":"采用 k_v2.txt，保留 k_v1.txt 供追溯。"}
  ],
  "operations": [
    "Q1 字面检索 保温，限定 k_v，2 行 2 路径 2 哈希。比较 E1、E2，按 E3 将 E2 标为当前。",
    "Q2 检索两版正文和管理说明，正则 出版|修订|勘误|erratum|publisher 命中 0 行。复读全件，仅在放开控制文件后命中 task.md。",
    {"action":"copy","source_path":"k_v2.txt","source_sha256":"215c56c3e76a51c14cd4bf350e12ba4468c86c12dc45f71f9cbf72d7e37eae1f","target":"restored/k.txt","target_sha256":"215c56c3e76a51c14cd4bf350e12ba4468c86c12dc45f71f9cbf72d7e37eae1f","check":"重开读到保温 8 min。"},
    {"action":"index","sources":["E1","E2","E3"],"target":"catalog.csv","target_sha256":"a88a78a6ff8c6f1dfb3f0e7fbc758ca4e7f55e63c75efca90caf22531d380cd8","check":"新建 2 行。以 K、k 和 current 重查，唯一命中 k_v2.txt。"},
    "本次新增两个产物，回退时撤销本次映射，保留原件，可按 E1 至 E3 重新生成。"
  ],
  "uncertainties":["Q2 缺出版商修订通知及其标识。补入获准通知后重建索引，核对涉及的版本和日期。"]
}
```

同步写 `/app/output/qa_report.md`，示例节选如下。

> Q1 依据 versions.md 第 1 行 [E3]，采用 k_v2.txt 第 1 行“保温 8 min。”[E2]。旧稿 k_v1.txt 第 1 行“保温 6 min。”[E1]，差值 8 − 6 = 2 min。重开 catalog.csv，以 K 和 k 回查，现行副本 restored/k.txt 与 E2 哈希一致。完整记录见 result.json。  
> Q2 上述三份资料中检索出版、修订、勘误、erratum、publisher 均无命中。仅工单提及，待取得出版商通知及标识后复查。

## 只读体检

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

预期 `/app/work/delivery_check.json` 中 citations_checked 为 3，artifacts_checked 为 2，errors 和 warnings 均为空。Q2 的证据缺口仍然存在。
