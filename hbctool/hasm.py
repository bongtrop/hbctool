from .util import *
import hbctool.hbc as hbcl
from hbctool.hbc import HBCError
import json
import math
import os
import shutil
import re
import sys

def write_func(f, func, i, hbc):
    functionName, paramCount, registerCount, symbolCount, insts, _ = func
    # A line break in a name could pass for code when the file is read back
    functionName = functionName.replace("\n", "\\n").replace("\r", "\\r")
    f.write(f"Function<{functionName}>{i}({paramCount} params, {registerCount} registers, {symbolCount} symbols):\n")
    for opcode, operands in insts:
        f.write(f"\t{opcode.ljust(20,' ')}\t")
        o = []
        ss = []
        for ii, v in enumerate(operands):
            t, is_str, val = v
            # Python prints every NaN as "nan", which would lose the sign bit
            if val != val and math.copysign(1, val) < 0:
                val = "-nan"
            o.append(f"{t}:{val}")

            if is_str:
                s, _ = hbc.getString(val)
                ss.append((ii, val, s))
                
        
        f.write(f"{', '.join(o)}\n")
        if len(ss) > 0:
            for ii, val, s in ss:
                f.write(f"\t; Oper[{ii}]: String({val}) {repr(s)}\n")

            f.write("\n")

    f.write("EndFunction\n\n")

def check_output(path):
    if os.path.islink(path) or os.path.isfile(path):
        raise HBCError(f"'{path}' is a file or a link. Choose a folder.")
    if os.path.join(os.getcwd(), "").startswith(os.path.join(os.path.realpath(path), "")):
        raise HBCError(f"'{path}' contains the current folder and would be replaced. Choose another folder.")

def dump(hbc, path, force=False):
    path = os.path.normpath(path)
    check_output(path)
    if os.path.exists(path) and not force:
        c = input(f"'{path}' exists. Do you want to remove it ? (y/n): ").lower().strip()
        if c[:1] != "y":
            exit(1337)
    
    # Finish a complete folder first, so a failure leaves nothing half written
    partial = f"{path}.{os.getpid()}.partial"
    os.makedirs(partial)
    try:
        _write_all(hbc, partial)
    except BaseException:
        shutil.rmtree(partial)
        raise
    shutil.rmtree(path, ignore_errors=True)
    os.rename(partial, path)

def _write_all(hbc, path):
    # Write all obj to metadata.json
    f = open(f"{path}/metadata.json", "w")
    json.dump(hbc.getObj(), f)
    f.close()
    
    stringCount = hbc.getStringCount()
    functionCount = hbc.getFunctionCount()

    ss = []
    for i in range(stringCount):
        try:
            val, header = hbc.getString(i)
        except (AssertionError, IndexError, UnicodeError) as error:
            raise HBCError(f"Cannot read string {i}: {error}. The file is damaged, or it does not match its version.")
        ss.append({
            "id": i,
            "isUTF16": header[0] == 1,
            "value": val
        })
    
    f = open(f"{path}/string.json", "w")
    json.dump(ss, f, indent=4)
    f.close()

    with open(f"{path}/instruction.hasm", "w") as f:
        for i in range(functionCount):
            try:
                write_func(f, hbc.getFunction(i), i, hbc)
            except (AssertionError, IndexError, UnicodeError) as error:
                raise hbc.mismatch(i, error)

def read_all_func(hasm, hbc):
    func_asms = hasm.split("EndFunction\n\n")[:-1]
    functionCount = hbc.getFunctionCount()

    rs = [None] * functionCount

    for func_asm in func_asms:
        # A name can look like a header, so the greedy match takes the last one on the line
        m = re.search(r"^Function<.*>([0-9]+)\(([0-9]+) params, ([0-9]+) registers,\s?([0-9]+) symbols\):", func_asm, re.M)
        assert m, f"Malicious function header: {func_asm[:200]}"

        fid = int(m.group(1))

        assert fid >= 0 and fid < functionCount, f"Malicious function ID: {fid} (must lower than {functionCount})"

        rs[fid] = (m, func_asm[m.end():])
    
    return rs


def read_func(func_asms, i):
    if not func_asms[i]:
        raise HBCError(f"instruction.hasm has no function {i}. Disassemble the original bundle again.")

    m, insts_asm = func_asms[i]
    functionName = m.group(1)
    paramCount = int(m.group(2))
    registerCount = int(m.group(3))
    symbolCount = int(m.group(4))

    inst_lines = insts_asm.split("\n")

    insts = []

    for inst_line in inst_lines:
        inst_line = inst_line.strip()

        if len(inst_line) == 0 or inst_line.startswith(";"):
            continue

        inst_words = inst_line.split()

        opcode = inst_words[0]

        operands = []
        for oper in inst_words[1:]:
            try:
                oper_t, val = oper.replace(",", "").split(":")
                val = float(val) if oper_t == 'Double' else int(val)
            except ValueError:
                raise HBCError(f"Cannot read '{oper}' in function {i}: {inst_line}")
            
            operands.append((oper_t, False, val))
        
        insts.append((opcode, operands))
    
    return functionName, paramCount, registerCount, symbolCount, insts, None


def warn_shared(kind, affected):
    if affected:
        ids = ", ".join(str(i) for i in affected[:10]) + (", ..." if len(affected) > 10 else "")
        print(f"[!] The edited {kind}s share storage with {len(affected)} other {kind}(s), which changed too: {ids}",
              file=sys.stderr)


def apply_strings(hbc, strings):
    """Write the edited strings only. Strings overlap, so an unchanged one could undo an edit."""
    before = [hbc.getString(i)[0] for i in range(hbc.getStringCount())]
    edits = {}
    for string in strings:
        i = string["id"]
        assert 0 <= i < len(before), f"Invalid string ID: {i}"
        if string["value"] != before[i]:
            edits[i] = string["value"]
    if not edits:
        return

    for i, value in edits.items():
        hbc.setString(i, value)

    affected = []
    for i, old in enumerate(before):
        value = hbc.getString(i)[0]
        if value != edits.get(i, old):
            if i in edits:
                raise HBCError(f"The edit of string {i} is lost, because another edited string shares its storage. "
                               "Make both edits agree.")
            affected.append(i)
    warn_shared("string", affected)


def apply_functions(hbc, func_asms):
    """Write the edited functions last. Identical functions share bytecode, so an unchanged one could undo an edit."""
    def code(i):
        return bytes(hbc.getFunction(i, disasm=False)[4])

    headers = hbc.getObj()["functionHeaders"]
    before = [code(i) for i in range(len(func_asms))]
    edits = {}
    for i in range(len(func_asms)):
        func = read_func(func_asms, i)
        new = bytes(hbc.assemble(i, func[4]))
        func = func[:4] + (new, None)
        if new == before[i]:
            hbc.setFunction(i, func, disasm=False)
        else:
            edits[i] = func
    if not edits:
        return

    for i, func in edits.items():
        hbc.setFunction(i, func, disasm=False)
    sizes = {(headers[i]["offset"], len(before[i])): len(func[4]) for i, func in edits.items()}
    for i, header in enumerate(headers):
        header["bytecodeSizeInBytes"] = sizes.get((header["offset"], len(before[i])), header["bytecodeSizeInBytes"])

    affected = []
    for i, old in enumerate(before):
        if i in edits:
            if code(i) != edits[i][4]:
                raise HBCError(f"The edit of function {i} is lost, because another edited function shares its bytecode. "
                               "Make the same edit in both.")
        elif code(i) != old:
            affected.append(i)
    warn_shared("function", affected)


def load(path):
    assert os.path.exists(path), f"{path} does not exists."
    assert os.path.exists(f"{path}/metadata.json"), f"metadata.json not found."
    assert os.path.exists(f"{path}/string.json"), f"string.json not found."
    assert os.path.exists(f"{path}/instruction.hasm"), f"instruction.hasm not found."

    try:
        return _read_all(path)
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise HBCError(f"Cannot read '{path}': {error!r}. One of its files has a missing or invalid value.")

def _read_all(path):
    f = open(f"{path}/metadata.json", "r")
    hbc = hbcl.loado(json.load(f))
    f.close()

    f = open(f"{path}/instruction.hasm", "r")
    hasm_content = f.read()
    f.close()

    f = open(f"{path}/string.json", "r")
    strings = json.load(f)
    f.close()

    apply_strings(hbc, strings)
    apply_functions(hbc, read_all_func(hasm_content, hbc))
    return hbc
