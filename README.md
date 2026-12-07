# TCP Congestion Control in Mininet: Reno vs CUBIC vs BBR

CptS 455 (Intro to Computer Networks and Security) final project at Washington State University.
Kaleb Kebede & Melvin Sanare.

We compare three TCP congestion control algorithms, Reno (our baseline), CUBIC, and BBR, over
an emulated bottleneck link in Mininet. We vary the delay and random packet loss and look at
throughput, RTT, retransmissions, and fairness when flows share the same bottleneck.

## Repo layout

```
dumbbell_topo.py       Mininet topology with the configurable bottleneck
run_experiments.py     runs the experiments, saves one iperf3 JSON file per flow + manifest.csv
analyze_results.py     reads the results, writes summary tables and plots
requirements.txt       Python packages for the analysis script
results/               raw data from our full run (375 flows)
  manifest.csv         one row per flow: settings + path to its iperf3 JSON file
  single/, compete/    iperf3 JSON files, one folder per test condition
analysis/              output of analyze_results.py
capture/               packet capture of one Reno vs BBR run + pcap_analysis.py
report/                final report (LaTeX source, figures, PDF)
diagrams/              topology diagram
  *.csv                per-flow results, per-condition summaries, fairness
  plots/*.png          graphs
```

## Topology

```
h1 --(delay)--\                                     /--- h3
               s1 ====== bottleneck (bw, buffer) == s2
h2 --(delay)--/                                     \--- h4
```

- h1 and h2 are senders, h3 and h4 are receivers (iperf3 servers on ports 5201 / 5202).
- Bottleneck s1 → s2: rate limit (`--bw`), router buffer (`--buffer-bdp` × BDP), and random
  loss on the data direction only (`--losses`), so ACKs are never dropped.
- The one-way delay (`--delays`) sits on the sender access links, so the base RTT is 2× the delay.
- Single flow: h1 → h3. Competing flows: h1 → h3 and h2 → h4 at the same time, sharing the
  bottleneck with the same RTT.

## Experiments we ran

| Set | Algorithms | Base RTT | Loss | Runs | Total flows |
|---|---|---|---|---|---|
| Single flow | Reno, CUBIC, BBR | 20, 100, 200 ms | 0, 0.5, 2% | 5 × 30 s | 135 |
| Competing flows | all 6 pairs | 20, 100 ms | 0, 0.5% | 5 × 30 s | 240 |

Bottleneck: 10 Mbps, buffer = 1 BDP. The run order is shuffled each round so no algorithm always
goes first.

## Dependencies

Experiments (need Linux + root):
- Ubuntu VM (we used VirtualBox 7.2 on Windows)
- Mininet 2.3, Open vSwitch, iperf3, tcpdump, ethtool
- Python 3 (standard library only)
- Linux kernel with the `tcp_bbr` module (Reno and CUBIC are built in)

Analysis (runs anywhere, no root or Mininet):
- Python 3 with pandas, numpy, matplotlib (`requirements.txt`)

**VirtualBox on Windows:** VirtualBox must not run on top of Hyper-V. If the CPU icon in the VM
window says "native API" (turtle mode), the VM's timers are too imprecise for tc shaping and every
algorithm gets stuck around 6 Mbps. Turn off Memory Integrity (Windows Security → Core isolation),
run `bcdedit /set hypervisorlaunchtype off` as admin, and restart. The icon should then say VT-x/AMD-V.

## Setup

```bash
sudo apt update
sudo apt install -y mininet openvswitch-switch iperf3 tcpdump ethtool
sudo systemctl enable --now openvswitch-switch
sudo modprobe tcp_bbr
sysctl net.ipv4.tcp_available_congestion_control   # should list reno cubic bbr
sudo mn --switch ovsbr --controller none --test pingall   # should say 0% dropped
```

For the analysis script:

```bash
pip install -r requirements.txt
```

## Running the experiments

```bash
sudo python3 run_experiments.py --check          # quick check (~1 min)
sudo python3 run_experiments.py --mode single    # 9 conditions x 3 algorithms x 5 runs (~75 min)
sudo python3 run_experiments.py --mode compete --delays 10 50 --losses 0 0.5   # (~65 min)
```

- `--runs 1 --duration 10` for a quick trial run
- `--pcap` saves header-only captures from the bottleneck for Wireshark
- If a run crashes, run `sudo mn -c` before starting again
- `results/` is created by root, so run `sudo chown -R $USER results` before zipping or analyzing it

To run everything in the background and survive a closed terminal:

```bash
sudo -v
sudo nohup bash -c "python3 run_experiments.py --mode single && python3 run_experiments.py --mode compete --delays 10 50 --losses 0 0.5" > runs.log 2>&1 &
sudo wc -l results/manifest.csv     # progress: lines - 1 = flows finished (375 total)
```

### Expected output

Each experiment prints one line per flow. For example, one round at 50 ms base RTT, no loss:

```
=== bw10_d25.0_l0.0 | base RTT 50.0 ms | queue 42 pkts ===
[1/3] cubic        run1 flow1 cubic  9.52 Mbps, 35 retx, mean RTT 89.8 ms
[2/3] reno         run1 flow1 reno   9.52 Mbps, 100 retx, mean RTT 78.0 ms
[3/3] bbr          run1 flow1 bbr    9.37 Mbps, 96 retx, mean RTT 73.0 ms
```

What a healthy setup looks like:
- With no loss, every algorithm gets about 9–9.5 Mbps on the 10 Mbps link.
- Reno and CUBIC show retransmissions even with 0% loss, and their RTT rises above the base RTT,
  because they fill the router buffer until it overflows.
- Every row in `results/manifest.csv` ends with `True`. Check with
  `grep -c ",False," results/manifest.csv` (should print 0).

If all three algorithms come out at the same lower number (like ~6 Mbps) with almost no
retransmissions, something in the emulation is off. See the problems section below.

## Running the analysis

```bash
python3 analyze_results.py                         # reads results/, writes analysis/
python3 analyze_results.py --trace bbr-bbr 100 0   # time-series plot for a different pair
```

It prints summary tables (throughput, RTT, retransmissions, fairness) and writes:

| File | What's in it |
|---|---|
| `analysis/flows.csv` | one row per flow: throughput, retransmissions, mean/min/max RTT |
| `analysis/single_summary.csv` | mean and std over the 5 runs, per algorithm + condition |
| `analysis/competing_summary.csv` | mean and std for each flow of each competing pair |
| `analysis/fairness_runs.csv` | Jain's fairness index for every competing run |
| `analysis/fairness_summary.csv` | mean and std of Jain's index per pair + condition |
| `analysis/plots/single_*_vs_rtt.png`, `single_*_vs_loss.png` | single-flow throughput, RTT, retransmissions |
| `analysis/plots/competing_fairness.png` | Jain's index for every pair |
| `analysis/plots/competing_throughput_share.png` | how each pair splits the link |
| `analysis/plots/trace_*.png` | throughput and RTT over time for one competing run |

Fields used from each iperf3 JSON file:
- Throughput: `end.sum_received.bits_per_second`
- Retransmissions: `end.sum_sent.retransmits`
- RTT in microseconds: `end.streams[0].sender.mean_rtt` / `min_rtt` / `max_rtt`
- Time series every 0.5 s: `intervals[i].streams[0]` → `bits_per_second`, `rtt`, `snd_cwnd`

Jain's fairness index for a pair is `(x1 + x2)^2 / (2 * (x1^2 + x2^2))`, where x is throughput.
1.0 means a perfectly even split, 0.5 means one flow got everything. The single-flow plots also
show the Mathis model for Reno, MSS/RTT × 1.22/√p, as a reference.

## Packet capture

`capture/` has a header-only capture from one extra Reno vs BBR run (100 ms base RTT, 0.5% loss),
made with:

```bash
sudo python3 run_experiments.py --mode compete --pairs reno:bbr --delays 50 --losses 0.5 --runs 1 --pcap
```

`python3 capture/pcap_analysis.py` (needs `pip install dpkt matplotlib`) counts retransmissions and
duplicate ACKs per flow and draws `capture/packet_evidence.png`. The `.pcap` file also opens in
Wireshark. It only contains traffic between the emulated hosts (10.0.0.x).

| Flow | Data segments | Retransmissions | Duplicate ACKs | Data delivered |
|---|---|---|---|---|
| Reno | 2,348 | 41 | 248 | 3.4 MB |
| BBR | 21,934 | 321 | 7,627 | 31.6 MB |

## Main results

Single flow, throughput in Mbps (mean of 5 runs):

| Base RTT | Loss | Reno | CUBIC | BBR |
|---|---|---|---|---|
| 20 ms | 0% | 9.50 | 9.53 | 9.42 |
| 20 ms | 2% | 4.00 | 3.68 | 9.42 |
| 100 ms | 0% | 9.43 | 9.45 | 9.25 |
| 100 ms | 0.5% | 1.99 | 2.24 | 9.24 |
| 200 ms | 0.5% | 1.01 | 1.82 | 8.98 |
| 200 ms | 2% | 0.45 | 0.62 | 8.72 |

Competing flows, Jain's fairness index (mean of 5 runs):

| Pair | 20 ms, 0% | 100 ms, 0% | 100 ms, 0.5% |
|---|---|---|---|
| Reno vs Reno | 0.996 | 0.985 | 0.997 |
| CUBIC vs CUBIC | 0.999 | 0.946 | 0.986 |
| BBR vs BBR | 0.995 | 0.993 | 0.964 |
| Reno vs CUBIC | 0.994 | 0.978 | 0.989 |
| Reno vs BBR | 0.587 | 0.736 | 0.639 |
| CUBIC vs BBR | 0.592 | 0.788 | 0.667 |

What we take from it:
- With no random loss, all three use the full link.
- Reno and CUBIC slow down a lot under random loss, and it gets worse as RTT grows. Reno lines up
  closely with the Mathis model (1.99 Mbps measured vs ~2.0 predicted at 100 ms and 0.5% loss).
- BBR barely reacts to random loss and stays near 9 Mbps, but it retransmits more.
- Flows using the same algorithm share fairly. BBR against Reno or CUBIC is very unfair: at 20 ms
  RTT, BBR takes about 8.7 Mbps and leaves the other flow under 1 Mbps.

## Problems we ran into (and how we fixed them)

Getting trustworthy numbers took more work than writing the scripts. Each of these made all three
algorithms look the same until we fixed it:

1. **VirtualBox on top of Hyper-V.** On Windows, VirtualBox was running through Hyper-V
   ("native API" mode), and the VM's timers were too imprecise for tc shaping. Every algorithm
   got stuck around 6 Mbps on a 10 Mbps link. Fix: turn off Memory Integrity and run
   `bcdedit /set hypervisorlaunchtype off`, so VirtualBox uses VT-x directly.
2. **htb and netem on the same interface.** Mininet stacks the rate limiter (htb) and the delay
   (netem) on one interface. htb can only send when netem releases a packet, and it loses sending
   credit while it waits. A 10 Mbps link with 25 ms delay only delivered 5.8 Mbps. Fix: put the
   rate limit and the delay on different links.
3. **TCP Small Queues in a shared kernel.** All Mininet hosts share one Linux kernel, so TSQ saw
   the bottleneck queue as the sender's own queue and wouldn't fill it. `ss -tin` showed Reno
   with cwnd 103 but only 45 packets in flight and 0 retransmissions. netem hands packets off
   when they enter it, so putting the delay on the sender side, *before* the bottleneck, lets the
   router buffer fill like it would on a real network.

After these fixes, a single flow uses about 9.5 Mbps of the 10 Mbps link, and Reno and CUBIC
fill the router buffer the way loss-based TCP should.

## Notes

- Mininet hosts share one kernel, so the algorithm is set per flow with `iperf3 -C`. The script
  checks `sender_tcp_congestion` in each JSON file to confirm the right one was used.
- Offloads (TSO/GSO/GRO) are turned off on the hosts so tc and netem act on real 1500-byte packets.
- The BBR in our kernel is BBR version 1.

## Contributions

- **Kaleb Kebede:** Mininet topology, experiment automation (`run_experiments.py`), VM setup,
  running the full experiment set, and debugging the three emulation problems above.
- **Melvin Sanare:** analysis script (`analyze_results.py`), summary tables, fairness calculations,
  and all the plots.
