import struct

from hbctool.util import *
from .definition import HBCError

operand_type = {
    "Reg8": (1, to_uint8, from_uint8),
    "Reg32": (4, to_uint32, from_uint32),
    "UInt8": (1, to_uint8, from_uint8),
    "UInt16": (2, to_uint16, from_uint16),
    "UInt32": (4, to_uint32, from_uint32),
    "Addr8": (1, to_int8, from_int8),
    "Addr32": (4, to_int32, from_int32),
    "Imm32": (4, to_uint32, from_uint32),
    "Double": (8, to_double, from_double)
}


class Translator:
    def __init__(self, opcodes):
        self.names = list(opcodes)
        self.numbers = {name: i for i, name in enumerate(self.names)}
        self.operands = {
            name: [(t.replace(":S", ""), t.endswith(":S")) for t in types] for name, types in opcodes.items()}

    def disassemble(self, bc):
        i = 0
        insts = []
        while i < len(bc):
            start = i
            if bc[i] >= len(self.names):
                raise HBCError(f"unknown opcode {bc[i]} at byte {start}")
            opcode = self.names[bc[i]]
            i += 1
            operands = []
            for oper_t, is_str in self.operands[opcode]:
                size, conv_to, _ = operand_type[oper_t]
                if i + size > len(bc):
                    raise HBCError(f"{opcode} at byte {start} runs past the end of the function")
                operands.append((oper_t, is_str, conv_to(bc[i:i+size])))
                i += size
            insts.append((opcode, operands))
        return insts

    def assemble(self, insts):
        bc = []
        for opcode, operands in insts:
            if opcode not in self.numbers:
                raise HBCError(f"unknown instruction {opcode}")
            types = [t for t, _ in self.operands[opcode]]
            if types != [t for t, _, _ in operands]:
                raise HBCError(f"{opcode} takes the operands {types}, got {operands}")
            bc.append(self.numbers[opcode])
            for oper_t, _, val in operands:
                try:
                    bc += operand_type[oper_t][2](val)
                except struct.error as error:
                    raise HBCError(f"{opcode}: {oper_t}:{val} does not fit ({error})")
        return bc
