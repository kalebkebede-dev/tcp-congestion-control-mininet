#!/usr/bin/env python3
r"""
Dumbbell topology with one configurable bottleneck link.

    h1 --(delay)--\                                     /--- h3
                   s1 ====== bottleneck (bw, buffer) == s2
    h2 --(delay)--/                                     \--- h4

h1, h2 = senders      h3, h4 = receivers      data flows s1 -> s2

Why the delay is on the SENDER links, separate from the bottleneck:
  1. If the rate limiter (htb) and the delay (netem) share one interface, htb
     can only send when netem has a packet whose delay is over, and it loses
     sending credit while waiting (we measured ~5.8 Mbps on a 10 Mbps link).
  2. Mininet hosts share one Linux kernel. Linux "TCP Small Queues" (TSQ)
     stops a sender from piling packets into a queue it still "owns", and
     without a handoff the bottleneck queue counts as the sender's own. Then
     Reno/CUBIC never fill the router buffer (we saw cwnd 103 but only 45
     packets in flight, 0 retransmissions). A netem delay hands each packet
     off (orphans it) when it enters, so putting the delay BEFORE the
     bottleneck lets the router buffer fill like a real one.

  - Sender access links h1/h2 <-> s1: propagation delay (both directions)
  - Bottleneck s1 -> s2: rate limit + router buffer + random loss (forward only)

Settings:
  bw         bottleneck rate in Mbps
  delay_ms   ONE-WAY delay (applied on both directions) -> base RTT = 2 * delay_ms
  loss       random loss % on the data direction only, so ACKs aren't dropped
  buffer_bdp bottleneck buffer size as a multiple of the bandwidth-delay product
"""

import math

from mininet.topo import Topo
from mininet.link import TCLink

PACKET_BITS = 1500 * 8


def bdp_packets(bw_mbps, delay_ms):
    """Bandwidth-delay product in full-size packets (uses the base RTT)."""
    rtt_s = 2 * delay_ms / 1000.0
    return bw_mbps * 1e6 * rtt_s / PACKET_BITS


def queue_packets(bw_mbps, delay_ms, buffer_bdp=1.0, floor=10):
    """Bottleneck buffer in packets = buffer_bdp x BDP (at least `floor`)."""
    return max(floor, math.ceil(buffer_bdp * bdp_packets(bw_mbps, delay_ms)))


class Dumbbell(Topo):
    def build(self, bw=10, delay_ms=10, loss=0.0, buffer_bdp=1.0):
        q = queue_packets(bw, delay_ms, buffer_bdp)
        delay = '%sms' % delay_ms

        s1 = self.addSwitch('s1')
        s2 = self.addSwitch('s2')

        h1 = self.addHost('h1', ip='10.0.0.1/24')
        h2 = self.addHost('h2', ip='10.0.0.2/24')
        h3 = self.addHost('h3', ip='10.0.0.3/24')
        h4 = self.addHost('h4', ip='10.0.0.4/24')

        # Sender access links: delay only (data direction on the host side,
        # ACK direction on the switch side). netem's default 1000-packet limit
        # is far more than the packets in flight, so it never drops anything.
        for h in (h1, h2):
            self.addLink(h, s1, cls=TCLink,
                         params1=dict(delay=delay), params2=dict(delay=delay))

        # Receiver access links: no shaping.
        self.addLink(h3, s2)
        self.addLink(h4, s2)

        # Bottleneck. params1 = s1's side (egress toward s2 = data direction),
        # params2 = s2's side (egress toward s1 = ACK direction).
        self.addLink(
            s1, s2, cls=TCLink,
            params1=dict(bw=bw, loss=loss, max_queue_size=q),
            params2=dict(bw=bw, max_queue_size=q),
        )


# Lets you run:  sudo mn --custom dumbbell_topo.py --topo dumbbell --switch ovsbr --controller none --link tc
topos = {'dumbbell': Dumbbell}
