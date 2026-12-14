#!/usr/bin/env python3
"""Grade betting-app prop lines with the site's stats model and the 2026 market-archive rules.
Usage: python3 scripts/grade-lines.py LINES_FILE [season week]   (needs: pip install playwright)
LINES_FILE: one prop per line, `Name|stat|line|overPricePct|underPricePct` (use 0 for a side the app does not offer).
stats: pass_yds pass_td cmp pass_att rush_yds rush_att rec rec_yds any_td rr (rush+rec yds) pr (pass+rush yds)
Prints model chance, blended chance (25% model + 75% app price) and the archive verdict for that side:
on 1,659 archived market lines (2026 wk4-6, 11-12) the model's Over calls beat the price on yards/receptions/attempts
(pass yds 70% vs 49% priced, rec 63% vs 49%, rush yds 58% vs 47%, rec yds 55% vs 47%), its Under calls on those
stats had no edge, and TD / pass-TD Unders beat the price (any TD went Over 23% vs 30% priced; pass TDs 36% vs 49%).
"""
import functools, glob, http.server, json, os, sys, threading
from playwright.sync_api import sync_playwright
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
args=sys.argv[1:]
if not args: sys.exit(__doc__)
L=[l.strip().split('|') for l in open(args[0]) if l.strip() and not l.startswith('#')]
JS="""([L,S,WK])=>{const W=weekProjections(S,WK);const out=[];
for(const [name,stat,ln,po,pu] of L){const line=+ln;const n=normName(name);const P=W.rows.find(x=>normName(x.name)===n);if(!P){out.push({name,miss:1});continue}
 let q,h,hh=null,proj;const l10=P.b.rows.slice(-10);
 if(stat==='pr'){proj=P.proj.pass_yds+P.proj.rush_yds;const sd=Math.max(Math.hypot(P.b.sd.pass_yds||0,P.b.sd.rush_yds||0),.2*proj,1);q=1-normCdf((line-proj)/sd);h=l10.filter(r=>r.pass_yds+r.rush_yds>line).length+'/'+l10.length;hh=null}
 else if(stat==='rr'){proj=P.proj.rush_yds+P.proj.rec_yds;const sd=Math.max(Math.hypot(P.b.sd.rush_yds||0,P.b.sd.rec_yds||0),.25*proj,1);q=1-normCdf((line-proj)/sd);h=l10.filter(r=>r.rush_yds+r.rec_yds>line).length+'/'+l10.length;
   hh=P.hist.length?P.hist.filter(r=>r.rush_yds+r.rec_yds>line).length+'/'+P.hist.length:null}
 else if(stat==='rush_att'||stat==='pass_td'||stat==='cmp'||stat==='pass_att'){proj=P.proj[stat];const sd=Math.max(P.b.sd[stat]||0,.25*proj,stat==='pass_td'?.8:1);q=stat==='pass_td'?poisOver(Math.max(proj,.01),line):1-normCdf((line-proj)/sd);h=l10.filter(r=>r[stat]>line).length+'/'+l10.length;hh=P.hist.length?P.hist.filter(r=>r[stat]>line).length+'/'+P.hist.length:null}
 else{const g=gradeLine({stat,line},P);q=g.pOver;proj=stat==='any_td'?P.proj.rush_td+P.proj.rec_td:P.proj[stat];h=g.hit==null?null:Math.round(g.hit*g.l10n)+'/'+g.l10n;hh=g.hh==null?null:g.hh+'/'+P.hist.length;if(stat==='any_td'){h=l10.filter(r=>r.rush_td+r.rec_td>0).length+'/'+l10.length}}
 out.push({name:P.name,team:P.team,opp:P.opp,stat,line,po:+po,pu:+pu,q,proj,h,hh,status:P.status||''})}
return out}"""
class Q(http.server.SimpleHTTPRequestHandler):
    def log_message(self,*a):pass
    def handle(self):
        try: super().handle()
        except (BrokenPipeError, ConnectionResetError): pass
srv=http.server.ThreadingHTTPServer(("127.0.0.1",0),functools.partial(Q,directory=ROOT))
threading.Thread(target=srv.serve_forever,daemon=True).start()
with sync_playwright() as p:
    exe=sorted(glob.glob("/opt/pw-browsers/chromium-*/chrome-linux*/chrome"))
    b=p.chromium.launch(**({"executable_path":exe[-1]} if exe else {}));pg=b.new_page()
    pg.goto(f"http://127.0.0.1:{srv.server_address[1]}/index.html")
    pg.wait_for_function("typeof weekProjections==='function' && typeof WP!=='undefined' && WP && WP.rows.length>0",timeout=180000)
    if len(args)>=3: S,WK=int(args[1]),int(args[2])
    else: S,WK=pg.evaluate("[WP.season||+$('#pSeason').value, WP.week||+$('#pWeek').value]")
    r=pg.evaluate(JS,[L,S,WK]);b.close()
srv.shutdown()
TD={'any_td','pass_td'}
def verdict(x,side,edge):
    st=x['stat']
    if st in TD: return 'PLAY (TD Under: archive edge)' if side=='Under' and edge>0 else ('skip (TD Overs lose to the price)' if side=='Over' else 'fair')
    if side=='Over': return 'PLAY (model Over: archive edge)' if edge>0 else 'fair'
    if st in ('rush_att','rr'): return 'PLAY (rush-att / rush+rec Unders: archive Over 42-43% vs 48-49% priced when model says Under)' if edge>0 else 'fair'
    return 'skip (model Unders on yards/catches/attempts had no edge)'
rows=[]
for x in r:
    if x.get('miss'): print('MISSING',x['name']);continue
    q=x['q']
    for side,mp,pr in (('Over',q,x['po']),('Under',1-q,x['pu'])):
        if not pr: continue
        bl=.25*mp*100+.75*pr; rows.append((bl-pr+ (mp*100-pr)*.0,side,x,mp,pr,bl))
best={}
for t in rows:
    k=(t[2]['name'],t[2]['stat'],t[2]['line'])
    if k not in best or t[0]>best[k][0]: best[k]=t
for e,side,x,mp,pr,bl in sorted(best.values(),key=lambda t:-t[0]):
    print(f"{e:+5.1f} {side:5} {x['name']} ({x['team']} vs {x['opp']}) {x['stat']} {x['line']} | model {mp*100:.0f}% blend {bl:.0f}% price {pr}% | proj {(x['proj'] or 0):.1f} | last10 over {x['h']} | vs opp {x['hh']} {x['status']} -> {verdict(x,side,mp*100-pr)}")
