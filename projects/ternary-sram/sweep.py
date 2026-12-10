"""Sweep three synthetic workloads, three tile widths and two port widths."""
import csv
import random
import sys

from ternary_sram import evaluate, make_layer, reference


def main():
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("distribution","tile","port_bits","mode","encoded_bytes",
                     "tile_aligned_reads","row_packed_reads","indexed_tiles",
                     "dense_tiles","checked_outputs"))
    seed = 2026
    rng = random.Random(seed+1)
    acts = [[rng.randrange(-128,128) for _ in range(256)] for _ in range(16)]
    for workload in ("sparse","mixed","dense"):
        rows = make_layer(128,256,32,workload,seed)
        expected = reference(rows,acts)
        for tile in (16,32,64):
            for port in (32,64):
                for mode in ("dense","indexed","adaptive"):
                    result, metrics = evaluate(rows,acts,tile,mode,port//8,1)
                    assert result == expected, (workload,tile,port,mode)
                    writer.writerow((workload,tile,port,mode,*metrics,128*16))


if __name__ == "__main__":
    main()
