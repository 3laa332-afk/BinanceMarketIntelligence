from __future__ import annotations
import json,math
from datetime import UTC,datetime
from pathlib import Path
from typing import Any
import httpx
PROVEN_PATH = Path('data/proven_strategies.json')
async def fetch_hist_klines(symbol:str,interval:str='4h',limit:int=1000)->list[dict[str,float]]:
 url=f'https://api.binance.com/api/v3/klines?symbol={symbol.upper()}&interval={interval}&limit={limit}'
 async with httpx.AsyncClient(timeout=10.0) as cl:
  r=await cl.get(url)
  if r.status_code!=200:return []
  return [{'o':float(k[1]),'h':float(k[2]),'l':float(k[3]),'c':float(k[4]),'v':float(k[5])} for k in r.json()]
def compute_features(cs:list[dict[str,float]])->list[dict[str,Any]]:
 if len(cs)<60:return []
 out,e20,e50,ag,al=[],cs[0]['c'],cs[0]['c'],0.0,0.0
 k20,k50,trs,e20s=2.0/21.0,2.0/51.0,[],[]
 for i,b in enumerate(cs):
  c=b['c'];e20=c*k20+e20*(1-k20);e50=c*k50+e50*(1-k50);e20s.append(e20)
  pc=cs[i-1]['c'] if i>0 else c;tr=max(b['h']-b['l'],abs(b['h']-pc),abs(b['l']-pc));trs.append(tr)
  chg=c-pc;g,ls=max(chg,0.0),max(-chg,0.0)
  ag=(ag*13+g)/14.0 if i>=14 else (ag+g/14.0);al=(al*13+ls)/14.0 if i>=14 else (al+ls/14.0)
  rsi=100.0-(100.0/(1.0+ag/max(al,1e-9)));atr=sum(trs[-14:])/min(len(trs),14)
  w20=[x['c'] for x in cs[max(0,i-19):i+1]];m20=sum(w20)/len(w20)
  sd=math.sqrt(sum((x-m20)**2 for x in w20)/len(w20));bb=(c-(m20-2*sd))/max(4*sd,1e-9)
  v20=sum(x['v'] for x in cs[max(0,i-19):i+1])/len(w20);vr=b['v']/max(v20,1e-9)
  eg=(e20-e50)/max(e50,1e-9)*100.0;r3=(c-cs[max(0,i-3)]['c'])/max(cs[max(0,i-3)]['c'],1e-9)*100.0
  slp=(e20-e20s[max(0,i-5)])/max(e20,1e-9)*100.0
  reg='TRENDING_UP' if (e20>e50 and slp>0.25) else ('TRENDING_DOWN' if (e20<e50 and slp<-0.25) else 'RANGE')
  out.append({'c':c,'h':b['h'],'l':b['l'],'atr':atr,'rsi14':rsi,'ema_gap_pct':eg,'vol_ratio':vr,'bb_pos':bb,'ret_3_pct':r3,'regime':reg})
 return out
def _chk(f:dict[str,Any],rules:list[list[Any]])->bool:
 for r in rules:
  if len(r)!=3:return bool(0)
  k,op,v=str(r[0]),str(r[1]),float(r[2]);val=float(f.get(k,0.0))
  if op=='<' and not (val<v):return bool(0)
  elif op=='<=' and not (val<=v):return bool(0)
  elif op=='>' and not (val>v):return bool(0)
  elif op=='>=' and not (val>=v):return bool(0)
  elif op not in {'<','<=','>','>='}:return bool(0)
 return bool(1)
def backtest_strategy(feats_map:dict[str,list[dict[str,Any]]],st:dict[str,Any])->dict[str,Any]:
    dr=str(st.get('direction','')).lower()
    if dr not in {'bullish','bearish'}:return {'trades':0,'net_r':-99.0}
    reg,rules=str(st.get('regime','ANY')).upper(),st.get('rules') or []
    sl_m,tp_m=max(0.6,min(4.0,float(st.get('sl_atr',1.5)))),max(1.0,min(6.0,float(st.get('tp_atr',2.5))))
    if not rules or tp_m/sl_m<1.3:return {'trades':0,'net_r':-99.0}
    is_rs,oos_rs=[],[]
    for feats in feats_map.values():
        split=int(len(feats)*0.70)
        i=55
        while i<len(feats)-2:
            f=feats[i]
            if (reg=='ANY' or f['regime']==reg) and f['atr']>0 and _chk(f,rules):
                en=f['c']
                sl=en-f['atr']*sl_m if dr=='bullish' else en+f['atr']*sl_m
                tp=en+f['atr']*tp_m if dr=='bullish' else en-f['atr']*tp_m
                stop_pct=max(abs(en-sl)/max(en,1e-9),0.001)
                fee_r=min(0.6,0.002/stop_pct)
                res_r,j=None,i+1
                while j<min(len(feats),i+31):
                    b=feats[j]
                    hs=(b['l']<=sl) if dr=='bullish' else (b['h']>=sl)
                    ht=(b['h']>=tp) if dr=='bullish' else (b['l']<=tp)
                    if hs:res_r=round(-1.0-fee_r,2);break
                    if ht:res_r=round(tp_m/sl_m-fee_r,2);break
                    j+=1
                if res_r is not None:
                    (oos_rs if i>=split else is_rs).append(res_r)
                    i=j+1
                    continue
            i+=1
    def _agg(rs):
        if not rs:return {'trades':0,'wins':0,'win_rate':0,'net_r':0.0,'profit_factor':0.0}
        w=sum(1 for x in rs if x>0)
        gp=sum(x for x in rs if x>0)
        gl=abs(sum(x for x in rs if x<0))
        return {'trades':len(rs),'wins':w,'win_rate':round(w/len(rs)*100),'net_r':round(sum(rs),2),'profit_factor':round(gp/max(gl,0.01),2)}
    out=_agg(is_rs+oos_rs)
    out['oos']=_agg(oos_rs)
    out['is']=_agg(is_rs)
    out['oos_pass']=bool(out['oos']['trades']>=10 and out['oos']['net_r']>0 and out['oos']['profit_factor']>=1.15)
    return out

SEED_STRATS=[{'name':'trend_pullback_long','direction':'bullish','regime':'TRENDING_UP','rules':[['rsi14','<',48],['bb_pos','<',0.45]],'sl_atr':1.4,'tp_atr':2.6},{'name':'oversold_bb_bounce','direction':'bullish','regime':'ANY','rules':[['bb_pos','<',0.12],['rsi14','<',36]],'sl_atr':1.3,'tp_atr':2.4},{'name':'overbought_bb_fade','direction':'bearish','regime':'ANY','rules':[['bb_pos','>',0.88],['rsi14','>',64]],'sl_atr':1.3,'tp_atr':2.4},{'name':'downtrend_rally_short','direction':'bearish','regime':'TRENDING_DOWN','rules':[['rsi14','>',52],['bb_pos','>',0.55]],'sl_atr':1.4,'tp_atr':2.6},{'name':'vol_breakout_long','direction':'bullish','regime':'TRENDING_UP','rules':[['vol_ratio','>',1.5],['ret_3_pct','>',1.2],['rsi14','<',68]],'sl_atr':1.5,'tp_atr':2.8},{'name':'capitulation_snap_long','direction':'bullish','regime':'ANY','rules':[['ret_3_pct','<',-3.5],['rsi14','<',32],['vol_ratio','>',1.4]],'sl_atr':1.4,'tp_atr':2.6}]
async def discover_and_test_strategies(runtime=None,symbols=('BTCUSDT','ETHUSDT','SOLUSDT'))->list[dict[str,Any]]:
 fm={}
 for s in symbols:
  ks=await fetch_hist_klines(s,'4h',1000)
  fs=compute_features(ks)
  if fs:fm[s]=fs
 if not fm:return []
 cands=list(SEED_STRATS)+_search_pool()
 ai=getattr(runtime,'ai_client',None)
 if ai is not None and hasattr(ai,'ask_json'):
  try:
   pr='ابتكر 4 استراتيجيات تداول جديدة بصيغة JSON: {strategies:[{name,direction(bullish/bearish),regime(TRENDING_UP/TRENDING_DOWN/RANGE/ANY),rules:[[rsi14|ema_gap_pct|vol_ratio|bb_pos|ret_3_pct,<|>,num]],sl_atr:1.4,tp_atr:2.6}]}'
   rs=await ai.ask_json(pr)
   if isinstance(rs,dict):cands.extend([x for x in (rs.get('strategies') or []) if isinstance(x,dict)])
  except Exception:pass
 prov=[]
 for st in cands:
  m=backtest_strategy(fm,st)
  if m['trades']>=10 and m['net_r']>=2.0 and m['profit_factor']>=1.35:prov.append({**st,'backtest':m})
 prov.sort(key=lambda x:x['backtest']['net_r'],reverse=bool(1))
 PROVEN_PATH.parent.mkdir(parents=bool(1),exist_ok=bool(1));PROVEN_PATH.write_text(json.dumps({'updated_at':datetime.now(UTC).isoformat(),'strategies':prov[:8]},ensure_ascii=bool(0),indent=2),encoding='utf-8')
 return prov[:8]
def _search_pool()->list[dict[str,Any]]:
 out=[]
 for sl,tp in ((1.3,2.6),(1.5,3.0),(1.8,3.2)):
  for rh in (48,55,62,68):
   for bp in (0.5,0.7,0.85):
    out.append({'name':f'bear_rally_r{rh}_b{bp}_{sl}_{tp}','direction':'bearish','regime':'TRENDING_DOWN','rules':[['rsi14','>',rh],['bb_pos','>',bp]],'sl_atr':sl,'tp_atr':tp})
    out.append({'name':f'range_fade_r{rh}_b{bp}_{sl}_{tp}','direction':'bearish','regime':'RANGE','rules':[['rsi14','>',rh],['bb_pos','>',bp]],'sl_atr':sl,'tp_atr':tp})
  for rl in (30,38,45,52):
   for bp in (0.15,0.3,0.5):
    out.append({'name':f'bull_dip_r{rl}_b{bp}_{sl}_{tp}','direction':'bullish','regime':'TRENDING_UP','rules':[['rsi14','<',rl],['bb_pos','<',bp]],'sl_atr':sl,'tp_atr':tp})
    out.append({'name':f'range_bnc_r{rl}_b{bp}_{sl}_{tp}','direction':'bullish','regime':'RANGE','rules':[['rsi14','<',rl],['bb_pos','<',bp]],'sl_atr':sl,'tp_atr':tp})
  for vr in (1.3,1.7):
   out.append({'name':f'momo_bd_v{vr}_{sl}_{tp}','direction':'bearish','regime':'ANY','rules':[['vol_ratio','>',vr],['ret_3_pct','<',-1.5],['ema_gap_pct','<',-0.5]],'sl_atr':sl,'tp_atr':tp})
   out.append({'name':f'momo_bo_v{vr}_{sl}_{tp}','direction':'bullish','regime':'ANY','rules':[['vol_ratio','>',vr],['ret_3_pct','>',1.5],['ema_gap_pct','>',0.5]],'sl_atr':sl,'tp_atr':tp})
 return out
def match_live_strategies(candles:list[dict[str,Any]])->str:
 cs=[{'o':float(c.get('open',c.get('o',0))),'h':float(c.get('high',c.get('h',0))),'l':float(c.get('low',c.get('l',0))),'c':float(c.get('close',c.get('c',0))),'v':float(c.get('volume',c.get('v',1)))} for c in (candles or [])]
 fs=compute_features(cs)
 if not fs:return ''
 f=fs[-1];reg=f['regime']
 pts=[f'نظام السوق: {reg} (RSI={f['rsi14']:.1f}, BB={f['bb_pos']:.2f}, ATR={f['atr']:.4g})']
 try:
  if PROVEN_PATH.exists():
   sts=json.loads(PROVEN_PATH.read_text(encoding='utf-8')).get('strategies') or []
   hits=[f'{s['name']}({s['direction']}, WR {s['backtest']['win_rate']}%, {s['backtest']['net_r']:+.1f}R)' for s in sts if s.get('regime') in {'ANY',reg} and _chk(f,s.get('rules') or [])]
   if hits:pts.append('تطابق حي الآن مع استراتيجيات مثبتة: '+' | '.join(hits[:2]))
   elif sts:t=sts[0];pts.append(f'أعلى استراتيجية مثبتة: {t['name']} ({t['regime']}, {t['backtest']['net_r']:+.1f}R)')
 except Exception:pass
 return ' | '.join(pts)
