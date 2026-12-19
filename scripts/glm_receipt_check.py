"""校验控制台回执文档(console-receipt/v1)的字段合法性，返回中文错误信息列表，空列表表示合格。"""


def _is_nonempty_str(value) -> bool:
    """判断 value 是否为 strip 后仍非空的字符串。"""
    return isinstance(value, str) and value.strip() != ""


def validate_receipt_doc(doc) -> list[str]:
    """逐项校验收据文档并收集全部错误；doc 非 dict 时仅返回单条错误。"""
    if not isinstance(doc, dict):
        return ["doc必须是dict类型"]

    errors = []

    # 2. schema 须精确等于指定版本号
    if doc.get("schema") != "console-receipt/v1":
        errors.append('schema必须等于"console-receipt/v1"')

    # 3. result 必填，须为 strip 后非空的字符串
    if "result" not in doc:
        errors.append("result为必填字段")
    elif not _is_nonempty_str(doc["result"]):
        errors.append("result必须是非空字符串(strip后非空)")

    # 4. task_id / seat 可选，存在则须为非空字符串
    for field in ("task_id", "seat"):
        if field in doc and not _is_nonempty_str(doc[field]):
            errors.append(f"{field}必须是非空字符串(strip后非空)")

    # 5. evidence 可选，存在则须为非空列表且逐项非空字符串
    if "evidence" in doc:
        evidence = doc["evidence"]
        if not isinstance(evidence, list):
            errors.append("evidence必须是列表")
        elif not evidence:
            errors.append("evidence必须是非空列表")
        else:
            for index, item in enumerate(evidence):
                if not _is_nonempty_str(item):
                    errors.append(
                        f"evidence[{index}]必须是非空字符串(strip后非空)"
                    )

    # 6. conditions 可选，须为列表(可空)且逐项非空字符串
    if "conditions" in doc:
        conditions = doc["conditions"]
        if not isinstance(conditions, list):
            errors.append("conditions必须是列表")
        else:
            for index, item in enumerate(conditions):
                if not _is_nonempty_str(item):
                    errors.append(
                        f"conditions[{index}]必须是非空字符串(strip后非空)"
                    )

    return errors
