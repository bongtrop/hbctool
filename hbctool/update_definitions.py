"""Generate Hermes bytecode definitions from the upstream Hermes repository.

Usage: python -m hbctool.update_definitions

Needs git and network access to GitHub. Reads the headers that describe the
bytecode format for every released or developed version, and writes one JSON
definition per version. Anything the parser does not recognize stops that
version, so an unknown format never becomes a wrong definition.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

HERMES_URL = "https://github.com/facebook/hermes"
DEFINITIONS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hbc", "definitions")

FORMAT = "BytecodeFileFormat.h"
OPCODES = "BytecodeList.def"
VERSION = "BytecodeVersion.h"
INCLUDE = "include/hermes/"
FORMAT_FILES = [INCLUDE + "BCGen/HBC/" + name for name in (VERSION, FORMAT, OPCODES)]
# Structs stored in the file but declared outside BytecodeFileFormat.h.
ENTRY_FILES = [INCLUDE + path for path in (
    "BCGen/ShapeTableEntry.h",
    "BCGen/HBC/StringKind.h",
    "Support/StringKind.h",
    "Support/BigIntSupport.h",
    "Support/RegExpSerialization.h",
    "Regex/RegexSerialization.h",
)]

OPERAND_TYPES = {
    "Reg8": "uint8_t",
    "Reg32": "uint32_t",
    "UInt8": "uint8_t",
    "UInt16": "uint16_t",
    "UInt32": "uint32_t",
    "Addr8": "int8_t",
    "Addr32": "int32_t",
    "Imm32": "int32_t",
    "Double": "double",
}
UINT_BITS = {"uint8_t": 8, "uint16_t": 16, "uint32_t": 32, "uint64_t": 64, "BytecodeOptions": 8}
ARRAY_SIZES = {"SHA1_NUM_BYTES": 20}
IGNORED_MACROS = ("DEFINE_JUMP_LONG_VARIANT", "DEFINE_RET_TARGET", "DEFINE_VALUE_BUFFER_USER",
                  "OPERAND_FUNCTION_ID", "OPERAND_BIGINT_ID", "ASSERT_EQUAL_LAYOUT1",
                  "ASSERT_EQUAL_LAYOUT2", "ASSERT_EQUAL_LAYOUT3", "ASSERT_EQUAL_LAYOUT4",
                  "ASSERT_MONOTONE_INCREASING")

PAIR_TYPE = "std::pair<uint32_t, uint32_t>"
# Section name: C++ element types whose layout this generator knows.
FIELD_TYPES = {
    "functionHeaders": ("hbc::SmallFuncHeader",),
    "stringKinds": ("StringKind::Entry",),
    "identifierTranslations": ("uint32_t",),
    "identifierHashes": ("uint32_t",),
    "stringTableEntries": ("hbc::SmallStringTableEntry",),
    "stringTableOverflowEntries": ("hbc::OverflowStringTableEntry",),
    "stringStorage": ("char", "uint8_t"),
    "arrayBuffer": ("uint8_t",),
    "literalValueBuffer": ("uint8_t",),
    "objKeyBuffer": ("uint8_t",),
    "objValueBuffer": ("uint8_t",),
    "objShapeTable": ("ShapeTableEntry",),
    "bigIntTable": ("bigint::BigIntTableEntry",),
    "bigIntStorage": ("uint8_t",),
    "regExpTable": ("RegExpTableEntry",),
    "regExpStorage": ("uint8_t",),
    "cjsModuleTable": (PAIR_TYPE,),
    "cjsModuleTableStatic": ("uint32_t", PAIR_TYPE),
    "functionSourceTable": (PAIR_TYPE,),
}

BYTES = ["uint", 8, 1]
WORD = ["uint", 32, 1]
PAIR = {"first": WORD, "second": WORD}
# Upstream section name: (hbctool name, header count field, entry layout).
# A string entry layout names the upstream struct to read it from.
SECTIONS = {
    "StringKinds": ("stringKinds", "stringKindCount", "StringKind"),
    "IdentifierTranslations": ("identifierTranslations", "identifierCount", WORD),
    "IdentifierHashes": ("identifierHashes", "identifierCount", WORD),
    "SmallStringTable": ("stringTableEntries", "stringCount", "SmallStringTableEntry"),
    "OverflowStringTable": ("stringTableOverflowEntries", "overflowStringCount", "OverflowStringTableEntry"),
    "StringStorage": ("stringStorage", "stringStorageSize", BYTES),
    "ArrayBuffer": ("arrayBuffer", "arrayBufferSize", BYTES),
    "LiteralValueBuffer": ("literalValueBuffer", "literalValueBufferSize", BYTES),
    "ObjectKeyBuffer": ("objKeyBuffer", "objKeyBufferSize", BYTES),
    "ObjectValueBuffer": ("objValueBuffer", "objValueBufferSize", BYTES),
    "ObjectShapeTable": ("objShapeTable", "objShapeTableCount", "ShapeTableEntry"),
    "BigIntTable": ("bigIntTable", "bigIntCount", "BigIntTableEntry"),
    "BigIntStorage": ("bigIntStorage", "bigIntStorageSize", BYTES),
    "RegExpTable": ("regExpTable", "regExpCount", "RegExpTableEntry"),
    "RegExpStorage": ("regExpStorage", "regExpStorageSize", BYTES),
    "CJSModuleTable": ("cjsModuleTable", "cjsModuleCount", PAIR),
    "FunctionSourceTable": ("functionSourceTable", "functionSourceCount", PAIR),
}
# v51 has no visitor calls. This is the order in its BytecodeDataProvider.cpp,
# where buffers follow each other without alignment. Its module table has two
# possible entry sizes, so it stays in the raw instruction bytes.
V51_SECTIONS = [("SmallStringTable", False), ("OverflowStringTable", False),
                ("IdentifierTranslations", False), ("StringStorage", False),
                ("ArrayBuffer", False), ("ObjectKeyBuffer", False), ("ObjectValueBuffer", True),
                ("RegExpTable", False), ("RegExpStorage", True)]


class FormatError(Exception):
    """The upstream format contains something this generator does not know."""


def require(condition, message):
    if not condition:
        raise FormatError(message)


def strip_comments(text):
    """Remove comments and keep line numbers."""
    text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group().count("\n"), text, flags=re.S)
    return re.sub(r"//[^\n]*", "", text)


def lower_first(name):
    return name[0].lower() + name[1:]


# Opcodes

def parse_opcodes(text):
    text = strip_comments(text)
    ops = {}
    jumps = {}
    conditions = []
    wasm_done = False

    def add(name, operands, count, where):
        require(not wasm_done, "%s: opcode %s follows the WebAssembly block" % (where, name))
        require(len(operands) == count, "%s: %s has the wrong operand count" % (where, name))
        for operand in operands:
            require(operand in OPERAND_TYPES, "%s: unknown operand type %s" % (where, operand))
        ops[name] = list(operands)

    def call(macro, args, where):
        opcode = re.match(r"DEFINE_OPCODE_(\d)$", macro)
        if opcode:
            add(args[0], args[1:], int(opcode.group(1)), where)
        elif macro in jumps:
            for name, operands in jumps[macro]:
                add(name.replace("name", args[0]).replace("##", ""), operands, len(operands), where)
        elif macro == "OPERAND_STRING_ID":
            require(args[0] in ops, "%s: unknown opcode %s" % (where, args[0]))
            ops[args[0]][int(args[1]) - 1] += ":S"
        elif macro == "DEFINE_OPERAND_TYPE":
            require(OPERAND_TYPES.get(args[0]) == args[1], "%s: unknown operand type %s %s" % (where, args[0], args[1]))
        else:
            require(macro in IGNORED_MACROS, "%s: unknown macro %s" % (where, macro))

    for match in re.finditer(r"(?m)^[ \t]*#(?:[^\n]*\\\n)*[^\n]*|(\w+)\s*\(([^)]*)\)|\S+", text):
        where = "%s:%d" % (OPCODES, text.count("\n", 0, match.start()) + 1)
        token = match.group().strip()
        if match.group(1):
            call(match.group(1), [a.strip() for a in match.group(2).split(",")], where)
            continue
        require(token.startswith("#"), "%s: cannot parse %s" % (where, token))
        directive = re.match(r"#\s*(\w+)\s*(\w*)", token)
        kind, name = directive.groups()
        if kind in ("ifndef", "ifdef"):
            guard = name.startswith("DEFINE_") or name in IGNORED_MACROS or name == "OPERAND_STRING_ID"
            require(guard if kind == "ifndef" else name == "HERMES_RUN_WASM", "%s: unknown condition %s" % (where, token))
            conditions.append(kind)
        elif kind == "endif":
            wasm_done = conditions.pop() == "ifdef" or wasm_done
        elif kind == "define" and name.startswith("DEFINE_JUMP_") and name[-1].isdigit():
            jumps[name] = [(op, [a.strip() for a in args.split(",")])
                           for op, args in re.findall(r"DEFINE_OPCODE_\d\(([\w#]+), ([^)]*)\)", token)]
        else:
            require(kind in ("define", "undef"), "%s: unknown directive %s" % (where, token))
    require(ops, "%s: no opcodes found" % OPCODES)
    return ops


# File layout

def struct_body(text, name, where):
    match = re.search(r"\bstruct %s\s*\{" % name, text)
    require(match, "%s: struct %s not found" % (where, name))
    depth, i = 1, match.end()
    while depth:
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        i += 1
    return text[match.end():i - 1]


def remove_blocks(body):
    """Drop nested {...} blocks, which hold code rather than fields."""
    while "{" in body:
        body = re.sub(r"\{[^{}]*\}", ";", body)
    return body


def parse_bitfields(body):
    pattern = (r"\w+\s+(\w+)\s*:\s*(\d+)\s*;"
               r"|HERMES_(?:FIRST|NEXT)_BITFIELD\(\s*\w+,\s*\w+,\s*\w+,\s*(\w+),\s*(\d+)\s*\)")
    return [(lower_first(a or c), int(b or d)) for a, b, c, d in re.findall(pattern, body)]


def is_function(statement, struct):
    """Tell a constructor or method from a field that uses a macro or an attribute."""
    match = re.match(r"((?:[\w:<>*&]+ )*)[*&]?(~?\w+|operator\W+)\(", statement)
    return bool(match) and not re.search(r"alignas|__attribute__", statement) and (
        bool(match.group(1).strip()) or match.group(2) == struct)


def require_fields(layout, names, what):
    """hbctool uses these fields by name."""
    missing = [name for name in names if name not in layout]
    require(not missing, "%s: %s has no %s" % (FORMAT, what, ", ".join(missing)))


def parse_struct(text, name, where):
    fields = {}
    for statement in remove_blocks(struct_body(strip_comments(text), name, where)).split(";"):
        statement = re.sub(r"^(?:(?:public|private) ?: ?)+", "", " ".join(statement.split()))
        if not statement or statement.startswith(("static ", "static_assert(", "friend ")):
            continue
        if "(" in statement and is_function(statement, name):
            continue
        match = re.match(r"(\w+) (\w+)(?:\[(\w+)\])?$", statement)
        require(match and match.group(1) in UINT_BITS, "%s: cannot parse field '%s' in %s" % (where, statement, name))
        ctype, field, size = match.groups()
        require(size is None or size in ARRAY_SIZES or size.isdigit(), "%s: unknown array size %s" % (where, size))
        count = ARRAY_SIZES.get(size) or int(size or 1)
        fields[field] = ["uint", UINT_BITS[ctype], count]
    require(fields, "%s: struct %s has no fields" % (where, name))
    return fields


def check_constants(text, version):
    """Stop when a rule built into the shared parser no longer holds."""
    for directive in re.findall(r"(?m)^[ \t]*#[ \t]*((?:if|ifdef|ifndef|elif|else)\b[^\n]*)", text)[1:]:
        raise FormatError("%s: unknown condition %s" % (FORMAT, directive))
    # Versions before 61 used the same alignment without naming it.
    require(version < 61 or "BYTECODE_ALIGNMENT = alignof(uint32_t);" in text, "%s: alignment changed" % FORMAT)
    require("sizeof(BytecodeOptions) == 1" in text, "%s: BytecodeOptions changed size" % FORMAT)
    options = re.search(r"\b(?:struct|union) BytecodeOptions\s*\{(.*?)\n\};", text, re.S)
    require(options and parse_bitfields(options.group(1))[:2] == [
        ("staticBuiltins", 1), ("cjsModulesStaticallyResolved", 1)], "%s: BytecodeOptions changed" % FORMAT)


def check_flags_is_the_only_extra_field(text, name):
    body = re.sub(r"#(?:[^\n]*\\\n)*[^\n]*|FUNC_HEADER_FIELDS\([^)]*\)", "", struct_body(text, name, FORMAT))
    fields = [" ".join(s.split()) for s in remove_blocks(body).split(";")]
    fields = [s for s in fields if s and "(" not in s and not s.startswith("static ") and s != "store_type name : bits"]
    require(fields == ["FunctionHeaderFlag flags"], "%s: %s has unknown fields %s" % (FORMAT, name, fields))
    body = struct_body(text, name, FORMAT)
    require(0 <= body.find("FUNC_HEADER_FIELDS(") < body.find("FunctionHeaderFlag flags"),
            "%s: the flags of %s are not last" % (FORMAT, name))


def parse_function_headers(text):
    for name in ("FunctionHeader", "SmallFuncHeader"):
        check_flags_is_the_only_extra_field(text, name)
    macro = re.search(r"#define FUNC_HEADER_FIELDS\([^)]*\)(?:[^\n]*\\\n)*[^\n]*", text)
    require(macro, "%s: FUNC_HEADER_FIELDS not found" % FORMAT)
    body = macro.group().split(")", 1)[1]
    small, large = {}, {}
    for kind, args in re.findall(r"\b([A-Z])\(([^)]*)\)", body):
        args = [a.strip() for a in args.split(",")]
        ctype, name = (args[0], args[2]) if kind == "V" else (args[-3], args[-2])
        require(ctype in UINT_BITS, "%s: unknown function header type %s" % (FORMAT, ctype))
        small[lower_first(name)] = ["bit", int(args[-1]), 1]
        large[lower_first(name)] = ["uint", UINT_BITS[ctype], 1]
    small["flags"] = large["flags"] = list(BYTES)
    require_fields(small, ("offset", "paramCount", "bytecodeSizeInBytes", "functionName", "frameSize"), "function header")
    require(sum(f[1] for f in small.values()) % 32 == 0, "%s: small function header is not packed" % FORMAT)

    flags = re.search(r"\b(?:struct|union) FunctionHeaderFlag\s*\{(.*?)\n\};", text, re.S)
    require(flags, "%s: FunctionHeaderFlag not found" % FORMAT)
    bit = 0
    for name, width in parse_bitfields(flags.group(1)):
        if name == "overflowed":
            break
        bit += width
    require(bit == 5, "%s: the overflowed flag moved to bit %d" % (FORMAT, bit))

    offset = re.search(r"return \(?(?:get)?(\w+?)(?:\(\))? << (\d+)\) \| (?:get)?offset", text, re.I)
    require(offset, "%s: large function header offset not found" % FORMAT)
    high = lower_first(offset.group(1))
    require(high in small, "%s: unknown large header field %s" % (FORMAT, high))
    shift = int(offset.group(2))
    require("largeHeaderOffset & 0x%x;" % ((1 << shift) - 1) in text.replace(")", ""),
            "%s: large function header offset encoding changed" % FORMAT)
    return small, large, {"high": high, "shift": shift}


def parse_field_types(text):
    """Return {section: C++ element type} from struct BytecodeFileFields."""
    body = struct_body(text, "BytecodeFileFields", FORMAT)
    fields = {name: " ".join(ctype.split()) for ctype, name in re.findall(
        r"\n  Array<((?:[^<>]|<[^<>]*>)*)>\s+(\w+)\s*(?:\{\})?;", body)}
    for name, ctype in fields.items():
        require(ctype in FIELD_TYPES.get(name, ()), "%s: unknown section type %s %s" % (FORMAT, ctype, name))
    return fields


def parse_sections(text, version, entries):
    if version == 51:
        order = V51_SECTIONS
    else:
        order = [(name, True) for name in re.findall(r"visitor\.visit(\w+)\(\);", text)]
        require(len(order) == len(re.findall(r"\bvisitor\s*\.", text)), "%s: cannot read the section order" % FORMAT)
        require(order and order.pop(0)[0] == "FunctionHeaders", "%s: function headers are not first" % FORMAT)
    fields = parse_field_types(text)
    sections = []
    for upstream, align in order:
        require(upstream in SECTIONS, "%s: unknown section %s" % (FORMAT, upstream))
        # v74 used both names in releases. hbctool has always written this one.
        if version == 74 and upstream == "IdentifierTranslations":
            upstream = "IdentifierHashes"
        name, count, entry = SECTIONS[upstream]
        if isinstance(entry, str):
            require(entry in entries, "%s: layout of %s not found" % (FORMAT, entry))
            entry = entries[entry]
        section = {"name": name, "count": count, "entry": entry, "align": align}
        if name == "cjsModuleTable" and fields.get("cjsModuleTableStatic") == "uint32_t":
            section["staticEntry"] = WORD
        sections.append(section)
    # v51 leaves its module table in the raw bytes, and v74 renames one section.
    known = {section["name"] for section in sections} | {"functionHeaders", "cjsModuleTableStatic"}
    known |= {"cjsModuleTable"} if version == 51 else {"identifierTranslations"} if version == 74 else set()
    unread = {section["name"] for section in sections} - set(fields) - ({"identifierHashes"} if version == 74 else set())
    require(not unread, "%s: sections without a type: %s" % (FORMAT, sorted(unread)))
    require(set(fields) <= known, "%s: sections without a position: %s" % (FORMAT, sorted(set(fields) - known)))
    return sections


def parse_entries(sources, string_entry):
    """Read the struct layouts used by table sections."""
    entries = {"SmallStringTableEntry": string_entry}
    for path, text in sources.items():
        for name in ("OverflowStringTableEntry", "ShapeTableEntry", "BigIntTableEntry", "RegExpTableEntry"):
            if re.search(r"\bstruct %s\s*\{" % name, text):
                entries[name] = parse_struct(text, name, path)
        if path.endswith("StringKind.h"):
            fields = parse_struct(text, "Entry", path)
            require(list(fields.values()) == [WORD], "%s: string kind entry changed" % path)
            entries["StringKind"] = WORD
    return entries


def build_definition(version, sources):
    """Build a definition from {file name: text}, plus "ref" and "commit"."""
    files = {path: text for path, text in sources.items() if path.endswith((".h", ".def"))}
    for path in FORMAT_FILES[1:]:
        require(path in files, "%s is missing" % path)
    text = strip_comments(files[FORMAT_FILES[1]])
    check_constants(text, version)
    header = parse_struct(text, "BytecodeFileHeader", FORMAT)
    header = {"option" if name == "options" else name: field for name, field in header.items()}
    small, large, large_offset = parse_function_headers(text)
    string_entry = {name: ["bit", bits, 1]
                    for name, bits in parse_bitfields(struct_body(text, "SmallStringTableEntry", FORMAT))}
    require(sum(f[1] for f in string_entry.values()) == 32, "%s: string entry is not 32 bits" % FORMAT)
    require("INVALID_LENGTH = (1 << 8) - 1" in text, "%s: INVALID_LENGTH changed" % FORMAT)
    require_fields(header, ("sourceHash", "functionCount", "stringCount", "option"), "file header")
    require(list(header.items())[:2] == [("magic", ["uint", 64, 1]), ("version", ["uint", 32, 1])],
            "%s: the file header does not start with magic and version" % FORMAT)
    require(sum(bits * count for _, bits, count in header.values()) % 256 == 0, "%s: file header is not padded" % FORMAT)
    require_fields(string_entry, ("isUTF16", "offset", "length"), "string entry")
    entries = parse_entries(files, string_entry)
    require_fields(entries.get("OverflowStringTableEntry", {}), ("offset", "length"), "overflow string entry")
    sections = parse_sections(text, version, entries)
    for section in sections:
        require(section["count"] in header, "%s: header has no %s" % (FORMAT, section["count"]))
    return {
        "version": version,
        "source": {"ref": sources["ref"], "commit": sources["commit"]},
        "tested": False,
        "header": header,
        "smallFuncHeader": small,
        "funcHeader": large,
        "largeHeaderOffset": large_offset,
        "stringEntry": string_entry,
        "sections": sections,
        "opcodes": parse_opcodes(files[FORMAT_FILES[2]]),
    }


# Hermes history

def git(repo, *args, **kwargs):
    # Bytes, because text mode on Windows would send git \\r\\n line endings.
    result = subprocess.run(["git", "-C", repo] + list(args), check=True, stdout=subprocess.PIPE,
                            input=kwargs.get("input", "").encode())
    return result.stdout.decode("utf-8")


def list_revisions(repo):
    """Return (ref, commit) pairs, best source first: newest tags, then branch history."""
    tags = [line.split() for line in git(
        repo, "for-each-ref", "refs/tags", "--sort=-creatordate",
        "--format=%(refname:short) %(if)%(*objectname)%(then)%(*objectname)%(else)%(objectname)%(end)").splitlines()]
    dates = dict(line.split() for line in git(
        repo, "log", "--no-walk", "--format=%H %ct", "--stdin", input="\n".join(c for _, c in tags)).splitlines())
    tags = [tag for tag in tags if tag[1] in dates]  # a tag can point at something other than a commit
    tags.sort(key=lambda tag: int(dates[tag[1]]), reverse=True)
    revisions = [tuple(tag) for tag in tags]
    default = git(repo, "symbolic-ref", "--short", "HEAD").strip()
    branches = git(repo, "for-each-ref", "refs/heads", "--format=%(refname:short)").split()
    for branch in [name for name in dict.fromkeys(("main", default)) if name in branches]:
        commits = git(repo, "log", "--first-parent", "--format=%H", branch, "--", *FORMAT_FILES)
        revisions += [(branch, commit) for commit in commits.split()]
    return revisions


def read_history(repo):
    """Clone Hermes and return ({version: sources}, [revisions without a version]).

    Each version uses its best revision, following the order of list_revisions.
    """
    subprocess.run(["git", "clone", "--quiet", "--bare", "--filter=blob:none", HERMES_URL, repo], check=True)
    revisions = list_revisions(repo)

    def list_files(revision):
        lines = git(repo, "ls-tree", revision[1], *(FORMAT_FILES + ENTRY_FILES)).splitlines()
        return {line.split("\t")[1]: line.split()[2] for line in lines}

    with ThreadPoolExecutor(4) as pool:
        trees = list(pool.map(list_files, revisions))
    # One batch download. Git would otherwise fetch each file separately.
    blobs = sorted({blob for tree in trees for blob in tree.values()})
    git(repo, "-c", "fetch.negotiationAlgorithm=noop", "fetch", "--quiet", "--no-tags", "--filter=blob:none",
        "--stdin", "origin", input="\n".join(blobs) + "\n")
    texts = {blob: git(repo, "cat-file", "blob", blob) for blob in blobs}

    history, unreadable = {}, []
    for (ref, commit), tree in zip(revisions, trees):
        sources = {path: texts[blob] for path, blob in tree.items()}
        declared = re.search(r"BYTECODE_VERSION\s*=\s*(\d+)",
                             sources.get(FORMAT_FILES[0], "") + sources.get(FORMAT_FILES[1], ""))
        if declared:
            sources.update(ref=ref, commit=commit)
            history.setdefault(int(declared.group(1)), sources)
        else:
            unreadable.append("%s %s" % (ref, commit))
    return history, unreadable


# Output

def to_json(definition):
    """JSON with one line per field and opcode, so upstream changes diff cleanly."""
    lines = []
    for key, value in definition.items():
        if isinstance(value, dict) and key != "source":
            body = ",\n".join("    %s: %s" % (json.dumps(k), json.dumps(v)) for k, v in value.items())
            text = "{\n%s\n  }" % body
        elif isinstance(value, list):
            text = "[\n%s\n  ]" % ",\n".join("    " + json.dumps(v) for v in value)
        else:
            text = json.dumps(value)
        lines.append("  %s: %s" % (json.dumps(key), text))
    return "{\n%s\n}\n" % ",\n".join(lines)


def merge(old, new):
    """Keep the old definition when only its source would change."""
    def layout(definition):
        return json.dumps({k: v for k, v in definition.items() if k not in ("source", "tested")})
    return old if old and layout(old) == layout(new) else new


def main():
    try:
        tempfile.TemporaryFile(dir=DEFINITIONS).close()
    except OSError as error:
        print("[!] %s is not writable (%s). Install hbctool in a virtual environment and try again."
              % (DEFINITIONS, error), file=sys.stderr)
        return 1
    print("[*] Reading Hermes history from %s" % HERMES_URL)
    with tempfile.TemporaryDirectory() as folder:
        try:
            history, unreadable = read_history(os.path.join(folder, "hermes.git"))
        except (OSError, subprocess.CalledProcessError) as error:
            print("[!] Could not read Hermes history: %s" % error, file=sys.stderr)
            return 1
        finally:
            # Git makes its files read-only, which blocks cleanup on Windows with Python 3.7.
            for root, _, names in os.walk(folder):
                for name in names:
                    os.chmod(os.path.join(root, name), 0o600)
    for revision in unreadable:
        print("[!] No bytecode version found in %s" % revision, file=sys.stderr)
    failed = bool(unreadable)
    for version in sorted(history):
        path = os.path.join(DEFINITIONS, "%d.json" % version)
        old = None
        if os.path.exists(path):
            with open(path) as f:
                old = json.load(f)
        try:
            new = merge(old, build_definition(version, history[version]))
        except FormatError as error:
            failed = True
            print("[!] Version %d: %s" % (version, error), file=sys.stderr)
            continue
        if new != old:
            with open(path, "w") as f:
                f.write(to_json(new))
            print("[*] Version %d: %s" % (version, "updated" if old else "added"))
    print("[*] Done, %d versions read" % len(history))
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
