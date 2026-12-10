"""Create APB/stream traces, simulate real RTL, and compare public outputs cycle by cycle."""
import argparse
from itertools import groupby
from pathlib import Path
import random
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent
CTRL, THRESH, CMD, STATUS = 0, 4, 8, 12
COUNTERS = (16, 20, 24, 28, 32)


class Oracle:
    def __init__(self, width):
        self.limit = (1 << width) - 1
        self.reset()

    def reset(self):
        self.ctrl = self.threshold = 0
        self.clear()

    def clear(self):
        self.events = []
        self.frozen = [0] * 5
        self.run = 0
        self.alarm = False

    def snapshot(self):
        events = self.events
        runs = (sum(1 for _ in burst) for kind, burst in groupby(events) if kind == "stall")
        counted = [sum(e != "off" for e in events), events.count("transfer"),
                   events.count("stall"), events.count("empty"), max(runs, default=0)]
        self.frozen = [min(v, self.limit) for v in counted]

    def step(self, row):
        rst, sel, enable, wr, addr, data, valid, ready = row
        regs = dict(zip(COUNTERS, self.frozen))
        regs.update({CTRL: self.ctrl, THRESH: self.threshold, CMD: 0, STATUS: int(self.alarm)})
        bad = addr not in regs
        if wr:
            bad |= (addr in COUNTERS or (addr == CTRL and data > 3) or
                    (addr == CMD and data not in (0, 1, 2)) or (addr == STATUS and data > 1))
        observed = (regs.get(addr, 0), 1, int(bool(sel and enable and bad)),
                    int(bool(self.ctrl & 2 and self.alarm)))
        write = bool(sel and enable and wr and not bad)
        if not rst:
            self.reset()
            return observed
        if write and addr == CMD and data == 2:
            self.clear()
            return observed
        if write and addr == CMD and data == 1:
            self.snapshot()
        if write and addr == STATUS and data == 1:
            self.alarm = False
        if not self.ctrl & 1:
            event = "off"
        elif not valid:
            event = "empty"
        else:
            event = "transfer" if ready else "stall"
        self.events.append(event)
        self.run = self.run + 1 if event == "stall" else 0
        if self.threshold and self.run >= self.threshold:
            self.alarm = True
        if write and addr == CTRL:
            self.ctrl = data
        if write and addr == THRESH:
            self.threshold = data & self.limit
        return observed


def vectors(seed):
    rng = random.Random(seed)
    trace = []
    def cycle(sel=0, enable=0, wr=0, addr=0, data=0, stream=(0, 0), rst=1):
        trace.append((rst, sel, enable, wr, addr, data, *stream))
    def bus(addr, write=0, data=0, stream=(0, 0)):
        for phase in (0, 1):
            cycle(1, phase, write, addr, data, stream)
    cycle(rst=0)
    # Two measurable 32-cycle windows surrounded by disabled APB setup cycles.
    checkpoints = []
    for burst in (False, True):
        bus(CTRL, 1, 0)
        bus(CMD, 1, 2)
        bus(THRESH, 1, 4)
        bus(CTRL, 1, 3)
        for i in range(32):
            # Snapshot on cycle 33 captures the previous 32 cycles exactly.
            ready = int(i >= 16) if burst else i % 2
            cycle(sel=int(i == 31), wr=int(i == 31), addr=CMD if i == 31 else 0,
                  data=int(i == 31), stream=(1, ready))
        cycle(1,1,1,CMD,1)
        reads = []
        for addr in COUNTERS:
            bus(addr)
            reads.append(len(trace)-1)
        checkpoints.append((burst, reads))
    # Saturating counters (8-bit configuration), W1C during a continuing stall.
    bus(CMD, 1, 2)
    for _ in range(300):
        cycle(stream=(1,0))
    bus(STATUS, 1, 1, (1,0))
    bus(CMD, 1, 1, (1,0))
    for addr in COUNTERS:
        bus(addr)
    bus(STATUS,1,1)
    bus(STATUS)
    # Invalid addresses, read-only registers, conflicting commands.
    for addr,data in [(1,0),(0xfc,0),(16,9),(CMD,3),(STATUS,4),(CTRL,8)]:
        bus(addr,1,data)
    for i in range(1600):
        stream=(rng.randrange(2),rng.randrange(2))
        if i in (490, 1100):
            cycle(rst=0)
        elif i % 13 == 0:
            bus(rng.choice((CTRL,THRESH,CMD,STATUS)),1,rng.randrange(4),stream)
        elif i % 7 == 0:
            bus(CMD,1,1,stream)
        elif i % 5 == 0:
            bus(rng.choice(COUNTERS+(STATUS,)),stream=stream)
        else:
            cycle(stream=stream)
    return trace, checkpoints


def simulate(width, seed):
    trace, windows = vectors(seed)
    model = Oracle(width)
    expected = [model.step(row) for row in trace]
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        with (directory / "stimulus.txt").open("w") as f:
            for rst,sel,ena,wr,addr,data,valid,ready in trace:
                print(rst, sel, ena, wr, f"{addr:x}", f"{data:x}", valid, ready, file=f)
        subprocess.run(["iverilog","-g2012","-s","tb",f"-Ptb.WIDTH={width}",
                        "-o","sim.vvp",str(ROOT/"stream_monitor.sv"),str(ROOT/"tb.sv")],
                       cwd=directory,check=True)
        subprocess.run(["vvp","sim.vvp"],cwd=directory,check=True,stdout=subprocess.DEVNULL)
        lines = (directory/"observations.txt").read_text().splitlines()
    assert len(lines) == len(expected)
    outputs = []
    for i, (line, want) in enumerate(zip(lines,expected)):
        # Before the first synchronous reset edge outputs may be unknown.
        if i == 0:
            outputs.append(None)
            continue
        got = tuple(int(s,16) for s in line.split())
        if want != got:
            raise AssertionError(f"cycle {i}: inputs {trace[i]}, expected {want}, observed {got}")
        outputs.append(got)
    for burst, reads in windows:
        counts = [outputs[i][0] for i in reads]
        assert counts == [32,16,16,0,16 if burst else 1], counts
        print(f"{'clustered' if burst else 'alternating'}  cycles,beats,stall,empty,max = {counts}")
    return len(trace)-1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed",type=int,default=23)
    args = parser.parse_args()
    for width in (8,32):
        print(f"PASS WIDTH={width}: {simulate(width,args.seed)} checked cycles")
