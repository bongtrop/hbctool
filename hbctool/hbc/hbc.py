from hbctool.util import *
from .definition import HBCError
from .parser import parse, export
from .translator import Translator
from struct import unpack

INVALID_LENGTH = (1 << 8) - 1

NullTag = 0
TrueTag = 1 << 4
FalseTag = 2 << 4
NumberTag = 3 << 4
LongStringTag = 4 << 4
ShortStringTag = 5 << 4
ByteStringTag = 6 << 4
IntegerTag = 7 << 4
TagMask = 0x70

class HBC:
    def __init__(self, definition, f=None):
        self.definition = definition
        self.translator = Translator(definition["opcodes"])
        self.obj = parse(f, definition) if f else None

    def export(self, f):
        export(self.getObj(), f, self.definition)

    def getObj(self):
        assert self.obj, "Obj is not set."
        return self.obj

    def setObj(self, obj):
        self.obj = obj

    def getVersion(self):
        return self.definition["version"]

    def getHeader(self):
        return self.getObj()["header"]

    def getFunctionCount(self):
        return self.getObj()["header"]["functionCount"]

    def getFunction(self, fid, disasm=True):
        assert fid >= 0 and fid < self.getFunctionCount(), "Invalid function ID"

        functionHeader = self.getObj()["functionHeaders"][fid]
        offset = functionHeader["offset"]
        paramCount = functionHeader["paramCount"]
        registerCount = functionHeader["frameSize"]
        # Not stored since v97.
        symbolCount = functionHeader.get("environmentSize", 0)
        bytecodeSizeInBytes = functionHeader["bytecodeSizeInBytes"]
        functionName = functionHeader["functionName"]

        instOffset = self.getObj()["instOffset"]
        start = offset - instOffset
        end = start + bytecodeSizeInBytes
        if start < 0 or end > len(self.getObj()["inst"]):
            raise self.mismatch(fid, "its bytecode lies outside the file")
        bc = self.getObj()["inst"][start:end]
        insts = bc
        if disasm:
            try:
                insts = self.translator.disassemble(bc)
            except HBCError as error:
                raise self.mismatch(fid, error)
        
        functionNameStr, _ = self.getString(functionName)

        return functionNameStr, paramCount, registerCount, symbolCount, insts, functionHeader
    
    def setFunction(self, fid, func, disasm=True):
        assert fid >= 0 and fid < self.getFunctionCount(), "Invalid function ID"

        functionName, paramCount, registerCount, symbolCount, insts, _ = func

        functionHeader = self.getObj()["functionHeaders"][fid]

        functionHeader["paramCount"] = paramCount
        functionHeader["frameSize"] = registerCount
        if "environmentSize" in functionHeader:
            functionHeader["environmentSize"] = symbolCount
        elif symbolCount:
            raise HBCError(f"Function {fid} sets {symbolCount} symbols, but version {self.getVersion()} does not store them.")

        # TODO : Make this work
        # functionHeader["functionName"] = functionName

        offset = functionHeader["offset"]
        bytecodeSizeInBytes = functionHeader["bytecodeSizeInBytes"]

        instOffset = self.getObj()["instOffset"]
        start = offset - instOffset
        
        bc = insts

        if disasm:
            bc = self.assemble(fid, insts)
            
        assert len(bc) <= bytecodeSizeInBytes, "Overflowed instruction length is not supported yet."
        functionHeader["bytecodeSizeInBytes"] = len(bc)
        memcpy(self.getObj()["inst"], bc, start, len(bc))
        
    def assemble(self, fid, insts):
        try:
            return self.translator.assemble(insts)
        except HBCError as error:
            raise HBCError(f"Cannot assemble function {fid}: {error}")

    def mismatch(self, fid, reason):
        offset = self.getObj()["functionHeaders"][fid]["offset"]
        return HBCError(
            f"Cannot read function {fid} at offset {offset}: {reason}. The file is damaged, or it comes from a "
            f"development build of Hermes whose version {self.getVersion()} differs from the released one.")

    def getStringCount(self):
        return self.getObj()["header"]["stringCount"]

    def getString(self, sid):
        assert sid >= 0 and sid < self.getStringCount(), "Invalid string ID"

        stringTableEntry = self.getObj()["stringTableEntries"][sid]
        stringStorage = self.getObj()["stringStorage"]
        stringTableOverflowEntries = self.getObj()["stringTableOverflowEntries"]

        isUTF16 = stringTableEntry["isUTF16"]
        offset = stringTableEntry["offset"]
        length = stringTableEntry["length"]

        if length >= INVALID_LENGTH:
            stringTableOverflowEntry = stringTableOverflowEntries[offset]
            offset = stringTableOverflowEntry["offset"]
            length = stringTableOverflowEntry["length"]

        if isUTF16:
            length*=2

        s = bytes(stringStorage[offset:offset + length])
        return s.hex() if isUTF16 else s.decode("utf-8"), (isUTF16, offset, length)
    
    def setString(self, sid, val):
        assert sid >= 0 and sid < self.getStringCount(), "Invalid string ID"

        stringTableEntry = self.getObj()["stringTableEntries"][sid]
        stringStorage = self.getObj()["stringStorage"]
        stringTableOverflowEntries = self.getObj()["stringTableOverflowEntries"]

        isUTF16 = stringTableEntry["isUTF16"]
        offset = stringTableEntry["offset"]
        length = stringTableEntry["length"]

        entry = stringTableEntry
        if length >= INVALID_LENGTH:
            entry = stringTableOverflowEntries[offset]
            offset = entry["offset"]
            length = entry["length"]
        
        try:
            s = bytes.fromhex(val) if isUTF16 else val.encode("ascii")
        except ValueError:
            raise HBCError(f"String {sid} must contain only " + ("UTF-16 text written as hex." if isUTF16 else "ASCII characters."))
        if isUTF16 and len(s) % 2:
            raise HBCError(f"String {sid} must have two bytes for each UTF-16 unit.")
        l = len(s) // 2 if isUTF16 else len(s)
        
        assert l <= length, f"String {sid} is longer than the original. Overflowed string length is not supported yet."

        memcpy(stringStorage, s, offset, len(s))
        entry["length"] = l
        
    def _checkBufferTag(self, buf, iid):
        keyTag = buf[iid]
        if keyTag & 0x80:
            return (((keyTag & 0x0f) << 8) | (buf[iid + 1]), keyTag & TagMask)
        else:
            return (keyTag & 0x0f, keyTag & TagMask)

    def _SLPToString(self, tag, buf, iid, ind):
        start = iid + ind
        if tag == ByteStringTag:
            type = "String"
            val = buf[start]
            ind += 1
        elif tag == ShortStringTag:
            type = "String"
            val = unpack("<H", bytes(buf[start:start+2]))[0]
            ind += 2
        elif tag == LongStringTag:
            type = "String"
            val = unpack("<L", bytes(buf[start:start+4]))[0]
            ind += 4
        elif tag == NumberTag:
            type = "Number"
            val = unpack("<d", bytes(buf[start:start+8]))[0]
            ind += 8
        elif tag == IntegerTag:
            type = "Integer"
            val = unpack("<L", bytes(buf[start:start+4]))[0]
            ind += 4
        elif tag == NullTag:
            type = "Null"
            val = None
        elif tag == TrueTag:
            type = "Boolean"
            val = True
        elif tag == FalseTag:
            type = "Boolean"
            val = False
        else:
            type = "Empty"
            val = None
        
        return type, val, ind

    def _getLiterals(self, name, index):
        # v97 changed the literal encoding along with the buffers.
        if name not in self.getObj() or self.getVersion() >= 97:
            raise HBCError(f"Version {self.getVersion()} stores literals in a different format. Reading {name} is not supported.")
        buf = self.getObj()[name]
        assert index >= 0 and index < len(buf), f"Invalid {name} index"
        count, tag = self._checkBufferTag(buf, index)
        ind = 2 if count > 0x0f else 1
        values = []
        t = None
        for _ in range(count):
            t, val, ind = self._SLPToString(tag, buf, index, ind)
            values.append(val)

        return t, values

    def getArray(self, aid):
        return self._getLiterals("arrayBuffer", aid)

    def getObjKey(self, kid):
        return self._getLiterals("objKeyBuffer", kid)

    def getObjValue(self, vid):
        return self._getLiterals("objValueBuffer", vid)
