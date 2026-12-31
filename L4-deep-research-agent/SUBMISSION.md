# L4 深度研究 Agent · agent-f8fb8bda

## 好任务

研究人员决定是否推进一个选题时，需要知道哪些比较成立、相反结果来自哪里、现有资源能验证到哪一步。两条记录可能来自同一篇研究，两个方向相反的数值也可能采用了不同分母。这个 Skill 让读者沿一句判断追到研究问题、筛选记录、原始段落和计算步骤，也能识别还缺什么材料。适用于给定多来源材料的综述、筛选、趋势分析和受约束的选题评估。

## 好作品

**安装与权限**　将本包按原目录安装到 /skills/weekly-skill，加载 SKILL.md。版本 1.0.0 需要 Python 3.9 或更高版本及标准库，无需联网或安装 Python 包。资源及权限见 /skills/weekly-skill/environment/resources.yaml。只读 /input/case.json、当次 task.md 和真实原件。给 /app/work 及 /app/output 写权限，每例独立工作区。

1. **盘点。** 运行下列命令。research_index.json 保留原契约、文件清单、哈希、重复别名、页文和表格预览。逐条核对记录与独立研究。优先使用 PATH 中已有的 Poppler pdftotext，缺失时使用内置文本层解析器。复杂排版、字体映射、扫描与加密可能导致漏字或空页，无自动 OCR，须回看原件并注明不可核范围。

```sh
python -B /skills/weekly-skill/scripts/research_workspace.py index --input /input --out /app/work
```

2. **规划与交付。** 按 /skills/weekly-skill/references/deep-research-playbook.md 定义可检索的子问题、前瞻协议、依赖和停止条件。用案例词替换下方短语，记录支持、反例和边界。search 自动记录参数、命中和异常。对其他真实动作使用 note。在 /app/work/research_trace.jsonl 找到失败步，用 --retry-of 关联下一次尝试。检索为空时换同义词，来源不可用时明确限制并继续其他分支。

```sh
python -B /skills/weekly-skill/scripts/research_workspace.py search --work /app/work --query '亮度' --subq Q2
```

由 Agent 直接按 output_contract 写 /app/output/result.json 和 /app/output/deep_research_report.md。两份交付共用问题、证据和结论 ID，保留精确定位、纳排理由、复算过程、冲突双方和未决问题。字段解释和从输入到输出的完整示例见 /skills/weekly-skill/examples/minimal_example/example.md。

3. **自查。** 运行下列命令，读取 /app/work/delivery_check.json。退出码 1 限于结果无法作为合法 JSON 读取、case_id 或必填项缺失、必填占位及类型错误。脚本支持字段列表、描述映射及常见 JSON Schema 必填和类型约束。复杂条件仍需对照原契约。引文未命中、映射缺口、冲突和越界风险仅提示人工复核。核引会合并空白，无法验证因果解释。检查过程不改写交付物。

```sh
python -B /skills/weekly-skill/scripts/verify_delivery.py --out /app/output --case /input/case.json --work /app/work
```

## 好效果

本地用合成语料离线验证了 10 条记录与 9 份唯一内容的对应关系。相同副本在默认检索中只命中一次。27 条命中可分两页取回，长 JSON 末尾和多行 CSV 均能回到原文。两组相反的功率差可按原表复算。扫描空页单列。注入伪引文、错误页码或越界断言会收到提示，缺字段和类型冲突可被检出。体检前后结果、报告的字节和修改时间保持一致。

这些检查衡量流程可复跑性。尚无本作品在正式案例上的同条件对照或分数。建议按平台同输入、同预算记录，比较关键结论可回链率、冲突双边覆盖和无新增证据的重复检索次数。维护时可替换领域比较字段并保留步骤与定位约定，更新版本后重跑示例和失败恢复检查。
