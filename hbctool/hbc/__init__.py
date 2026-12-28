from hbctool.util import BitReader, BitWriter, read
from .definition import HBCError, load_definition
from .hbc import HBC

MAGIC = 2240826417119764422
INIT_HEADER = {
    "magic": ["uint", 64, 1],
    "version": ["uint", 32, 1]
}

def _definition(magic, version):
    if magic != MAGIC:
        raise HBCError(f"The magic ({hex(magic)}) is invalid. (must be {hex(MAGIC)})")
    return load_definition(version)

def load(f):
    f = BitReader(f)
    try:
        magic = read(f, INIT_HEADER["magic"])
        version = read(f, INIT_HEADER["version"])
        f.seek(0)
        return HBC(_definition(magic, version), f)
    except EOFError as error:
        raise HBCError(str(error))

def loado(obj):
    version = obj["header"]["version"]
    # The version becomes part of a file name
    if type(version) is not int:
        raise HBCError(f"The HBC version ({version!r}) must be a number.")
    hbc = HBC(_definition(obj["header"]["magic"], version))
    hbc.setObj(obj)
    return hbc

def dump(hbc, f):
    f = BitWriter(f)
    hbc.export(f)

def dumpo(hbc):
    return hbc.getObj()
