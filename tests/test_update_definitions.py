import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from hbctool import update_definitions as ud

OPCODES = """
#ifndef DEFINE_OPCODE_1
#define DEFINE_OPCODE_1(name, ...) DEFINE_OPCODE(name)
#endif
DEFINE_OPERAND_TYPE(Reg8, uint8_t)
/// DEFINE_OPCODE_1(Commented, Reg8)
DEFINE_OPCODE_0(Unreachable)
DEFINE_OPCODE_2(LoadConstString, Reg8, UInt16)
OPERAND_STRING_ID(LoadConstString, 2)
#define DEFINE_JUMP_2(name)                 \\
  DEFINE_OPCODE_2(name, Addr8, Reg8)        \\
  DEFINE_OPCODE_2(name##Long, Addr32, Reg8) \\
  DEFINE_JUMP_LONG_VARIANT(name, name##Long)
DEFINE_JUMP_2(JmpTrue)
#undef DEFINE_JUMP_2
"""

WASM = "#ifdef HERMES_RUN_WASM\nDEFINE_OPCODE_3(Add32, Reg8, Reg8, Reg8)\n#endif\n"


class TestOpcodes(unittest.TestCase):
    def test_order_jumps_and_string_operands(self):
        self.assertEqual(list(ud.parse_opcodes(OPCODES).items()), [
            ("Unreachable", []),
            ("LoadConstString", ["Reg8", "UInt16:S"]),
            ("JmpTrue", ["Addr8", "Reg8"]),
            ("JmpTrueLong", ["Addr32", "Reg8"]),
        ])

    def test_wasm_block_is_included_when_last(self):
        self.assertEqual(list(ud.parse_opcodes(OPCODES + WASM))[-1], "Add32")

    def assertStops(self, text, message):
        with self.assertRaisesRegex(ud.FormatError, message):
            ud.parse_opcodes(text)

    def test_stops_when_wasm_block_is_not_last(self):
        self.assertStops(OPCODES + WASM + "DEFINE_OPCODE_0(Late)\n", "Late")

    def test_stops_on_unknown_macro_with_line(self):
        self.assertStops("\nDEFINE_MAGIC(Foo)\n", r"BytecodeList.def:2: .*DEFINE_MAGIC")

    def test_stops_on_unknown_operand_type(self):
        self.assertStops("DEFINE_OPCODE_1(Foo, Reg16)\n", "Reg16")

    def test_stops_on_unknown_condition(self):
        self.assertStops("#ifdef HERMES_NEW\nDEFINE_OPCODE_0(Foo)\n#endif\n", "HERMES_NEW")

    def test_stops_on_feature_guard(self):
        self.assertStops("#ifndef HERMES_SMALL\nDEFINE_OPCODE_0(Foo)\n#endif\n", "HERMES_SMALL")

    def test_stops_on_operand_count_mismatch(self):
        self.assertStops("DEFINE_OPCODE_2(Foo, Reg8)\n", "Foo")

    def test_stops_on_changed_operand_width(self):
        self.assertStops("DEFINE_OPERAND_TYPE(Reg8, uint16_t)\n", "Reg8")


class TestStructs(unittest.TestCase):
    def test_plain_struct(self):
        text = "struct E {\n  uint32_t offset; // x\n  uint8_t kind;\n  E(int a) : offset(a) {}\n};"
        self.assertEqual(ud.parse_struct(text, "E", "f.h"),
                         {"offset": ["uint", 32, 1], "kind": ["uint", 8, 1]})

    def test_stops_on_unknown_field_type(self):
        with self.assertRaisesRegex(ud.FormatError, "Mystery"):
            ud.parse_struct("struct E { Mystery m; };", "E", "f.h")


HEADER = """
#ifndef GUARD
static constexpr size_t BYTECODE_ALIGNMENT = alignof(uint32_t);
struct BytecodeOptions {
  HERMES_FIRST_BITFIELD(uint8_t, flags, bool, StaticBuiltins, 1);
  HERMES_NEXT_BITFIELD(StaticBuiltins, flags, bool, CjsModulesStaticallyResolved, 1);
};
static_assert(sizeof(BytecodeOptions) == 1, "");
struct BytecodeFileHeader {
  uint64_t magic;
  uint32_t version;
  uint8_t sourceHash[SHA1_NUM_BYTES];
  uint32_t functionCount;
  uint32_t identifierCount;
  uint32_t stringCount;
  uint32_t cjsModuleCount;
  BytecodeOptions options;
  uint8_t padding[15];
  BytecodeFileHeader(uint32_t a) : magic(a) {}
  uint32_t size() const { return 1; }
};
struct OverflowStringTableEntry {
  uint32_t offset;
  uint32_t length;
};
struct SmallStringTableEntry {
  uint32_t isUTF16 : 1;
  uint32_t offset : 23;
  uint32_t length : 8;
  static constexpr uint32_t INVALID_LENGTH = (1 << 8) - 1;
};
union FunctionHeaderFlag {
  struct { uint8_t a : 5; bool overflowed : 1; };
  uint8_t flags;
};
#define FUNC_HEADER_FIELDS(V) \\
  V(uint32_t, uint32_t, offset, 24) \\
  V(uint32_t, uint32_t, paramCount, 8) \\
  V(uint32_t, uint32_t, bytecodeSizeInBytes, 16) \\
  V(uint32_t, uint32_t, frameSize, 8) \\
  V(uint32_t, uint32_t, functionName, 32)
struct FunctionHeader {
  FUNC_HEADER_FIELDS(DECLARE_FIELD)
  FunctionHeaderFlag flags;
};
struct SmallFuncHeader {
  FUNC_HEADER_FIELDS(DECLARE_BITFIELD)
  FunctionHeaderFlag flags;
  void set(uint32_t largeHeaderOffset) { offset = largeHeaderOffset & 0xffff; }
  uint32_t get() const { return (functionName << 16) | offset; }
};
void visit() {
  visitor.visitFunctionHeaders();
  visitor.visitIdentifierHashes();
  visitor.visitCJSModuleTable();
}
struct BytecodeFileFields {
  Array<hbc::SmallFuncHeader> functionHeaders;
  Array<uint32_t> identifierHashes{};
  Array<std::pair<uint32_t, uint32_t>> cjsModuleTable;
  Array<std::pair<uint32_t, uint32_t>> cjsModuleTableStatic;
};
#endif
"""


class TestLayoutChecks(unittest.TestCase):
    def build(self, text):
        files = dict(zip(ud.FORMAT_FILES, ("", text, "DEFINE_OPCODE_0(A)\n")))
        return ud.build_definition(101, dict(files, ref="r", commit="c"))

    def test_accepts_the_known_layout(self):
        d = self.build(HEADER)
        self.assertEqual([s["name"] for s in d["sections"]], ["identifierHashes", "cjsModuleTable"])
        self.assertEqual(d["largeHeaderOffset"], {"high": "functionName", "shift": 16})
        self.assertNotIn("staticEntry", d["sections"][1])

    def test_one_word_static_module_entries(self):
        d = self.build(HEADER.replace("uint32_t>> cjsModuleTableStatic", "X").replace(
            "Array<std::pair<uint32_t, X;", "Array<uint32_t> cjsModuleTableStatic;"))
        self.assertEqual(d["sections"][1]["staticEntry"], ["uint", 32, 1])

    def test_stops_on_layout_changes(self):
        changes = {
            "unknown section": ("visitor.visitCJS", "visitor.visitTeapotTable();\n  visitor.visitCJS"),
            "section call written differently": ("visitIdentifierHashes()", "visitIdentifierHashes ()"),
            "section declared but not visited": ("  visitor.visitIdentifierHashes();\n", ""),
            "section entry type": ("Array<uint32_t> identifierHashes", "Array<uint64_t> identifierHashes"),
            "pair becomes triple": ("uint32_t>> cjsModuleTable;", "uint32_t, uint32_t>> cjsModuleTable;"),
            "static entry type": ("uint32_t>> cjsModuleTableStatic", "uint8_t>> cjsModuleTableStatic"),
            "condition": ("  visitor.visitCJS", "#ifdef FOO\n  visitor.visitCJS"),
            "alignment": ("alignof(uint32_t)", "alignof(uint64_t)"),
            "options size": ("sizeof(BytecodeOptions) == 1", "sizeof(BytecodeOptions) == 2"),
            "static module bit": ("bool, StaticBuiltins, 1", "bool, StaticBuiltins, 2"),
            "offset mask": ("0xffff;", "0x1ffff;"),
            "extra large header field": ("  FunctionHeaderFlag flags;\n};\nstruct Small",
                                         "  uint32_t extra;\n  FunctionHeaderFlag flags;\n};\nstruct Small"),
            "unknown array size": ("padding[15]", "padding[PAD]"),
            "header size": ("padding[15]", "padding[16]"),
            "field with an attribute": ("  BytecodeOptions options;", "  alignas(4) uint32_t extra;\n  BytecodeOptions options;"),
            "field with a trailing attribute": ("  BytecodeOptions options;", "  uint32_t extra alignas(4);\n  BytecodeOptions options;"),
            "field from a macro": ("  BytecodeOptions options;", "  HERMES_FIELD(uint32_t, extra);\n  BytecodeOptions options;"),
            "flags come first": ("  FUNC_HEADER_FIELDS(DECLARE_FIELD)\n  FunctionHeaderFlag flags;",
                                 "  FunctionHeaderFlag flags;\n  FUNC_HEADER_FIELDS(DECLARE_FIELD)"),
            "section container": ("Array<uint32_t> identifierHashes", "Span<uint32_t> identifierHashes"),
            "renamed function field": ("frameSize", "registerCount"),
            "renamed header field": ("uint32_t functionCount", "uint32_t numFunctions"),
            "renamed string field": ("uint32_t length : 8", "uint32_t size : 8"),
            "renamed overflow string field": ("uint32_t length;", "uint32_t size;"),
        }
        for name, (old, new) in changes.items():
            with self.subTest(change=name):
                self.assertEqual(HEADER.count(old), 1)
                with self.assertRaises(ud.FormatError):
                    self.build(HEADER.replace(old, new))

    def test_stops_on_missing_file(self):
        with self.assertRaisesRegex(ud.FormatError, "BytecodeList.def"):
            ud.build_definition(101, {ud.FORMAT_FILES[1]: HEADER, "ref": "r", "commit": "c"})


class TestShippedDefinitions(unittest.TestCase):
    def load(self, version):
        with open(os.path.join(ud.DEFINITIONS, "%d.json" % version)) as f:
            return json.load(f)

    def test_every_version_is_present(self):
        names = {int(n[:-5]) for n in os.listdir(ud.DEFINITIONS) if n.endswith(".json")}
        self.assertTrue({51}.union(range(58, 101)) <= names)

    def test_structure(self):
        for name in os.listdir(ud.DEFINITIONS):
            d = self.load(int(name[:-5]))
            with self.subTest(version=d["version"]):
                self.assertEqual("%d.json" % d["version"], name)
                size = sum(b * n for _, b, n in d["header"].values())
                self.assertEqual(size % 32, 0)
                self.assertEqual(sum(b for _, b, _ in d["smallFuncHeader"].values()) % 32, 0)
                self.assertEqual(sum(b for _, b, _ in d["stringEntry"].values()), 32)
                self.assertLessEqual(len(d["opcodes"]), 256)
                for section in d["sections"]:
                    self.assertIn(section["count"], d["header"])
                self.assertIn(d["largeHeaderOffset"]["high"], d["smallFuncHeader"])

    def test_v84_has_no_inc_or_dec(self):
        ops = self.load(84)["opcodes"]
        self.assertNotIn("Inc", ops)
        self.assertNotIn("Dec", ops)
        self.assertIn("Inc", self.load(85)["opcodes"])

    def test_static_module_entries_changed_size_in_v77(self):
        for version in range(58, 101):
            section = [s for s in self.load(version)["sections"] if s["name"] == "cjsModuleTable"][0]
            self.assertEqual("staticEntry" in section, version < 77, version)

    def test_v84_and_later_read_function_source_count(self):
        self.assertNotIn("functionSourceCount", self.load(83)["header"])
        self.assertIn("functionSourceCount", self.load(84)["header"])


class TestRevisions(unittest.TestCase):
    def git(self, *args):
        subprocess.run(["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@example.com"] + list(args),
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_missing_main_branch_and_tag_on_a_tree(self):
        with tempfile.TemporaryDirectory() as self.repo:
            self.git("init", "-q")
            self.git("symbolic-ref", "HEAD", "refs/heads/static_h")
            path = os.path.join(self.repo, *ud.FORMAT_FILES[0].split("/"))
            os.makedirs(os.path.dirname(path))
            open(path, "w").close()
            self.git("add", ".")
            self.git("commit", "-q", "-m", "x")
            self.git("tag", "v1")
            self.git("tag", "tree", "HEAD^{tree}")
            self.assertEqual([ref for ref, _ in ud.list_revisions(self.repo)], ["v1", "static_h"])


class TestWriting(unittest.TestCase):
    def definition(self, commit, ops):
        return {"version": 7, "source": {"ref": "r", "commit": commit}, "tested": False, "opcodes": ops}

    def test_unchanged_format_keeps_source_and_tested(self):
        old = dict(self.definition("aaa", {"A": []}), tested=True)
        self.assertEqual(ud.merge(old, self.definition("bbb", {"A": []})), old)

    def test_reordered_opcodes_count_as_a_change(self):
        old = dict(self.definition("aaa", {"A": [], "B": []}), tested=True)
        new = self.definition("bbb", {"B": [], "A": []})
        self.assertEqual(ud.merge(old, new), new)
        self.assertFalse(ud.merge(old, new)["tested"])

    def run_main(self, folder, build, unreadable=()):
        out = io.StringIO()
        with mock.patch.object(ud, "DEFINITIONS", folder), \
                mock.patch.object(ud, "read_history", return_value=({7: {}, 8: {}}, unreadable)), \
                mock.patch.object(ud, "build_definition", side_effect=build), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            return ud.main(), out.getvalue()

    def test_one_bad_version_does_not_block_the_others(self):
        def build(version, sources):
            if version == 8:
                raise ud.FormatError("new section")
            return self.definition("aaa", {"A": []})
        with tempfile.TemporaryDirectory() as folder:
            code, out = self.run_main(folder, build)
            self.assertEqual(code, 1)
            self.assertEqual(os.listdir(folder), ["7.json"])
            self.assertIn("8: new section", out)

    def test_revision_without_a_version_is_reported(self):
        with tempfile.TemporaryDirectory() as folder:
            code, out = self.run_main(folder, lambda v, _: self.definition("a", {"A": []}), ["static_h abc"])
            self.assertEqual(code, 1)
            self.assertIn("static_h abc", out)

    def test_read_only_folder_is_reported_before_download(self):
        with mock.patch.object(ud.tempfile, "TemporaryFile", side_effect=PermissionError("denied")), \
                mock.patch.object(ud, "read_history") as history, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(ud.main(), 1)
        history.assert_not_called()
        self.assertIn("not writable", err.getvalue())


if __name__ == "__main__":
    unittest.main()
