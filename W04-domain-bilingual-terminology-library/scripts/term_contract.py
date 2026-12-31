"""Blank W04 field examples. Do not put template sample values into a delivery."""
from pathlib import PurePosixPath
import re


def file_key(name):
    name = PurePosixPath(name).name.casefold().replace("_", "-")
    name = re.sub(r"^template[-.]|[-.](template|tmpl|example|sample)(?=\.|$)", "", name)
    if name == "summary":
        return "summary.md"
    return name if "." in name else name + ".json"


def collect_templates(files, docs, refs, cfg, base):
    """Preserve case-specific templates ahead of common templates by filename."""
    templates = {}
    folder = refs.get("templates")
    inline = cfg.get("templates")
    lookup = {p: file_key(name) for p, name in refs.get("template_paths", {}).items()}
    if isinstance(inline, dict):
        for name, value in inline.items():
            if isinstance(value, (dict, list)):
                templates[file_key(name)] = value
    local = PurePosixPath(base).parent

    def priority(item):
        p = PurePosixPath(item["path"])
        return item["path"] not in lookup, not (folder and p.is_relative_to(folder)), not p.is_relative_to(local)

    for item in sorted(files, key=priority):
        path = item["path"]
        p = PurePosixPath(path)
        if item["state"] != "indexed":
            continue
        if (path in lookup or (folder and p.is_relative_to(folder))
                or any(part.casefold() in ("template", "templates") for part in p.parts)):
            templates.setdefault(lookup.get(path, file_key(p.name)), docs.get(path, item["content"]))
    return templates


def overlay(shape, template):
    """Merge field structure only. Empty template arrays retain one blank row when applicable."""
    if isinstance(template, dict):
        result = dict(shape) if isinstance(shape, dict) else {}
        if "properties" in template and isinstance(template["properties"], dict):
            return result_shape(result, template)
        for name, value in template.items():
            result[name] = overlay(result.get(name), value)
        return result
    if isinstance(template, list):
        row = shape[0] if isinstance(shape, list) and shape else None
        if template and isinstance(template[0], dict):
            return [overlay(row, template[0])]
        return shape if isinstance(shape, list) else []
    if shape is not None:
        return shape
    if isinstance(template, bool):
        return False
    if isinstance(template, (int, float)):
        return 0
    return None if template is None else ""


def result_shape(shape, contract):
    if isinstance(contract, list):
        contract = {"required": contract}
    if not isinstance(contract, dict):
        return shape
    kind = contract.get("type")
    if kind == "array" or "items" in contract:
        items = contract.get("items")
        example = shape[0] if isinstance(shape, list) and shape else None
        if isinstance(items, dict):
            return [result_shape(example, items)]
        return shape if isinstance(shape, list) else []
    if kind in ("number", "integer", "boolean", "string", "null"):
        if kind == "string":
            return shape if isinstance(shape, str) else ""
        return {"boolean": False, "null": None}.get(kind, 0)
    if (not any(k in contract for k in ("properties", "fields", "type"))
            and not isinstance(contract.get("required"), (list, dict)) and not isinstance(shape, dict)):
        return "" if shape is None else shape
    if not isinstance(shape, dict):
        shape = {}
    for k in ("result", "result.json", "result_json", "result_schema", "schema", "json_schema",
              "result_json_schema", "output_schema"):
        if isinstance(contract.get(k), (dict, list)):
            shape = result_shape(shape, contract[k])
    props = contract.get("properties", contract.get("fields", {}))
    if isinstance(props, list):
        props = {v["name"]: v for v in props if isinstance(v, dict) and "name" in v}
    if isinstance(props, dict) and ("properties" in contract or "fields" in contract):
        for name, spec in props.items():
            shape[name] = result_shape(shape.get(name), spec)
        if contract.get("additionalProperties") is False:
            shape = {k: v for k, v in shape.items() if k in props}
    for name in ("required", "required_fields", "required_keys", "required_top_level_fields",
                 "required_result_fields", "required_top_level_keys", "required_result_keys",
                 "required_top_level", "result_required_fields"):
        spec = contract.get(name)
        if isinstance(spec, dict):
            spec = spec.get("result.json", spec.get("result", list(spec)))
        for label in spec if isinstance(spec, list) else []:
            if isinstance(label, dict):
                if not label.get("required", True):
                    continue
                label = next((label[k] for k in ("name", "key", "field", "path") if k in label), None)
            if isinstance(label, str) and label:
                parts = label.removeprefix("$.").split(".")
                node = shape
                for part in parts[:-1]:
                    if not isinstance(node.get(part), dict):
                        node[part] = {}
                    node = node[part]
                node.setdefault(parts[-1], "")
    return shape


def skeleton(index, support):
    cfg = index["config"]
    folder = PurePosixPath(index["delivery_directory"]).relative_to("/app/output")
    term = dict(term_id="", zh="", en="", subfield="", definition="", usage_boundary="",
                aliases=[], evidence_ids=[], status="collected", status_reason="")
    excerpt = dict(excerpt_id="", quote="", locator="")
    source = dict(source_id="", work_id="", title="", language="", url=None, read_scope="", excerpts=[excerpt])
    evidence = dict(evidence_id="", term_id="", source_id="", **excerpt, support_type="", concept_note="")
    change = dict(action="", term_id="", before=None, after=None, merged_into=None, reason="", evidence_ids=[])
    if index["mode"] in ("maintain", "update"):
        change["request_id"] = ""
    log = dict(model="", tools=[], mode=index["mode"], network_used=False, started_at="", ended_at="",
               human_edits=[], limitations=[])
    if "material_version" in cfg:
        log["material_version"] = cfg["material_version"]
    shape = {
        "terms.json": {"library_version": "", "terms": [term]},
        "pending.json": {"terms": [dict(term, status="pending")]},
        "sources.json": {"sources": [source]},
        "evidence.json": {"evidence": [evidence]},
        "changes.json": {"changes": [change]},
        "run-log.json": log,
        "summary.md": "范围、版本与覆盖；收录和待补证数；独立文献数；逐项修订及依据；缺口和下一步。",
    }
    files = {name: (folder / name).as_posix() for name in shape}
    result = dict(case_id=index["case_id"], mode=index["mode"], directory=folder.as_posix(),
                  files=files, counts=dict(collected=0, pending=0), limitations=[])
    shape["result.json"] = result_shape(result, cfg.get("output_contract"))
    for name, template in index["templates"].items():
        if name in shape and isinstance(template, dict):
            shape[name] = overlay(shape[name], template)
        if name == "summary.md" and isinstance(template, str):
            shape[name] = template
    final = shape["result.json"]
    if isinstance(final, dict):
        for name, value in final.items():
            if value == "" and name.endswith("_count"):
                final[name] = 0
            if value == "" and name in ("delivery", "delivery_dir", "delivery_directory",
                                         "output_dir", "output_directory"):
                final[name] = folder.as_posix()
    shape.update(support_types=sorted(support), states=["missing", "unread", "access_failed", "concept_mismatch"],
                 delivery_directory=index["delivery_directory"], result_path="/app/output/result.json",
                 instructions=[
                     "仅供查字段。按实际模板和 output_contract 调整字段，逐件直接写出，勿将本文件交付。",
                     "数组中空行只示范结构。无记录保留空数组，build 的 changes 为空数组。",
                     "修订填写 before/after 原值及新值，新增 before 为 null，合并写明 merged_into。",
                     "日志按本次实际情况填写。首份自动七件另存 raw/，复核后只同步最终七件与 result.json。"])
    return shape
