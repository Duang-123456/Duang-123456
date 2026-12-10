"""Tile codec and weight-port traffic model for ternary W times INT8 X."""
import argparse
import math
import random
from collections import Counter


def dense_pack(weights):
    data = bytearray((len(weights) + 3) // 4)
    for i, weight in enumerate(weights):
        data[i // 4] |= {0: 0, 1: 1, -1: 2}[weight] << (2 * (i % 4))
    return bytes(data)


def encode(tile, mode):
    dense = dense_pack(tile)
    if mode == "dense":
        return dense
    indexed = bytes(i | (0x80 if w < 0 else 0) for i, w in enumerate(tile) if w)
    # 0xff marks dense payload. Otherwise the header is the sparse entry count.
    if mode == "indexed" or len(indexed) < len(dense):
        return bytes([len(indexed)]) + indexed
    return bytes([255]) + dense


def consume(stream, pos, length, mode):
    dense = mode == "dense"
    if not dense:
        count = stream[pos]
        pos += 1
        dense = count == 255
    if dense:
        entries = []
        for i in range(length):
            code = (stream[pos + i // 4] >> (2 * (i % 4))) & 3
            if code:
                entries.append((i, {1: 1, 2: -1}[code]))
        return entries, pos + (length + 3) // 4
    entries = []
    for packed in stream[pos:pos + count]:
        entries.append((packed & 127, -1 if packed & 128 else 1))
    return entries, pos + count


def make_layer(outputs, inputs, group, distribution, seed):
    rng = random.Random(seed)
    rows = []
    densities = {"mixed": (0.03, 0.12, 0.48, 0.85), "sparse": (0.05,), "dense": (0.85,)}
    for _ in range(outputs):
        row = []
        while len(row) < inputs:
            p = rng.choice(densities[distribution])
            for _ in range(min(group, inputs - len(row))):
                row.append(rng.choice((-1, 1)) if rng.random() < p else 0)
        rows.append(row)
    return rows


def evaluate(rows, activations, tile, mode, word_bytes, reuse):
    outputs = [[] for _ in activations]
    payload_bytes = aligned_words = row_words = 0
    tile_counts = Counter()
    for row in rows:
        stream = bytearray()
        for start in range(0, len(row), tile):
            payload = encode(row[start:start + tile], mode)
            stream.extend(payload)
            aligned_words += math.ceil(len(payload) / word_bytes)
            kind = "dense" if mode == "dense" or payload[0] == 255 else "indexed"
            tile_counts[kind] += 1
        # Rows have an aligned base. Successive tiles may share one SRAM word.
        row_words += math.ceil(len(stream) / word_bytes)
        payload_bytes += len(stream)
        positions = 0
        accum = [0] * len(activations)
        for start in range(0, len(row), tile):
            entries, positions = consume(stream, positions, min(tile, len(row)-start), mode)
            for offset, sign in entries:
                for t, x in enumerate(activations):
                    accum[t] += sign * x[start + offset]
        assert positions == len(stream)
        for t, value in enumerate(accum):
            outputs[t].append(value)
    # One full weight sweep per token group. Each group can retain its local tile.
    sweeps = math.ceil(len(activations) / reuse)
    return outputs, (payload_bytes, aligned_words * sweeps, row_words * sweeps,
                     tile_counts["indexed"], tile_counts["dense"])


def reference(rows, activations):
    return [[sum(w * v for w, v in zip(row, x)) for row in rows] for x in activations]


def run(rows, tokens, args):
    rng = random.Random(args.seed + 1)
    acts = [[rng.randrange(-128, 128) for _ in rows[0]] for _ in range(tokens)]
    expected = reference(rows, acts)
    for mode in ("dense", "indexed", "adaptive"):
        outputs, metrics = evaluate(rows, acts, args.tile, mode, args.port // 8, args.reuse)
        if outputs != expected:
            raise AssertionError(f"{mode} disagrees with the integer reference")
        print(mode, *metrics, len(rows) * tokens, sep=",")


def check():
    # Include partial tiles/words, mixed signs, INT8 -128 and non-divisible groups.
    rng = random.Random(23)
    checked = 0
    for width in (1, 7, 31, 32, 35, 64, 127, 129):
        rows = [[s] * width for s in (0, -1, 1)] + [[rng.choice((-1, 0, 1)) for _ in range(width)]]
        acts = [[-128] * width, [127] * width, [rng.randrange(-128, 128) for _ in range(width)]]
        gold = reference(rows, acts)
        for tile in (8, 32, 64):
            for mode in ("dense", "indexed", "adaptive"):
                y, metrics = evaluate(rows, acts, tile, mode, 8, 2)
                assert y == gold and metrics[2] <= metrics[1]
                checked += len(rows) * len(acts)
    print(f"PASS: {checked} output comparisons")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key, default in (("inputs",256), ("outputs",128), ("tokens",16),
                         ("tile",32), ("group",32), ("port",64), ("reuse",1), ("seed",2026)):
        parser.add_argument("--" + key, type=int, default=default)
    parser.add_argument("--distribution", choices=("mixed", "sparse", "dense"), default="mixed")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        check()
        return
    if min(args.inputs,args.outputs,args.tokens,args.tile,args.group,args.reuse) < 1 or args.tile > 128:
        parser.error("sizes must be positive and tile must fit the 7-bit local index")
    if args.port not in (32,64,128):
        parser.error("use a 32-, 64- or 128-bit weight port")
    rows = make_layer(args.outputs,args.inputs,args.group,args.distribution,args.seed)
    print("mode,encoded_bytes,tile_aligned_reads,row_packed_reads,indexed_tiles,dense_tiles,checked_outputs")
    run(rows, args.tokens, args)


if __name__ == "__main__":
    main()
