"""
A command-line interface for disassembling and assembling
the Hermes Bytecode.

Usage:
    hbctool disasm <HBC_FILE> <HASM_PATH>
    hbctool asm <HASM_PATH> <HBC_FILE>
    hbctool --help
    hbctool --version

Operation:
    disasm              Disassemble Hermes Bytecode
    asm                 Assemble Hermes Bytecode

Args:
    HBC_FILE            Target HBC file
    HASM_PATH           Target HASM directory path

Options:
    --version           Show hbctool version
    --help              Show hbctool help manual

Examples:
    hbctool disasm index.android.bundle test_hasm
    hbctool asm test_hasm index.android.bundle
"""
import io
import sys

from docopt import docopt
from hbctool import metadata, hbc, hasm

def warn_untested(hbco):
    if not hbco.definition["tested"]:
        print(f"[!] HBC version {hbco.getVersion()} is supported from its generated definition, "
              "but has not been tested with a real file.", file=sys.stderr)

def disasm(hbcfile, hasmpath):
    print(f"[*] Disassemble '{hbcfile}' to '{hasmpath}' path")
    f = open(hbcfile, "rb")
    hbco = hbc.load(f)
    f.close()

    header = hbco.getHeader()
    sourceHash = bytes(header["sourceHash"]).hex()
    version = header["version"]
    print(f"[*] Hermes Bytecode [ Source Hash: {sourceHash}, HBC Version: {version} ]")
    warn_untested(hbco)

    hasm.dump(hbco, hasmpath)
    print(f"[*] Done")

def asm(hasmpath, hbcfile):
    print(f"[*] Assemble '{hasmpath}' to '{hbcfile}' path")
    hbco = hasm.load(hasmpath)

    header = hbco.getHeader()
    sourceHash = bytes(header["sourceHash"]).hex()
    version = header["version"]
    print(f"[*] Hermes Bytecode [ Source Hash: {sourceHash}, HBC Version: {version} ]")
    warn_untested(hbco)

    out = io.BytesIO()
    hbc.dump(hbco, out)
    f = open(hbcfile, "wb")
    f.write(out.getvalue())
    f.close()
    print(f"[*] Done")

def main(argv=None):
    args = docopt(__doc__, argv, version=f"{metadata.project} {metadata.version}")
    try:
        if args['disasm']:
            disasm(args['<HBC_FILE>'], args['<HASM_PATH>'])
        elif args['asm']:
            asm(args['<HASM_PATH>'], args['<HBC_FILE>'])
    except (hbc.HBCError, AssertionError, OSError) as error:
        print(f"[!] {error}", file=sys.stderr)
        sys.exit(1)

def entry_point():
    """Zero-argument entry point for use with setuptools/distribute."""
    main()

if __name__ == "__main__":
    main()