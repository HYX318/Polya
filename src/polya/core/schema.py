"""Small JSON schema builders and strict validation for structured model results."""

STR = {"type": "string"}
ALLOW_EMPTY = {"type": "string", "minLength": 0}


def obj(**fields):
    return dict(type="object", properties=fields, required=list(fields), additionalProperties=False)


def array(item):
    return dict(type="array", items=item)


def choice(*values):
    return dict(type="string", enum=list(values))


def validate(value, spec, path="$"):
    typ = spec["type"]
    if typ == "object":
        if not isinstance(value, dict):
            raise ValueError(f"{path} 需要对象")
        for k, child in spec["properties"].items():
            if k not in value:
                raise ValueError(f"{path}.{k} 缺少必填字段")
            validate(value[k], child, f"{path}.{k}")
        if len(value) != len(spec["properties"]):
            raise ValueError(f"{path} 含未声明字段")
    elif typ == "array":
        if not isinstance(value, list):
            raise ValueError(f"{path} 需要列表")
        for i, item in enumerate(value):
            validate(item, spec["items"], f"{path}[{i}]")
    elif not isinstance(value, str):
        raise ValueError(f"{path} 需要文本")
    elif len(value.strip()) < spec.get("minLength", 1):
        raise ValueError(f"{path} 文本过短或为空")
    elif "enum" in spec and value not in spec["enum"]:
        raise ValueError(f"{path} 需要使用约定选项（{'、'.join(spec['enum'])}）")
