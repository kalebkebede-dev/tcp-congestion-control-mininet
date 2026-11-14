#!/usr/bin/env python3
"""
Run TCP congestion-control experiments (Reno / CUBIC / BBR) over the dumbbell.

Run inside the Mininet VM, as root:

  sudo python3 run_experiments.py --check                 # sanity check (~1 min)
  sudo python3 run_experiments.py --mode single           # single-flow set
  sudo python3 run_experiments.py --mode compete \
       --delays 10 50 --losses 0 0.5                       # competing-flow set

Output layout:
  results/<mode>/bw<B>_d<D>_l<L>/<label>_run<N>_<flow>.json   (iperf3 JSON)
  results/<mode>/bw<B>_d<D>_l<L>/<label>_run<N>.pcap          (with --pcap)
  results/manifest.csv                                         (one row per flow)
"""

import argparse
import csv
import itertools
import json
import os
import random
import subprocess
import sys
import time

from mininet.net import Mininet
from mininet.node import OVSBridge
from mininet.link import TCLink
from mininet.log import setLogLevel
from mininet.clean import cleanup

from dumbbell_topo import Dumbbell, queue_packets

ALGOS = ['reno', 'cubic', 'bbr']
DEFAULT_PAIRS = ['reno:reno', 'cubic:cubic', 'bbr:bbr',
                 'reno:cubic', 'reno:bbr', 'cubic:bbr']

# (sender, receiver, iperf3 port) for flow 1 and flow 2
FLOW_PATHS = [('h1', 'h3', 5201), ('h2', 'h4', 5202)]

MANIFEST_FIELDS = ['mode', 'bw_mbps', 'delay_ms', 'base_rtt_ms', 'loss_pct',
                   'buffer_bdp', 'queue_pkts', 'run', 'label', 'flow',
                   'algo', 'sender', 'receiver', 'json_file', 'ok', 'error']


# --------------------------------------------------------------------------
# Setup helpers
# --------------------------------------------------------------------------

def ensure_algorithms(algos):
    """Load BBR and make sure every algorithm we need is available."""
    subprocess.run(['modprobe', 'tcp_bbr'], check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with open('/proc/sys/net/ipv4/tcp_available_congestion_control') as f:
        available = f.read().split()
    missing = [a for a in algos if a not in available]
    if missing:
        sys.exit('Missing congestion control algorithm(s): %s\n'
                 'Available: %s\nTry: sudo modprobe tcp_%s'
                 % (missing, available, missing[0]))
    print('Available congestion control:', ' '.join(available))


def build_net(bw, delay_ms, loss, buffer_bdp):
    topo = Dumbbell(bw=bw, delay_ms=delay_ms, loss=loss, buffer_bdp=buffer_bdp)
    # OVSBridge + no controller = plain learning switches, nothing extra to run.
    net = Mininet(topo=topo, switch=OVSBridge, link=TCLink,
                  controller=None, autoSetMacs=True)
    net.start()

    # Turn off segmentation/receive offloads on hosts so tc/netem see real
    # 1500-byte packets (offloads make shaping + loss behave unrealistically).
    for h in net.hosts:
        for intf in h.intfList():
            h.cmd('ethtool -K %s tso off gso off gro off >/dev/null 2>&1' % intf.name)
    return net


def bottleneck_intf(net):
    """Name of s1's interface on the s1-s2 link (good place to capture)."""
    link = net.linksBetween(net.get('s1'), net.get('s2'))[0]
    return link.intf1.name if link.intf1.node.name == 's1' else link.intf2.name


def start_servers(net):
    for _, receiver, port in FLOW_PATHS:
        net.get(receiver).cmd('iperf3 -s -p %d -D' % port)
    time.sleep(1)


# --------------------------------------------------------------------------
# Running flows
# --------------------------------------------------------------------------

def run_flows(net, algos, duration, interval, out_prefix, pcap):
    """
    Start one iperf3 client per algorithm at the same time and wait for all.
    algos = ['cubic'] for single flow, ['reno', 'bbr'] for a competing pair.
    Returns a list of (flow_index, algo, sender, receiver, json_path, ok, err).
    """
    capture = None
    if pcap:
        capture = subprocess.Popen(
            ['tcpdump', '-i', bottleneck_intf(net), '-s', '96', '-w',
             out_prefix + '.pcap'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1)

    procs = []
    for i, algo in enumerate(algos):
        sender, receiver, port = FLOW_PATHS[i]
        dst_ip = net.get(receiver).IP()
        json_path = '%s_flow%d.json' % (out_prefix, i + 1)
        out = open(json_path, 'w')
        cmd = ['iperf3', '-c', dst_ip, '-p', str(port), '-C', algo,
               '-t', str(duration), '-i', str(interval), '-J']
        p = net.get(sender).popen(cmd, stdout=out, stderr=subprocess.STDOUT)
        procs.append((i + 1, algo, sender, receiver, json_path, p, out))

    results = []
    for flow, algo, sender, receiver, json_path, p, out in procs:
        p.wait()
        out.close()
        ok, err = check_iperf_json(json_path, algo)
        results.append((flow, algo, sender, receiver, json_path, ok, err))

    if capture:
        capture.terminate()
        capture.wait()
    return results


def check_iperf_json(path, expected_algo):
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        return False, 'bad json: %s' % e
    if 'error' in data:
        return False, data['error']
    used = data.get('end', {}).get('sender_tcp_congestion')
    if used and used != expected_algo:
        return False, 'asked for %s but sender used %s' % (expected_algo, used)
    return True, ''


def summarize(path):
    """Quick one-line summary for the console (Melvin's script does the real analysis)."""
    with open(path) as f:
        end = json.load(f)['end']
    mbps = end['sum_received']['bits_per_second'] / 1e6
    retx = end['sum_sent'].get('retransmits', 'n/a')
    rtt = end['streams'][0]['sender'].get('mean_rtt')
    rtt_txt = '%.1f ms' % (rtt / 1000.0) if rtt is not None else 'n/a'
    return '%.2f Mbps, %s retx, mean RTT %s' % (mbps, retx, rtt_txt)


# --------------------------------------------------------------------------
# Modes
# --------------------------------------------------------------------------

def check_mode(args):
    """Build one topology, verify delay/loss/bw are applied, try each algorithm."""
    delay = 25
    print('\n=== Sanity check: bw=%s Mbps, one-way delay=%s ms (expect RTT ~%s ms) ==='
          % (args.bw, delay, 2 * delay))
    net = build_net(args.bw, delay, 0.0, args.buffer_bdp)
    try:
        h1, h3 = net.get('h1'), net.get('h3')
        print(h1.cmd('ping -c 5 -i 0.3 %s | tail -2' % h3.IP()))
        start_servers(net)
        os.makedirs('results/check', exist_ok=True)
        for algo in args.algos:
            res = run_flows(net, [algo], 15, 1, 'results/check/%s' % algo, False)
            _, _, _, _, path, ok, err = res[0]
            print('%-6s %s' % (algo, summarize(path) if ok else 'FAILED: ' + err))
        print('\nThroughput should be a bit under %s Mbps for each algorithm.' % args.bw)
    finally:
        net.stop()


def experiment_mode(args):
    if args.mode == 'single':
        items = [[a] for a in args.algos]
    else:
        items = [p.split(':') for p in args.pairs]
    labels = ['-'.join(x) for x in items]

    conditions = list(itertools.product(args.delays, args.losses))
    total = len(conditions) * len(items) * args.runs
    est_min = total * (args.duration + args.gap + 2) / 60.0
    print('\n%d conditions x %d %s x %d runs = %d experiments (~%.0f min)'
          % (len(conditions), len(items),
             'algorithms' if args.mode == 'single' else 'pairs',
             args.runs, total, est_min))

    os.makedirs('results', exist_ok=True)
    manifest_path = 'results/manifest.csv'
    new_file = not os.path.exists(manifest_path)
    manifest = open(manifest_path, 'a', newline='')
    writer = csv.DictWriter(manifest, fieldnames=MANIFEST_FIELDS)
    if new_file:
        writer.writeheader()

    rng = random.Random(args.seed)
    done = 0
    try:
        for delay, loss in conditions:
            q = queue_packets(args.bw, delay, args.buffer_bdp)
            cond = 'bw%s_d%s_l%s' % (args.bw, delay, loss)
            outdir = os.path.join('results', args.mode, cond)
            os.makedirs(outdir, exist_ok=True)
            print('\n=== %s | base RTT %s ms | queue %d pkts ===' % (cond, 2 * delay, q))

            net = build_net(args.bw, delay, loss, args.buffer_bdp)
            try:
                start_servers(net)
                for run in range(1, args.runs + 1):
                    # Shuffle order each round so no algorithm always runs first/last.
                    order = list(zip(labels, items))
                    rng.shuffle(order)
                    for label, algos in order:
                        prefix = os.path.join(outdir, '%s_run%d' % (label, run))
                        results = run_flows(net, algos, args.duration, args.interval,
                                            prefix, args.pcap)
                        done += 1
                        for flow, algo, snd, rcv, path, ok, err in results:
                            writer.writerow(dict(
                                mode=args.mode, bw_mbps=args.bw, delay_ms=delay,
                                base_rtt_ms=2 * delay, loss_pct=loss,
                                buffer_bdp=args.buffer_bdp, queue_pkts=q, run=run,
                                label=label, flow=flow, algo=algo, sender=snd,
                                receiver=rcv, json_file=path, ok=ok, error=err))
                            print('[%d/%d] %-12s run%d flow%d %-6s %s'
                                  % (done, total, label, run, flow, algo,
                                     summarize(path) if ok else 'FAILED: ' + err))
                        manifest.flush()
                        time.sleep(args.gap)
            finally:
                net.stop()
    finally:
        manifest.close()
    print('\nDone. Results in results/, index in %s' % manifest_path)


# --------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--check', action='store_true', help='run the sanity check only')
    ap.add_argument('--mode', choices=['single', 'compete'], default='single')
    ap.add_argument('--algos', nargs='+', default=ALGOS)
    ap.add_argument('--pairs', nargs='+', default=DEFAULT_PAIRS,
                    help='competing pairs as algoA:algoB (compete mode)')
    ap.add_argument('--bw', type=float, default=10, help='bottleneck Mbps')
    ap.add_argument('--delays', nargs='+', type=float, default=[10, 50, 100],
                    help='one-way delays in ms (RTT = 2x)')
    ap.add_argument('--losses', nargs='+', type=float, default=[0, 0.5, 2],
                    help='forward-path loss in percent')
    ap.add_argument('--buffer-bdp', type=float, default=1.0,
                    help='router buffer as a multiple of BDP')
    ap.add_argument('--runs', type=int, default=5)
    ap.add_argument('--duration', type=int, default=30, help='seconds per flow')
    ap.add_argument('--interval', type=float, default=0.5, help='iperf3 report interval (s)')
    ap.add_argument('--gap', type=float, default=2, help='pause between experiments (s)')
    ap.add_argument('--pcap', action='store_true', help='capture headers on the bottleneck')
    ap.add_argument('--seed', type=int, default=455)
    args = ap.parse_args()

    if os.geteuid() != 0:
        sys.exit('Run with sudo (Mininet needs root).')

    needed = set(args.algos)
    if args.mode == 'compete' and not args.check:
        needed = {a for p in args.pairs for a in p.split(':')}
    ensure_algorithms(sorted(needed))

    setLogLevel('warning')
    cleanup()  # clear leftovers from any previous crashed run (same as `mn -c`)

    if args.check:
        check_mode(args)
    else:
        experiment_mode(args)


if __name__ == '__main__':
    main()
