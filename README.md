# TCP Congestion Control in Mininet: Reno vs CUBIC vs BBR

CptS 455 (Intro to Computer Networks and Security) final project at Washington State University.
Kaleb Kebede & Melvin Sanare.

We compare three TCP congestion control algorithms, Reno (our baseline), CUBIC, and BBR, over
an emulated bottleneck link in Mininet. We vary the delay and random packet loss and look at
throughput, RTT, retransmissions, and fairness when flows share the same bottleneck.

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

## Setup (Ubuntu VM)

```bash
sudo apt install -y mininet openvswitch-switch iperf3 tcpdump ethtool
sudo systemctl enable --now openvswitch-switch
sudo modprobe tcp_bbr
sysctl net.ipv4.tcp_available_congestion_control   # should list reno cubic bbr
```

## Running

```bash
sudo python3 run_experiments.py --check          # quick check: RTT + each algorithm works
sudo python3 run_experiments.py --mode single    # 9 conditions x 3 algorithms x 5 runs (~75 min)
sudo python3 run_experiments.py --mode compete --delays 10 50 --losses 0 0.5   # (~65 min)
```

- `--runs 1 --duration 10` for a quick trial run
- `--pcap` saves header-only captures from the bottleneck for Wireshark
- If a run crashes, run `sudo mn -c` before starting again

## Output format

- `results/manifest.csv`: one row per flow with the settings (bw, delay, base RTT, loss, queue
  size, run, pair label, algorithm) and the path to its iperf3 JSON file
- Fields we use from each iperf3 JSON file:
  - Throughput: `end.sum_received.bits_per_second`
  - Retransmissions: `end.sum_sent.retransmits`
  - RTT in microseconds: `end.streams[0].sender.mean_rtt` / `min_rtt` / `max_rtt`
  - Time series every 0.5 s: `intervals[i].streams[0]` → `bits_per_second`, `rtt`, `snd_cwnd`
- Jain's fairness index for a pair: `(x1 + x2)^2 / (2 * (x1^2 + x2^2))`, where x is throughput.
  1.0 means a perfectly fair split.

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

## Early observations

- With 0.5% loss and a 100 ms RTT, Reno and CUBIC each get only about 2 Mbps. That lines up
  with the Mathis formula, MSS/RTT × 1.22/√p ≈ 2.0 Mbps.
- BBR doesn't treat random loss as congestion, so against Reno or CUBIC it takes about 8 Mbps
  and leaves the other flow with 1–2 Mbps.
- Two BBR flows together overfill the buffer: RTT climbs to about 190 ms (the max is 200 ms)
  with hundreds of retransmissions.

## Files

- `dumbbell_topo.py`: Mininet topology with the configurable bottleneck
- `run_experiments.py`: runs the experiments and saves iperf3 JSON + `manifest.csv`
- `results/`: our raw data from the full run (375 flows, iperf3 JSON for each + `manifest.csv`)
