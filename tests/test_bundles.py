"""Real application bundles. Expected hashes come from hbctool 0.1.5 output."""
import hashlib
import io
import os
import re
import tempfile
import unittest

from hbctool import hasm, hbc as hbcl
from hbctool.hbc.definition import load_definition
from hbctool.hbc.translator import Translator

BUNDLES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bundles")


def read(*path):
    with open(os.path.join(*path), "rb") as f:
        return f.read()


class BundleTests:
    def setUp(self):
        self.folder = os.path.join(BUNDLES, str(self.version))
        self.data = read(self.folder, "index.android.bundle")
        self.hbc = hbcl.load(io.BytesIO(self.data))
        self.pretty = read(self.folder, "pretty.out").decode("utf-8", "surrogateescape")

    def dump(self, hbc):
        out = io.BytesIO()
        hbcl.dump(hbc, out)
        return out.getvalue()

    def test_load_then_dump_is_identical(self):
        self.assertTrue(self.dump(self.hbc) == self.data)

    def test_output_matches_previous_release_and_assembles_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "hasm")
            hasm.dump(self.hbc, path)
            hashes = {n: hashlib.sha256(read(path, n)).hexdigest() for n in self.hashes}
            self.assertEqual(hashes, self.hashes)
            self.assertTrue(self.dump(hasm.load(path)) == self.data)

    def test_functions_match_hbcdump(self):
        pattern = r"Function<(.*?)>[0-9]+\(([0-9]+) params, ([0-9]+) registers,\s?([0-9]+) symbols\):"
        expected = re.findall(pattern, self.pretty)
        self.assertEqual(self.hbc.getFunctionCount(), len(expected))
        for i, (name, params, registers, symbols) in enumerate(expected):
            self.assertEqual(self.hbc.getFunction(i, disasm=False)[:4],
                             (name, int(params), int(registers), int(symbols)))

    def test_function_offsets_match_objdump(self):
        path = os.path.join(self.folder, "objdump.out")
        if not os.path.exists(path):
            self.skipTest("hbcdump cannot write objdump output for this version")
        offsets = re.findall(r"([0-9a-f]+) \<_[0-9]+\>", read(path).decode())
        self.assertEqual([h["offset"] for h in self.hbc.getObj()["functionHeaders"]],
                         [int(offset, 16) for offset in offsets])

    def test_strings_match_hbcdump(self):
        expected = re.findall(r"[isp][0-9]+\[([UTFASCI16-]+), ([0-9]+)..([0-9-]+)\].*?:\s?(.*)", self.pretty)
        self.assertEqual(self.hbc.getStringCount(), len(expected))
        for i, (kind, start, end, _) in enumerate(expected):
            self.assertEqual(self.hbc.getString(i)[1],
                             (kind == "UTF-16", int(start), int(end) - int(start) + 1))

    def test_translator_round_trip(self):
        translator = Translator(load_definition(self.version)["opcodes"])
        for i in range(self.hbc.getFunctionCount()):
            code = self.hbc.getFunction(i, disasm=False)[4]
            self.assertEqual(translator.assemble(translator.disassemble(code)), code)


HASHES = {
    59: ("23d7a36e2efb09a54427bf296f7dce25d0545c913630fc4e7bb52c5169ffd7bb",
         "e2947794c7b72028bd85dc235a073d16d9ee0cccc21bf882ea32ecb2ace4bf97",
         "172b7be2b69d5f2523c77b558d91d80054a75f5603fcfca66748b734a2db5070"),
    62: ("ff0ae1f6bac55531a11a925f39b447f6b4de93084c00f10c61adee2ad14511ff",
         "c75e4217feea190b10947ac62ccebe5ec7037c8d34b6224814cb9313fb32d040",
         "4cad542b790fd82f7cead7358083024cf02ad93588bb29d327646964f7fd1840"),
    74: ("1b2ca506d4c626ce50aeec01e8ff761b90901f56c0910a496562ff5bfd36ec99",
         "b5f7fcf2bda376caa78b82eec46310ad296f4a8cd5f98a844a30163601bb059b",
         "cb960b9a8b74dd44cac347545af7a3059f792c903bf40385c536484a650e379e"),
    76: ("1864ef6cdfe509adb1439827709104b59492a2739c1c2605eb3bc05293d6d07c",
         "a21cd07347f2c2f3deefb3fde89964bd1654d50324b8ec9a821e93e3266b227f",
         "54a37c315b6c78aaedae59a7c479060106a4151f8f2981bff581160a6d05b29d"),
}
for _version, _hashes in HASHES.items():
    _name = "TestBundle%d" % _version
    globals()[_name] = type(_name, (BundleTests, unittest.TestCase), {
        "version": _version,
        "hashes": dict(zip(("metadata.json", "string.json", "instruction.hasm"), _hashes)),
    })

if __name__ == "__main__":
    unittest.main()
