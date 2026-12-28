import contextlib
import io
import json
import os
import shutil
import struct
import tempfile
import unittest
from unittest import mock

import hbctool
from hbctool import hasm, hbc as hbcl
from hbctool.hbc import HBCError
from hbctool.hbc.definition import load_definition
from hbctool.util import BitWriter, write


def make_bundle(version, functions, modules=0, module_size=0):
    """Build a minimal bundle holding only functions, given as byte lists."""
    definition = load_definition(version)
    count = len(functions)
    header = {k: 0 if n == 1 else [0] * n for k, (_, _, n) in definition["header"].items()}
    header.update(magic=hbcl.MAGIC, version=version, functionCount=count, stringCount=1,
                  cjsModuleCount=modules, option=2 if modules else 0)
    start = sum(b * n for _, b, n in definition["header"].values()) // 8
    start += count * sum(b for _, b, _ in definition["smallFuncHeader"].values()) // 8 + 4
    start += modules * module_size
    out = io.BytesIO()
    f = BitWriter(out)
    for key, layout in definition["header"].items():
        write(f, header[key], layout)
    for code in functions:
        fields = dict.fromkeys(definition["smallFuncHeader"], 0)
        fields.update(offset=start, bytecodeSizeInBytes=len(code))
        start += len(code)
        for key, layout in definition["smallFuncHeader"].items():
            write(f, fields[key], layout)
    f.writeall([0] * 4)  # one empty string
    f.writeall([1] * modules * module_size)
    for code in functions:
        f.writeall(code)
    return out.getvalue()


class TestErrors(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.bundle = os.path.join(self.tmp, "in.hbc")
        self.hasm = os.path.join(self.tmp, "hasm")

    def write(self, data):
        with open(self.bundle, "wb") as f:
            f.write(data)

    def cli(self, *args):
        err = io.StringIO()
        code = 0
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            try:
                hbctool.main(list(args))
            except SystemExit as e:
                code = e.code
        return code, err.getvalue()

    def test_unknown_version_names_the_generator(self):
        self.write(struct.pack("<QI", hbcl.MAGIC, 12345) + bytes(120))
        code, err = self.cli("disasm", self.bundle, self.hasm)
        self.assertEqual(code, 1)
        self.assertIn("12345", err)
        self.assertIn("python -m hbctool.update_definitions", err)

    def test_not_a_hermes_file(self):
        self.write(b"var a = 1;" * 20)
        code, err = self.cli("disasm", self.bundle, self.hasm)
        self.assertEqual(code, 1)
        self.assertIn("magic", err)

    def test_mismatched_bytecode_reports_function_and_leaves_no_folder(self):
        self.write(make_bundle(96, [[0], [255]]))
        code, err = self.cli("disasm", self.bundle, self.hasm)
        self.assertEqual(code, 1)
        self.assertIn("function 1", err)
        self.assertIn("development build", err)
        self.assertEqual(os.listdir(self.tmp), ["in.hbc"])

    def test_confirmed_overwrite_keeps_previous_output_on_failure(self):
        os.mkdir(self.hasm)
        open(os.path.join(self.hasm, "keep"), "w").close()
        self.write(make_bundle(96, [[255]]))
        with mock.patch("builtins.input", return_value="y"):
            code, _ = self.cli("disasm", self.bundle, self.hasm)
        self.assertEqual(code, 1)
        self.assertEqual(os.listdir(self.hasm), ["keep"])

    def test_bad_string_reference_names_the_function(self):
        opcode = list(load_definition(96)["opcodes"]).index("LoadConstString")
        self.write(make_bundle(96, [[0], [opcode, 0, 99, 0]]))
        code, err = self.cli("disasm", self.bundle, self.hasm)
        self.assertEqual(code, 1)
        self.assertIn("function 1", err)

    def edit(self, version, functions, old, new):
        self.write(make_bundle(version, functions))
        shutil.rmtree(self.hasm, ignore_errors=True)
        self.assertEqual(self.cli("disasm", self.bundle, self.hasm)[0], 0)
        path = os.path.join(self.hasm, "instruction.hasm")
        with open(path) as f:
            text = f.read()
        self.assertIn(old, text)
        with open(path, "w") as f:
            f.write(text.replace(old, new))
        return self.cli("asm", self.hasm, os.path.join(self.tmp, "out.hbc"))

    def test_values_that_do_not_fit_are_rejected(self):
        ret = list(load_definition(96)["opcodes"]).index("Ret")
        for old, new in (("Reg8:3", "Reg8:300"), ("(0 params", "(200 params"), ("0 registers", "300 registers")):
            with self.subTest(new=new):
                code, err = self.edit(96, [[ret, 3]], old, new)
                self.assertEqual(code, 1)
                self.assertIn("fit", err)

    def test_incomplete_folder(self):
        code, err = self.edit(96, [[0]], "Function<>0", "Gone")
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", err)

    def test_one_word_static_module_table(self):
        for version, size in ((76, 4), (77, 8)):
            with self.subTest(version=version):
                ret = list(load_definition(version)["opcodes"]).index("Ret")
                data = make_bundle(version, [[ret, 0]], modules=3, module_size=size)
                hbc = hbcl.load(io.BytesIO(data))
                self.assertEqual(hbc.getFunction(0)[4][0][0], "Ret")
                out = io.BytesIO()
                hbcl.dump(hbc, out)
                self.assertEqual(out.getvalue(), data)

    def test_literal_helpers_stop_at_v97(self):
        hbc = hbcl.load(io.BytesIO(make_bundle(98, [[0]])))
        for helper in (hbc.getArray, hbc.getObjKey, hbc.getObjValue):
            with self.assertRaises(HBCError):
                helper(0)

    def test_failed_disassembly_keeps_previous_output(self):
        os.mkdir(self.hasm)
        open(os.path.join(self.hasm, "keep"), "w").close()
        bad = hbcl.load(io.BytesIO(make_bundle(96, [[255]])))
        with self.assertRaises(HBCError):
            hasm.dump(bad, self.hasm, force=True)
        self.assertEqual(os.listdir(self.hasm), ["keep"])

    def test_truncated_file(self):
        self.write(make_bundle(96, [[0]])[:60])
        code, err = self.cli("disasm", self.bundle, self.hasm)
        self.assertEqual(code, 1)
        self.assertIn("ends", err)

    def test_empty_function_round_trip(self):
        for version in (96, 98, 99):
            with self.subTest(version=version):
                data = make_bundle(version, [[0], [], [0]])
                hasm.dump(hbcl.load(io.BytesIO(data)), self.hasm, force=True)
                out = io.BytesIO()
                hbcl.dump(hasm.load(self.hasm), out)
                self.assertEqual(out.getvalue(), data)

    def test_nan_sign_survives(self):
        opcode = list(load_definition(96)["opcodes"]).index("LoadConstDouble")
        for sign in (0x7f, 0xff):
            with self.subTest(sign=sign):
                data = make_bundle(96, [[opcode, 0, 0, 0, 0, 0, 0, 0, 0xf8, sign]])
                hasm.dump(hbcl.load(io.BytesIO(data)), self.hasm, force=True)
                out = io.BytesIO()
                hbcl.dump(hasm.load(self.hasm), out)
                self.assertEqual(out.getvalue(), data)

    def edit_metadata(self, change, version=96):
        ret = list(load_definition(version)["opcodes"]).index("Ret")
        self.write(make_bundle(version, [[ret, 0]]))
        shutil.rmtree(self.hasm, ignore_errors=True)
        self.assertEqual(self.cli("disasm", self.bundle, self.hasm)[0], 0)
        path = os.path.join(self.hasm, "metadata.json")
        with open(path) as f:
            obj = json.load(f)
        change(obj)
        with open(path, "w") as f:
            json.dump(obj, f)
        output = os.path.join(self.tmp, "out.hbc")
        code, err = self.cli("asm", self.hasm, output)
        self.assertEqual(code, 1)
        self.assertFalse(os.path.exists(output))
        return err

    def test_damaged_metadata_is_rejected(self):
        changes = {
            "short byte array": lambda o: o["header"]["sourceHash"].pop(),
            "short table": lambda o: o["stringTableEntries"].clear(),
            "missing function header": lambda o: o["functionHeaders"].clear(),
            "missing section": lambda o: o.pop("arrayBuffer"),
            "version is a path": lambda o: o["header"].update(version="../definitions/96"),
            "large header outside the file": lambda o: o["functionHeaders"][0].update(
                small=dict(o["functionHeaders"][0], offset=0, infoOffset=1 << 20)),
        }
        for name, change in changes.items():
            with self.subTest(change=name):
                self.edit_metadata(change)

    def test_unreadable_operands_are_reported(self):
        ret = list(load_definition(96)["opcodes"]).index("Ret")
        for new in ("Reg8:1.5", "Reg8", "Reg8:x"):
            with self.subTest(new=new):
                code, err = self.edit(96, [[ret, 3]], "Reg8:3", new)
                self.assertEqual(code, 1)
                self.assertIn("function 0", err)

    def test_symbols_are_rejected_when_not_stored(self):
        code, err = self.edit(99, [[0]], "0 symbols", "9 symbols")
        self.assertEqual(code, 1)
        self.assertIn("symbols", err)

    def test_function_name_cannot_forge_a_function(self):
        ret = list(load_definition(96)["opcodes"]).index("Ret")
        for name in ("a>1(1 params, 1 registers, 0 symbols):\n\tRet \tReg8:9\nEndFunction\n\nFunction<b",
                     "a>1(1 params, 1 registers, 0 symbols):", "line\nbreak", "line\rbreak"):
            with self.subTest(name=name):
                hbc = hbcl.load(io.BytesIO(make_bundle(96, [[ret, 3], [ret, 4]])))
                before = io.BytesIO()
                hbcl.dump(hbc, before)
                with mock.patch.object(hbc, "getString", return_value=(name, (0, 0, 0))):
                    hasm.dump(hbc, self.hasm, force=True)
                with open(os.path.join(self.hasm, "string.json"), "w") as f:
                    f.write("[]")
                after = io.BytesIO()
                hbcl.dump(hasm.load(self.hasm), after)
                self.assertEqual(after.getvalue(), before.getvalue())

    def test_shared_bytecode_edit_reaches_both_functions(self):
        ret = list(load_definition(96)["opcodes"]).index("Ret")
        hbc = hbcl.load(io.BytesIO(make_bundle(96, [[ret, 3, ret, 3], [ret, 4]])))
        headers = hbc.getObj()["functionHeaders"]
        headers[1].update(offset=headers[0]["offset"], bytecodeSizeInBytes=4)
        hasm.dump(hbc, self.hasm)
        path = os.path.join(self.hasm, "instruction.hasm")
        with open(path) as f:
            text = f.read()
        line = "\tRet                 \tReg8:3\n"
        self.assertEqual(text.count(line), 4)
        # Shorten and change only the first function
        with open(path, "w") as f:
            f.write(text.replace(line + line, line.replace("3", "7"), 1))
        with contextlib.redirect_stderr(io.StringIO()) as err:
            again = hasm.load(self.hasm)
        self.assertEqual([again.getFunction(i)[4] for i in (0, 1)], [[("Ret", [("Reg8", False, 7)])]] * 2)
        self.assertIn("1 other function", err.getvalue())
        # Different edits cannot both survive
        with open(path, "w") as f:
            f.write(text.replace(line, line.replace("3", "7"), 1)[::-1].replace(line[::-1], line.replace("3", "8")[::-1], 1)[::-1])
        with self.assertRaisesRegex(HBCError, "shares its bytecode"):
            hasm.load(self.hasm)

    def test_output_that_cannot_be_replaced_is_refused(self):
        self.write(make_bundle(96, [[0]]))
        link = os.path.join(self.tmp, "link")
        os.mkdir(os.path.join(self.tmp, "target"))
        os.symlink(os.path.join(self.tmp, "target"), link)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(os.path.join(self.tmp, "target"))
        before = sorted(os.listdir(self.tmp))
        for path in (link, self.bundle, ".", ".."):
            with self.subTest(path=path), mock.patch("builtins.input", return_value="y"):
                self.assertEqual(self.cli("disasm", self.bundle, path)[0], 1)
                self.assertEqual(sorted(os.listdir(self.tmp)), before)

    def test_untested_version_warns(self):
        self.write(make_bundle(97, [[0]]))
        code, err = self.cli("disasm", self.bundle, self.hasm)
        self.assertEqual(code, 0)
        self.assertIn("not been tested", err)

    def test_folder_from_older_release_with_wrong_header(self):
        self.write(make_bundle(84, [[0]]))
        self.cli("disasm", self.bundle, self.hasm)
        path = os.path.join(self.hasm, "metadata.json")
        with open(path) as f:
            obj = json.load(f)
        del obj["header"]["functionSourceCount"]
        with open(path, "w") as f:
            json.dump(obj, f)
        output = os.path.join(self.tmp, "out.hbc")
        code, err = self.cli("asm", self.hasm, output)
        self.assertEqual(code, 1)
        self.assertIn("Disassemble the original bundle again", err)
        self.assertFalse(os.path.exists(output))


if __name__ == "__main__":
    unittest.main()
