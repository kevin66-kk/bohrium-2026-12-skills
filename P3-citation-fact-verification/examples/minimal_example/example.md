# 合成微论文与核验示例

题名、姓名和所有数据均为虚构。以下只演示调用与复核，不对应平台案例。在 Skill 根目录将代码块保存到包外的 demo.py，执行 `python -B -X utf8 路径/demo.py`。脚本在系统临时目录创建独立示例，打印结果和目录。需要指定磁盘时先设置 TMPDIR。仅需 Python 3.9+。

```python
from pathlib import Path
import json, subprocess, sys, tempfile

root = Path(tempfile.mkdtemp(prefix="citation-demo-"))
src, work, out = [root / name for name in ("input", "work", "output")]
src.mkdir()
def write(path, value):
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, indent=2)
    path.write_text(value, encoding="utf-8")

write(src / "task.md", "核验引文支持、摘要与表格计数、被引文章当前撤稿状态。")
write(src / "case.json", {
    "case_id": "demo-mirror", "manuscript": "mirror.md",
    "review_facets": ["citation", "counts", "status"],
    "output_contract": ["summary", "findings", "follow_up"]
})
write(src / "mirror.md", """# 十面样镜的室内测量
## 摘要
10 面样镜中有 4 面达标。
## 方法
在室温下逐面测量 10 面样镜，偏移不超过 1 mm 为达标。
## 结果
表1 全部样镜中，偏移不超过 1 mm 的有 4 面，其余 6 面。
## 讨论
既往试验报告室内偏移平均减少了 2 mm [1]。
本次未设对照，不能估计改装效果。
## 声明
仅测器件，无利益冲突，无外部经费。测量汇总见表1。
## 参考文献
[1] Lin A. Bench mirrors. Optics Notes. 2024.""")
write(src / "lin.txt", """Lin A. Bench mirrors. Optics Notes. 2024.
结果：室内偏移平均减少了 2 mm。没有测量室外偏移。""")

def run(script, *args):
    subprocess.run([sys.executable, "-B", "scripts/" + script + ".py",
                    *map(str, args)], check=True)

draft = work / "audit_draft.json"
run("index_citations", "--input", src, "--out", work, "--init", draft)
run("index_citations", "--out", work, "--show", "mirror.md", "--lines", "1-14")
args = ("--index", work / "manuscript_index.json", "--audit", draft,
        "--case", src / "case.json", "--out", out)
run("verify_citation_audit", *args, "--checkpoint")
a = json.loads(draft.read_text(encoding="utf-8"))

# 合成示意输出 · Agent 根据上面的原句填写结构化审查单
a["findings"] = [
    {"facet":"citation", "support_verdict":"fully_supported",
     "finding_type":"verified_sound", "severity":"none",
     "manuscript_location":"mirror.md#p1:L9",
     "manuscript_quote":"既往试验报告室内偏移平均减少了 2 mm [1]。",
     "ref_id":"1", "source_location":"lin.txt#p1:L2",
     "source_quote":"室内偏移平均减少了 2 mm。没有测量室外偏移。",
     "rationale":"条目与附件著录一致。场景、方向、均值及单位吻合，未外推至室外。",
     "actionable_revision":"保留室内限定和条目 [1]。", "verification_status":"pass"},
    {"facet":"counts", "support_verdict":"not_applicable",
     "finding_type":"verified_sound", "severity":"none",
     "manuscript_location":"mirror.md#p1:L3", "manuscript_quote":"10 面样镜中有 4 面达标。",
     "ref_id":"", "source_location":"mirror.md#p1:L7",
     "source_quote":"表1 全部样镜中，偏移不超过 1 mm 的有 4 面，其余 6 面。",
     "additional_evidence":[{"location":"mirror.md#p1:L5","quote":"偏移不超过 1 mm 为达标。"}],
     "rationale":"同一阈值和分析单位。4+6=10，表1与摘要均为4/10。",
     "actionable_revision":"保留原计数和阈值。", "verification_status":"pass"},
    {"facet":"status", "support_verdict":"unverifiable_needs_review",
     "finding_type":"needs_review", "severity":"none",
     "manuscript_location":"mirror.md#p1:L14",
     "manuscript_quote":"[1] Lin A. Bench mirrors. Optics Notes. 2024.",
     "ref_id":"1", "source_location":"", "source_quote":"",
     "rationale":"仅有文章摘录，未附出版状态快照，离线无法确认当前状态。",
     "actionable_revision":"按作者题名和年份核期刊公告、Crossref 记录，保存日期与关联标识。",
     "verification_status":"needs_review", "limitation":"offline"}
]
a["contract"]["follow_up"] = "$pending"
a["changes"] = ["已比对条目1与附件，复核样镜计数，登记缺失的出版状态证据。"]
write(draft, a)
run("verify_citation_audit", *args, "--merge")
run("verify_citation_audit", *args)
print(root)
```

## 合成示意输出 · 审计摘要

以下为 audit_check.json 节选。result.json 保留 case_id、完整审查单、证据、follow_up 和不确定性。citation_audit_report.md 按序号列双方原句。可把 L9 改为 L8 再合并，预期拒绝错误定位。

```json
{
  "case_id": "demo-mirror",
  "ok": true,
  "stage": "final",
  "status": "partial",
  "counts": {"pass": 2, "issue": 0, "needs_review": 1, "unchecked": 0},
  "coverage": {"citation": [1], "counts": [2], "status": [3]}
}
```
