"""Compare hbctool with the output of official Hermes compilers."""
import contextlib
import io
import json
import os
import re
import tempfile
import unittest

from hbctool import hasm, hbc as hbcl
from hbctool.hbc.definition import FOLDER, load_definition

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
VERSIONS = sorted(int(name) for name in os.listdir(FIXTURES) if name.isdigit())
FUNCTION = re.compile(r"^\w*\s?Function<(.*)>\((\d+) params, (\d+) registers", re.M)


def read_bundle(version):
    with open(os.path.join(FIXTURES, str(version), "sample.hbc"), "rb") as f:
        return f.read()


def read_dump(version):
    """Return [(name, params, registers, [opcode names])] from hermesc -dump-bytecode."""
    with open(os.path.join(FIXTURES, str(version), "sample.txt"), encoding="utf-8", errors="replace") as f:
        parts = FUNCTION.split(f.read())
    return [(name, int(params), int(registers), re.findall(r"^    ([A-Z]\w+)", body.split("\n\n")[0], re.M))
            for name, params, registers, body in zip(*[iter(parts[1:])] * 4)]


def dump(hbc):
    out = io.BytesIO()
    hbcl.dump(hbc, out)
    return out.getvalue()


class TestFixtures(unittest.TestCase):
    def test_load_then_dump_is_identical(self):
        for version in VERSIONS:
            with self.subTest(version=version):
                data = read_bundle(version)
                self.assertTrue(dump(hbcl.load(io.BytesIO(data))) == data)

    def test_disassemble_then_assemble_is_identical(self):
        for version in VERSIONS:
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp:
                data = read_bundle(version)
                path = os.path.join(tmp, "hasm")
                hasm.dump(hbcl.load(io.BytesIO(data)), path)
                self.assertTrue(dump(hasm.load(path)) == data)

    def test_functions_and_instructions_match_the_compiler(self):
        for version in VERSIONS:
            hbc = hbcl.load(io.BytesIO(read_bundle(version)))
            expected = read_dump(version)
            with self.subTest(version=version):
                self.assertGreater(len(expected), 12)
                self.assertEqual(hbc.getFunctionCount(), len(expected))
            for i, function in enumerate(expected):
                name, params, registers, _, insts, _ = hbc.getFunction(i)
                with self.subTest(version=version, function=name):
                    self.assertEqual((name, params, registers, [op for op, _ in insts]), function)

    def test_sample_covers_large_headers_and_long_strings(self):
        for version in VERSIONS:
            with self.subTest(version=version):
                obj = hbcl.load(io.BytesIO(read_bundle(version))).getObj()
                self.assertTrue(any("small" in header for header in obj["functionHeaders"]))
                self.assertTrue(obj["stringTableOverflowEntries"])

    def test_patched_string_and_instruction_survive(self):
        for version in VERSIONS:
            with self.subTest(version=version):
                hbc = hbcl.load(io.BytesIO(read_bundle(version)))
                ids = {hbc.getString(i)[0]: i for i in range(hbc.getStringCount())}
                hbc.setString(ids["ascii"], "patch")
                fid = [hbc.getFunction(i)[0] for i in range(hbc.getFunctionCount())].index("empty")
                function = list(hbc.getFunction(fid))
                function[4] = [("LoadConstNull", operands) if op == "LoadConstUndefined" else (op, operands)
                               for op, operands in function[4]]
                hbc.setFunction(fid, function)
                again = hbcl.load(io.BytesIO(dump(hbc)))
                self.assertEqual(again.getString(ids["ascii"])[0], "patch")
                self.assertEqual(again.getFunction(fid)[4][0][0], "LoadConstNull")

    def edit_on_disk(self, version, change):
        """Disassemble, let change(strings, code) edit the files, and assemble. Returns (bundle, warnings)."""
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "hasm")
            hasm.dump(hbcl.load(io.BytesIO(read_bundle(version))), path)
            with open(os.path.join(path, "string.json")) as f:
                strings = json.load(f)
            with open(os.path.join(path, "instruction.hasm")) as f:
                code = change(strings, f.read())
            with open(os.path.join(path, "string.json"), "w") as f:
                json.dump(strings, f)
            with open(os.path.join(path, "instruction.hasm"), "w") as f:
                f.write(code)
            with contextlib.redirect_stderr(io.StringIO()) as err:
                return hbcl.load(io.BytesIO(dump(hasm.load(path)))), err.getvalue()

    def test_every_string_edit_survives(self):
        for version in VERSIONS:
            original = hbcl.load(io.BytesIO(read_bundle(version)))
            strings = [original.getString(i) for i in range(original.getStringCount())]
            longest = max(range(len(strings)), key=lambda i: strings[i][1][2] * (not strings[i][1][0]))
            wide = next(i for i, s in enumerate(strings) if s[1][0] and s[1][2] > 2)
            self.assertGreater(len(strings[longest][0]), 255)
            for i, new in ((longest, "Z" + strings[longest][0][1:]), (longest, "short"), (wide, "410e")):
                with self.subTest(version=version, string=i, length=len(new)):
                    def change(values, code):
                        values[i]["value"] = new
                        return code
                    again, _ = self.edit_on_disk(version, change)
                    self.assertEqual(again.getString(i)[0], new)

    def test_invalid_string_edits_are_rejected(self):
        for version in (59, 99):
            original = hbcl.load(io.BytesIO(read_bundle(version)))
            strings = [original.getString(i) for i in range(original.getStringCount())]
            wide = next(i for i, s in enumerate(strings) if s[1][0] and s[1][2] > 2)
            ascii = next(i for i, s in enumerate(strings) if s[0] == "ascii")
            for i, new in ((wide, "410e41"), (wide, "zz"), (ascii, "\u0e44\u0e17"), (ascii, "longer")):
                with self.subTest(version=version, new=new):
                    def change(values, code):
                        values[i]["value"] = new
                        return code
                    with self.assertRaises((hbcl.HBCError, AssertionError)):
                        self.edit_on_disk(version, change)

    def test_every_function_edit_survives(self):
        """Shorten every function to one instruction and change its header, large headers included."""
        for version in VERSIONS:
            with self.subTest(version=version):
                again, _ = self.edit_on_disk(version, lambda _, code: re.sub(
                    r"\((\d+) params, (\d+) registers(.*)\n(?:.*\n)*?EndFunction",
                    lambda m: "(%d params, %d registers%s\n\tRet\tReg8:1\nEndFunction" % (
                        int(m.group(1)) + 1, int(m.group(2)) + 1, m.group(3)), code))
                for i, (name, params, registers, _) in enumerate(read_dump(version)):
                    self.assertEqual(again.getFunction(i)[:3], (name, params + 1, registers + 1))
                    self.assertEqual(again.getFunction(i)[4], [("Ret", [("Reg8", False, 1)])])

    def test_only_versions_with_fixtures_are_marked_tested(self):
        tested = [int(p.stem) for p in FOLDER.glob("*.json") if load_definition(p.stem)["tested"]]
        self.assertEqual(sorted(tested), VERSIONS)


if __name__ == "__main__":
    unittest.main()
