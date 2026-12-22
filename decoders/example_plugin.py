"""Example Python decoder plugin. Files starting with '_' are ignored; this one is active.

A plugin defines DECODERS = [instances of Decoder]. Use it when a layout is too odd for JSON
(computed fields, checksums, bit tricks). Delete or edit freely.
"""
import struct

from eipx.decoding import Decoded, Decoder, Field, Match


class HexDumpPlugin(Decoder):
    name = "Plugin example: UINT sum"
    match = Match()                                      # no criteria: used only where you assign it in the tree

    def decode(self, data: bytes) -> Decoded:
        words = struct.unpack(f"<{len(data) // 2}H", data[: len(data) // 2 * 2])
        return Decoded(self.name, [Field("word_count", len(words), "UINT"),
                                   Field("sum", sum(words), "UINT")])


DECODERS = [HexDumpPlugin()]
