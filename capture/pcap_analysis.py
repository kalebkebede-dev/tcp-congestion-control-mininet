#!/usr/bin/env python3
"""
Packet-level look at our Reno vs BBR capture (100 ms base RTT, 0.5% loss).

The capture was taken on s1's bottleneck interface with run_experiments.py --pcap, so we see
data packets after the bottleneck and the ACKs coming back. Packets dropped by netem never show
up, so a "retransmission" here is a segment whose sequence number is below the highest one we
already saw (the same rule Wireshark uses). A duplicate ACK is an ACK with the same number as
the previous ACK for that flow.

Usage: pip install dpkt matplotlib; python3 capture/pcap_analysis.py
Writes capture/pcap_stats.json and capture/packet_evidence.png
"""
import dpkt, socket, collections, json, sys
import matplotlib; matplotlib.use('Agg')
import matplotlib.pyplot as plt
import os
HERE=os.path.dirname(os.path.abspath(__file__))
P=os.path.join(HERE,'reno-bbr_run1.pcap')
FLOWS={('10.0.0.1',43934):'Reno',('10.0.0.2',54808):'BBR'}
data=collections.defaultdict(list); acks=collections.defaultdict(list); t0=None
for ts,buf in dpkt.pcap.Reader(open(P,'rb')):
    if t0 is None: t0=ts
    ip=dpkt.ethernet.Ethernet(buf).data
    if not isinstance(ip,dpkt.ip.IP) or not isinstance(ip.data,dpkt.tcp.TCP): continue
    t=ip.data; src=(socket.inet_ntoa(ip.src),t.sport); dst=(socket.inet_ntoa(ip.dst),t.dport)
    plen=ip.len-ip.hl*4-t.off*4
    if src in FLOWS and plen>0: data[FLOWS[src]].append((ts-t0,t.seq,plen))
    elif dst in FLOWS and plen==0: acks[FLOWS[dst]].append((ts-t0,t.ack,t.win))
stats={}
for name in ('Reno','BBR'):
    d=data[name]; base=d[0][1]
    hi=0; retx=[]; rel=[]
    for ts,seq,l in d:
        s=(seq-base)%(1<<32)
        if s+l<=hi: retx.append((ts,s))
        hi=max(hi,s+l); rel.append((ts,s))
    a=acks[name]; ab=[((ts),(ack-base)%(1<<32)) for ts,ack,w in a]
    dup=0; prev=None; dupev=[]
    for ts,ack in ab:
        if ack==prev: dup+=1; dupev.append((ts,ack))
        prev=ack
    # throughput from last ack
    stats[name]=dict(data_pkts=len(d),retransmissions=len(retx),dup_acks=dup,acks=len(a),
                     acked_MB=round(max(x[1] for x in ab)/1e6,2))
    globals()[name]=(rel,retx,ab,dupev)
print(json.dumps(stats,indent=1))
json.dump(stats,open(os.path.join(HERE,'pcap_stats.json'),'w'),indent=1)

SURF='#fcfcfb'; C={'Reno':'#2a78d6','BBR':'#1baf7a'}
plt.rcParams.update({'font.size':11})
fig,axs=plt.subplots(1,2,figsize=(14,5),dpi=170,gridspec_kw={'width_ratios':[1,1.15]})
fig.patch.set_facecolor(SURF)
ax=axs[0]; ax.set_facecolor(SURF)
for name in ('BBR','Reno'):
    rel,retx,ab,dupev=globals()[name]
    ax.plot([x[0] for x in ab],[x[1]/1e6 for x in ab],color=C[name],lw=2,label='%s (data ACKed)'%name)
ax.set_xlabel('Time (s)'); ax.set_ylabel('Data acknowledged (MB)')
ax.set_title('Whole run from the capture: Reno vs BBR, 100 ms, 0.5% loss')
ax.legend(frameon=False); ax.grid(alpha=.3)
for s in ('top','right'): ax.spines[s].set_visible(False)
# zoom on a Reno loss event: pick a retransmission after 5s with dup acks before it
rel,retx,ab,dupev=Reno
ev=[r for r in retx if r[0]>5][0]
t1,t2=ev[0]-0.35,ev[0]+0.45
ax=axs[1]; ax.set_facecolor(SURF)
z=[r for r in rel if t1<=r[0]<=t2]; ax.scatter([r[0] for r in z],[r[1]/1e3 for r in z],s=10,color=C['Reno'],label='Data segment (seen at the bottleneck)',zorder=3)
za=[a for a in ab if t1<=a[0]<=t2]; ax.step([a[0] for a in za],[a[1]/1e3 for a in za],where='post',color='#52514e',lw=1.5,label='Cumulative ACK')
zd=[a for a in dupev if t1<=a[0]<=t2]; ax.scatter([a[0] for a in zd],[a[1]/1e3 for a in zd],marker='x',s=28,color='#c4501f',label='Duplicate ACK (%d here)'%len(zd),zorder=4)
zr=[r for r in retx if t1<=r[0]<=t2]; ax.scatter([r[0] for r in zr],[r[1]/1e3 for r in zr],marker='o',s=90,facecolors='none',edgecolors='#c4501f',lw=2,label='Retransmission',zorder=5)
ax.set_xlabel('Time (s)'); ax.set_ylabel('Reno sequence number (KB)')
ax.set_title('Zoom: one Reno loss and fast retransmit')
ax.legend(frameon=False,loc='upper left',fontsize=9.5); ax.grid(alpha=.3)
for s in ('top','right'): ax.spines[s].set_visible(False)
fig.tight_layout(); fig.savefig(os.path.join(HERE,'packet_evidence.png'),facecolor=SURF)
print('zoom window',round(t1,2),round(t2,2),'dups',len(zd),'retx',len(zr))
