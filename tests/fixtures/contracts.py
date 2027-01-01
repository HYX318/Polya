"""Assertions against the Python browser contracts."""

from typing import Literal, Union, get_args, get_origin, get_type_hints


def check_shape(typ, value, path="response"):
    if hasattr(typ, "__required_keys__"):
        if not isinstance(value, dict):
            raise AssertionError(f"{path} must be a JSON object")
        missing = typ.__required_keys__ - value.keys()
        if missing:
            raise AssertionError(f"{path} is missing {missing}")
        for name, field_type in get_type_hints(typ).items():
            if name in value:
                check_shape(field_type, value[name], path + "." + name)
        return
    origin, args = get_origin(typ), get_args(typ)
    if origin is list:
        if not isinstance(value, list):
            raise AssertionError(f"{path} must be an array")
        for i, item in enumerate(value):
            check_shape(args[0], item, f"{path}[{i}]")
    elif origin is dict:
        if not isinstance(value, dict):
            raise AssertionError(f"{path} must be an object")
        for key, item in value.items():
            check_shape(args[0], key, path)
            check_shape(args[1], item, f"{path}[{key}]")
    elif origin is Literal:
        if value not in args:
            raise AssertionError(f"{path} unexpected enum value {value}")
    elif origin is Union:
        for member in args:
            try:
                check_shape(member, value, path)
                return
            except AssertionError:
                pass
        raise AssertionError(f"{path} does not match {typ}")
    elif type(value) is not typ:
        raise AssertionError(f"{path} must have type {typ.__name__}")
