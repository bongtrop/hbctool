from struct import pack, unpack

# File Object

class BitWriter(object):
    """Writes bytes and bit fields. Bit fields fill each byte from its lowest bit."""

    def __init__(self, f):
        self.out = f
        self.accumulator = 0
        self.bcount = 0
        self.write = 0

    def writebits(self, v, n):
        if v < 0 or v >> n:
            raise ValueError(f"{v} does not fit in {n} bits")
        self.accumulator |= v << self.bcount
        self.bcount += n
        while self.bcount >= 8:
            self.out.write(bytes([self.accumulator & 0xff]))
            self.write += 1
            self.accumulator >>= 8
            self.bcount -= 8

    def writebytes(self, v, n):
        self.writeall([(v >> (8 * i)) & 0xff for i in range(n)])

    def seek(self, i):
        assert not self.bcount, "bcount is not zero."
        self.out.seek(i)
        self.write = i

    def tell(self):
        return self.write

    def pad(self, alignment):
        self.writeall([0] * (-self.tell() % alignment))

    def writeall(self, bs):
        assert not self.bcount, "bcount is not zero."
        self.out.write(bytes(bs))
        self.write += len(bs)

class BitReader(object):
    """Reads bytes and bit fields. Raises EOFError past the end of the file."""

    def __init__(self, f):
        self.input = f
        self.accumulator = 0
        self.bcount = 0
        self.read = 0

    def _read(self, n):
        a = self.input.read(n)
        self.read += len(a)
        if len(a) != n:
            raise EOFError(f"The file ends at offset {self.read}, {n - len(a)} bytes short.")
        return a

    def readbits(self, n):
        while self.bcount < n:
            self.accumulator |= self._read(1)[0] << self.bcount
            self.bcount += 8
        v = self.accumulator & ((1 << n) - 1)
        self.accumulator >>= n
        self.bcount -= n
        return v

    def readbytes(self, n=1):
        assert not self.bcount, "bcount is not zero."
        return self._read(n)

    def seek(self, i):
        self.input.seek(i)
        self.read = i
        self.accumulator = 0
        self.bcount = 0

    def tell(self):
        return self.read

    def pad(self, alignment):
        self.seek(self.tell() + -self.tell() % alignment)

    def readall(self):
        a = self.input.read()
        self.read += len(a)
        return list(a)

# File utilization function
# Read
def readuint(f, bits=64, signed=False):
    assert bits % 8 == 0, "Not support"
    return int.from_bytes(f.readbytes(bits // 8), "little", signed=signed)

def readint(f, bits=64):
    return readuint(f, bits, signed=True)

def readbits(f, bits=8):
    return f.readbits(bits)

def read(f, format):
    type = format[0]
    bits = format[1]
    n = format[2]
    if type == "uint" and bits == 8 and n != 1:
        return list(f.readbytes(n))

    r = []
    for i in range(n):
        if type == "uint":
            r.append(readuint(f, bits=bits))
        elif type == "int":
            r.append(readint(f, bits=bits))
        elif type == "bit":
            r.append(readbits(f, bits=bits))
        else:
            raise Exception(f"Data type {type} is not supported.")
    
    if len(r) == 1:
        return r[0]
    else:
        return r

# Write
def writeuint(f, v, bits=64, signed=False):
    assert bits % 8 == 0, "Not support"
    if not signed and (v < 0 or v >> bits):
        raise ValueError(f"{v} does not fit in {bits} bits")
    f.writebytes(v, bits // 8)

def writeint(f, v, bits=64):
    return writeuint(f, v, bits, signed=True)

def writebits(f, v, bits=8):
    f.writebits(v, bits)

def write(f, v, format):
    t = format[0]
    bits = format[1]
    n = format[2]

    if not isinstance(v, list):
        v = [v]
    if len(v) != n:
        raise ValueError(f"expected {n} values, found {len(v)}")

    if t == "uint" and bits == 8:
        f.writeall(v)
        return

    for i in range(n):
        if t == "uint":
            writeuint(f, v[i], bits=bits)
        elif t == "int":
            writeint(f, v[i], bits=bits)
        elif t == "bit":
            writebits(f, v[i], bits=bits)
        else:
            raise Exception(f"Data type {t} is not supported.")
    
# Unpacking
def to_uint8(buf):
    return buf[0]

def to_uint16(buf):
    return unpack("<H", bytes(buf[:2]))[0]

def to_uint32(buf):
    return unpack("<L", bytes(buf[:4]))[0]

def to_int8(buf):
    return unpack("<b", bytes([buf[0]]))[0]

def to_int32(buf):
    return unpack("<i", bytes(buf[:4]))[0]

def to_double(buf):
    return unpack("<d", bytes(buf[:8]))[0]

# Packing

def from_uint8(val):
    return list(pack("<B", val))

def from_uint16(val):
    return list(pack("<H", val))

def from_uint32(val):
    return list(pack("<L", val))

def from_int8(val):
    return list(pack("<b", val))

def from_int32(val):
    return list(pack("<i", val))

def from_double(val):
    return list(pack("<d", val))

# Buf Function

def memcpy(dest, src, start, length):
    for i in range(length):
        dest[start + i] = src[i]

