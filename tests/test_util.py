import io
import unittest

from hbctool.util import *


class ByteIO:
    def __init__(self, v=b""):
        self.buf = v

    def write(self, b):
        self.buf += b

    def read(self, n=-1):
        if n==-1:
            o = self.buf
            self.buf = b""
            return o

        o = self.buf[:n]
        self.buf = self.buf[n:]
        return o

class TestFileUtilization(unittest.TestCase):
    def test_bit_writer(self):
        buf = ByteIO()
        fw = BitWriter(buf)

        offset = 182856
        paramCount = 1
        bytecodeSizeInBytes = 12342
        functionName = 3086

        write(fw, offset, ["bit", 25, 1])
        write(fw, paramCount, ["bit", 7, 1])
        write(fw, bytecodeSizeInBytes, ["bit", 15, 1])
        write(fw, functionName, ["bit", 17, 1])

        bs = buf.read()
        self.assertEqual("48ca020236300706", bs.hex())

        isUTF16 = 0
        offset = 465
        length = 3

        write(fw, isUTF16, ["bit", 1, 1])
        write(fw, offset, ["bit", 23, 1])
        write(fw, length, ["bit", 8, 1])

        bs = buf.read()
        self.assertEqual("a2030003", bs.hex())

    def test_bit_reader(self):
        buf = ByteIO()
        fr = BitReader(buf)

        buf.write(bytes.fromhex("48ca020236300706"))

        offset = read(fr, ["bit", 25, 1])
        paramCount = read(fr, ["bit", 7, 1])
        bytecodeSizeInBytes = read(fr, ["bit", 15, 1])
        functionName = read(fr, ["bit", 17, 1])

        self.assertEqual(offset, 182856)
        self.assertEqual(paramCount, 1)
        self.assertEqual(bytecodeSizeInBytes, 12342)
        self.assertEqual(functionName, 3086)

        buf.write(bytes.fromhex("a2030003"))

        isUTF16 = read(fr, ["bit", 1, 1])
        offset = read(fr, ["bit", 23, 1])
        length = read(fr, ["bit", 8, 1])

        self.assertEqual(isUTF16, 0)
        self.assertEqual(offset, 465)
        self.assertEqual(length, 3)

    def test_conversion(self):

        buf = ByteIO()
        fr = BitReader(buf)
        fw = BitWriter(buf)

        isUTF16 = 1
        offset = 465
        length = 3

        write(fw, isUTF16, ["bit", 1, 1])
        write(fw, offset, ["bit", 23, 1])
        write(fw, length, ["bit", 8, 1])

        isUTF16 = read(fr, ["bit", 1, 1])
        offset = read(fr, ["bit", 23, 1])
        length = read(fr, ["bit", 8, 1])

        self.assertEqual(isUTF16, 1)
        self.assertEqual(offset, 465)
        self.assertEqual(length, 3)

    def test_short_fields_sharing_a_byte(self):
        out = io.BytesIO()
        fields = [(0x1abcdef, 25), (21, 5), (2, 2), (0x2abc, 14), (0xa5, 8), (19, 5), (12, 5)]
        writer = BitWriter(out)
        for value, bits in fields:
            write(writer, value, ["bit", bits, 1])
        expected = 0x1abcdef | 21 << 25 | 2 << 30 | (0x2abc | 0xa5 << 14 | 19 << 22 | 12 << 27) << 32
        self.assertEqual(out.getvalue(), expected.to_bytes(8, "little"))
        reader = BitReader(io.BytesIO(out.getvalue()))
        self.assertEqual([read(reader, ["bit", bits, 1]) for _, bits in fields], [v for v, _ in fields])

    def test_reading_past_the_end(self):
        for layout in (["uint", 32, 1], ["bit", 25, 1], ["uint", 8, 9]):
            with self.assertRaises(EOFError):
                read(BitReader(io.BytesIO(b"ab")), layout)

    def test_finishing_after_seek_back_keeps_later_bytes(self):
        out = io.BytesIO()
        writer = BitWriter(out)
        writer.writeall([1, 2, 3, 4])
        writer.seek(0)
        writer.writeall([9])
        del writer
        self.assertEqual(out.getvalue(), bytes([9, 2, 3, 4]))


if __name__ == "__main__":
    unittest.main()
