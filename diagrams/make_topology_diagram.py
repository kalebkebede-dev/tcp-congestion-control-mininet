# Draws diagrams/topology.png (run from the repo root): python3 diagrams/make_topology_diagram.py
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch

SURFACE='#fcfcfb'; INK='#0b0b0b'; INK2='#52514e'; MUTED='#898781'
HOST='#e8f0fb'; HOSTE='#2a78d6'; SW='#eeedf9'; SWE='#6250d6'; NE='#eb6834'; BN='#1baf7a'
fig, ax = plt.subplots(figsize=(13, 5.6), dpi=200)
fig.patch.set_facecolor(SURFACE); ax.set_facecolor(SURFACE)
ax.set_xlim(0, 13); ax.set_ylim(0, 5.6); ax.axis('off')

def box(x, y, w, h, title, sub, fc, ec):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle='round,pad=0.02,rounding_size=0.12',
                                fc=fc, ec=ec, lw=1.8))
    ax.text(x + w/2, y + h*0.62, title, ha='center', va='center', fontsize=13, weight='bold', color=INK)
    ax.text(x + w/2, y + h*0.28, sub, ha='center', va='center', fontsize=9, color=INK2)

# hosts and switches
box(0.3, 3.55, 1.7, 1.0, 'h1', 'sender\n10.0.0.1', HOST, HOSTE)
box(0.3, 0.85, 1.7, 1.0, 'h2', 'sender\n10.0.0.2', HOST, HOSTE)
box(4.0, 2.15, 1.4, 1.2, 's1', 'OVS bridge', SW, SWE)
box(8.3, 2.15, 1.4, 1.2, 's2', 'OVS bridge', SW, SWE)
box(11.0, 3.55, 1.7, 1.0, 'h3', 'receiver\n10.0.0.3', HOST, HOSTE)
box(11.0, 0.85, 1.7, 1.0, 'h4', 'receiver\n10.0.0.4', HOST, HOSTE)

def line(x1, y1, x2, y2, color, lw):
    ax.plot([x1, x2], [y1, y2], color=color, lw=lw, solid_capstyle='round', zorder=0)

# sender access links (delay)
line(2.0, 4.05, 4.0, 3.0, NE, 3)
line(2.0, 1.35, 4.0, 2.5, NE, 3)
ax.text(2.55, 4.0, 'netem delay d\n(both directions)', fontsize=9, color=NE, ha='left', va='bottom')
ax.text(2.55, 1.3, 'netem delay d\n(both directions)', fontsize=9, color=NE, ha='left', va='top')
# bottleneck
line(5.4, 2.75, 8.3, 2.75, BN, 7)
ax.text(6.85, 3.15, 'Bottleneck s1 → s2', ha='center', fontsize=11.5, weight='bold', color=INK)
ax.text(6.85, 2.25, 'htb 10 Mbps · buffer = 1 BDP\nnetem random loss p (data direction only)',
        ha='center', va='top', fontsize=9, color=INK2)
# receiver access links (plain)
line(9.7, 3.0, 11.0, 4.05, MUTED, 2)
line(9.7, 2.5, 11.0, 1.35, MUTED, 2)
ax.text(10.05, 3.75, 'no shaping', fontsize=8.5, color=MUTED, rotation=37)

# data direction arrow
ax.add_patch(FancyArrowPatch((5.6, 4.6), (8.1, 4.6), arrowstyle='-|>', mutation_scale=16,
                             color=INK2, lw=1.4))
ax.text(6.85, 4.75, 'data', ha='center', fontsize=9, color=INK2)
ax.add_patch(FancyArrowPatch((8.1, 4.25), (5.6, 4.25), arrowstyle='-|>', mutation_scale=16,
                             color=MUTED, lw=1.2, ls='--'))
ax.text(6.85, 4.0, 'ACKs', ha='center', fontsize=9, color=MUTED, va='top')

# measurement notes
ax.text(1.15, 5.15, 'iperf3 client (-C reno|cubic|bbr)', ha='center', fontsize=9, color=HOSTE)
ax.text(11.85, 5.15, 'iperf3 server (5201 / 5202)', ha='center', fontsize=9, color=HOSTE)
ax.text(4.7, 1.75, 'tcpdump here\n(--pcap)', ha='center', va='top', fontsize=8.5, color=SWE)
ax.text(6.85, 0.3, 'Base RTT = 2d  ·  d = 10, 50, 100 ms  →  RTT = 20, 100, 200 ms  ·  p = 0, 0.5, 2%',
        ha='center', fontsize=10, color=INK)
fig.savefig('diagrams/topology.png', bbox_inches='tight', facecolor=SURFACE)
