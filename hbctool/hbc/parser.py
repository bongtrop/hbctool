import copy

from hbctool.util import read, write
from .definition import HBCError

BYTECODE_ALIGNMENT = 4
OVERFLOWED_FLAG = 1 << 5
STATIC_MODULES_OPTION = 1 << 1


def _is_table(entry):
    return isinstance(entry, dict)


def _read_fields(f, layout):
    return {key: read(f, layout[key]) for key in layout}


def _write_fields(f, values, layout):
    for key in layout:
        if key not in values:
            raise HBCError(
                f"The field '{key}' is missing. The folder was created by an older hbctool that "
                "misread this version. Disassemble the original bundle again.")
        try:
            write(f, values[key], layout[key])
        except ValueError as error:
            raise HBCError(f"Cannot write the field '{key}': {error}")


def _large_header_offset(small, definition):
    field = definition["largeHeaderOffset"]
    return (small[field["high"]] << field["shift"]) | small["offset"]


def _read_function_header(f, definition):
    header = _read_fields(f, definition["smallFuncHeader"])
    if header["flags"] & OVERFLOWED_FLAG:
        header["small"] = copy.deepcopy(header)
        position = f.tell()
        f.seek(_large_header_offset(header, definition))
        header.update(_read_fields(f, definition["funcHeader"]))
        f.seek(position)
    return header


def _entry(section, header):
    if "staticEntry" in section and header["option"] & STATIC_MODULES_OPTION:
        return section["staticEntry"]
    return section["entry"]


def _read_section(f, entry, count):
    if _is_table(entry):
        return [_read_fields(f, entry) for _ in range(count)]
    values = read(f, [entry[0], entry[1], count])
    return values if isinstance(values, list) else [values]


def _write_section(f, entry, count, values):
    if _is_table(entry):
        if len(values) != count:
            raise ValueError(f"expected {count} entries, found {len(values)}")
        for value in values:
            _write_fields(f, value, entry)
    else:
        write(f, values, [entry[0], entry[1], count])


def parse(f, definition):
    obj = {}
    header = _read_fields(f, definition["header"])
    obj["header"] = header
    f.pad(BYTECODE_ALIGNMENT)

    obj["functionHeaders"] = [_read_function_header(f, definition) for _ in range(header["functionCount"])]
    f.pad(BYTECODE_ALIGNMENT)

    for section in definition["sections"]:
        obj[section["name"]] = _read_section(f, _entry(section, header), header[section["count"]])
        if section["align"]:
            f.pad(BYTECODE_ALIGNMENT)

    obj["instOffset"] = f.tell()
    obj["inst"] = f.readall()
    return obj


def export(obj, f, definition):
    try:
        _export(obj, f, definition)
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise HBCError(f"Cannot write the bundle: {error!r}. metadata.json has a missing or invalid value.")


def _export(obj, f, definition):
    header = obj["header"]
    _write_fields(f, header, definition["header"])
    f.pad(BYTECODE_ALIGNMENT)

    functionHeaders = obj["functionHeaders"]
    if len(functionHeaders) != header["functionCount"]:
        raise ValueError(f"expected {header['functionCount']} function headers, found {len(functionHeaders)}")
    for functionHeader in functionHeaders:
        _write_fields(f, functionHeader.get("small", functionHeader), definition["smallFuncHeader"])
    f.pad(BYTECODE_ALIGNMENT)

    for section in definition["sections"]:
        _write_section(f, _entry(section, header), header[section["count"]], obj[section["name"]])
        if section["align"]:
            f.pad(BYTECODE_ALIGNMENT)

    f.writeall(obj["inst"])
    end = f.tell()

    for functionHeader in functionHeaders:
        if "small" in functionHeader:
            offset = _large_header_offset(functionHeader["small"], definition)
            if offset >= end:
                raise ValueError(f"large function header at {offset} lies outside the file")
            f.seek(offset)
            _write_fields(f, functionHeader, definition["funcHeader"])
