from __future__ import annotations
import io,re
from datetime import datetime,timezone
from typing import Any
from PIL import Image,ImageDraw
from app.pro_chart_card import _ar,_ft,_fp,_rt,_btc_icon,_warn_tri,CN_A,CN_E,CC,MA,ME
def _pnum(v:Any,lp:float=0.0)->float|None:
 if isinstance(v,(int,float)):return float(v)
 ns=[float(x.replace(',','')) for x in re.findall(r'\d[\d,]*(?:\.\d+)?',str(v or ''))]
 if lp>0:ns=[x for x in ns if lp*0.2<=x<=lp*5.0] or ns
 return sum(ns)/len(ns) if ns else None
def render_trade_cover(report:dict[str,Any],sc:dict[str,Any]|None=None,lm:dict[str,Any]|None=None,lang:str='ar')->bytes:
 sc=sc or {};lg='en' if str(lang).lower().startswith('en') else 'ar';w,h=1600,900
 img=Image.new('RGBA',(w,h),'#060b16');d=ImageDraw.Draw(img)
 for x in range(0,w,64):d.line((x,0,x,h),fill=(20,32,56,90),width=1)
 for y in range(0,h,64):d.line((0,y,w,y),fill=(20,32,56,90),width=1)
 sym=str(report.get('symbol') or 'BTCUSDT').upper();base=sym.removesuffix('USDT');iv=str(report.get('interval') or '4h').upper()
 cs=(report.get('candles') or [])[-40:];lp=float(report.get('last_price') or (cs[-1]['close'] if cs else 0.0))
 bias=str(sc.get('bias') or report.get('trend') or 'neutral').lower();rc=float(sc.get('confidence') or 70);conf=int(rc*100) if rc<=1.0 else int(rc)
 c24=cs[-7] if (iv=='4H' and len(cs)>=7) else (cs[-25] if len(cs)>=25 else (cs[0] if cs else {'open':lp}));chg=((lp-float(c24['open']))/max(float(c24['open']),1e-9))*100 if cs else 0.0
 d.rectangle((0,0,w,98),fill=(9,16,30,250));d.line((0,98,w,98),fill=(56,189,248,120),width=2)
 d.ellipse((24,15,92,83),fill=CC.get(base,'#38bdf8'),outline='#fde047' if base=='BTC' else None,width=2)
 if base=='BTC':_btc_icon(d,58,49)
 else:d.text((58,49),base[:3],fill='#fff',font=_ft(22,True),anchor='mm')
 d.text((110,26),f'{base}/USDT',fill='#f8fafc',font=_ft(38,True))
 d.text((342,30),_ar(CN_A.get(base,base) if lg=='ar' else CN_E.get(base,base),lg),fill='#cbd5e1',font=_ft(30,True))
 bc='#22c55e' if bias=='bullish' else ('#ef4444' if bias=='bearish' else '#eab308')
 btg=('توصية صفقة' if lg=='ar' else 'TRADE SIGNAL')+f' • {iv}'
 d.rounded_rectangle((560,24,790,74),radius=10,fill=(14,34,28,230) if bias=='bullish' else (36,16,24,230),outline=bc,width=2)
 d.text((675,49),_ar(btg,lg),fill=bc,font=_ft(20,True),anchor='mm')
 for bx0,bx1,lbl,val,vcol in ((810,1055,'السعر الحالي' if lg=='ar' else 'Current Price',_fp(lp),'#f8fafc'),(1070,1280,'التغير 24س' if lg=='ar' else '24h Change',f'{chg:+.2f}%','#22c55e' if chg>=0 else '#ef4444')):
  d.rounded_rectangle((bx0,14,bx1,84),radius=10,fill=(15,28,52,230),outline=(56,189,248,95))
  d.text(((bx0+bx1)//2,30),_ar(lbl,lg),fill='#94a3b8',font=_ft(16,True),anchor='mm')
  d.text(((bx0+bx1)//2,62),val,fill=vcol,font=_ft(28,True),anchor='mm')
 nw=datetime.now(timezone.utc);ds=f'{nw.day} {MA[nw.month]} {nw.year}' if lg=='ar' else f'{nw.day} {ME[nw.month]} {nw.year}'
 d.rounded_rectangle((1295,14,1576,84),radius=10,fill=(15,28,52,230),outline=(56,189,248,95))
 d.text((1435,49),_ar(ds,lg),fill='#e2e8f0',font=_ft(22,True),anchor='mm')
 px0,py0,px1,py1=24,118,956,832
 d.rounded_rectangle((px0,py0,px1,py1),radius=14,fill=(10,18,34,242),outline=(56,189,248,85))
 d.text((px0+24,py0+18),_ar('مخطط الصفقة والعائد مقابل المخاطرة' if lg=='ar' else 'Trade Setup & Risk/Reward Map',lg),fill='#e2e8f0',font=_ft(21,True))
 ev=_pnum(sc.get('entry'),lp);tv=_pnum(sc.get('target'),lp);ivv=_pnum(sc.get('invalidation'),lp)
 vals=[float(c0['close']) for c0 in cs]+[v for v in (ev,tv,ivv,lp) if v is not None]
 hi=max(vals) if vals else 1.0;lo=min(vals) if vals else 0.0;pad=max((hi-lo)*0.16,lp*0.008,1e-6);hi+=pad;lo-=pad
 yp=lambda v:int(py1-36-(float(v)-lo)/(hi-lo)*(py1-py0-108))
 ov=Image.new('RGBA',(w,h),(0,0,0,0));od=ImageDraw.Draw(ov)
 if len(cs)>1:
  pts=[(int(px0+28+i*(510/max(len(cs)-1,1))),yp(c0['close'])) for i,c0 in enumerate(cs)]
  od.polygon(pts+[(pts[-1][0],py1-28),(pts[0][0],py1-28)],fill=(56,189,248,38))
  d.line(pts,fill='#38bdf8',width=3)
  d.ellipse((pts[-1][0]-6,pts[-1][1]-6,pts[-1][0]+6,pts[-1][1]+6),fill='#f8fafc',outline='#38bdf8',width=2)
 if ev and tv:od.rectangle((560,min(yp(ev),yp(tv)),836,max(yp(ev),yp(tv))),fill=(34,197,94,55),outline=(34,197,94,210),width=2)
 if ev and ivv:od.rectangle((560,min(yp(ev),yp(ivv)),836,max(yp(ev),yp(ivv))),fill=(239,68,68,55),outline=(239,68,68,210),width=2)
 img=Image.alpha_composite(img,ov);d=ImageDraw.Draw(img)
 lvls=[(tv,'#22c55e','الهدف' if lg=='ar' else 'Target'),(ev,'#38bdf8','الدخول' if lg=='ar' else 'Entry'),(ivv,'#ef4444','الإلغاء' if lg=='ar' else 'Stop')]
 pys=[]
 for v,col,lb in sorted([x for x in lvls if x[0]],key=lambda x:-x[0]):
  yy=yp(v)
  for xx in range(px0+28,836,10):d.line((xx,yy,xx+5,yy),fill=col,width=2)
  for py in pys:
   if abs(yy-py)<40:yy=py+40
  pys.append(yy);d.rounded_rectangle((844,yy-18,948,yy+18),radius=8,fill='#0f172a',outline=col,width=2);d.text((896,yy),_fp(v),fill='#fff',font=_ft(15,True),anchor='mm')
 if ev and tv:
  yt,ye=yp(tv),yp(ev);d.line((698,ye,698,yt),fill='#22c55e',width=3)
  sgn=-1 if yt<ye else 1;d.polygon([(698,yt),(690,yt-sgn*14),(706,yt-sgn*14)],fill='#22c55e')
  dp=abs(tv-ev)/max(ev,1e-9)*100;d.text((766,(ye+yt)//2),f'+{dp:.1f}%',fill='#4ade80',font=_ft(22,True),anchor='mm')
 if ev and ivv:
  yi,ye=yp(ivv),yp(ev);dr=abs(ivv-ev)/max(ev,1e-9)*100;d.text((766,(ye+yi)//2),f'-{dr:.1f}%',fill='#f87171',font=_ft(22,True),anchor='mm')
 sx0,sx1=978,1576;d.rounded_rectangle((sx0,118,sx1,832),radius=14,fill=(10,18,34,242),outline=(56,189,248,85))
 bt=('بيع — اتجاه هابط' if lg=='ar' else 'SHORT — BEARISH') if bias=='bearish' else (('شراء — اتجاه صاعد' if lg=='ar' else 'LONG — BULLISH') if bias=='bullish' else ('محايد' if lg=='ar' else 'NEUTRAL'))
 d.rounded_rectangle((sx0+22,138,sx1-22,248),radius=12,fill=(14,34,28,230) if bias=='bullish' else (36,16,24,230),outline=bc,width=2)
 d.text((sx0+42,156),_ar(bt,lg),fill=bc,font=_ft(26,True))
 d.text((sx1-42,160),f'{conf}%',fill='#f8fafc',font=_ft(26,True),anchor='ra')
 d.rounded_rectangle((sx0+42,208,sx1-42,226),radius=8,fill='#1e293b')
 d.rounded_rectangle((sx0+42,208,sx0+42+int((sx1-sx0-84)*max(0,min(100,conf))/100),226),radius=8,fill=bc)
 kpis=[('منطقة الدخول' if lg=='ar' else 'Entry Zone',str(sc.get('entry') or _fp(ev)),'#38bdf8'),( 'الهدف' if lg=='ar' else 'Target',str(sc.get('target') or _fp(tv)),'#22c55e'),('وقف / الإلغاء' if lg=='ar' else 'Invalidation',str(sc.get('invalidation') or _fp(ivv)),'#ef4444')]
 ry=268
 for lb,vl,cl in kpis:
  d.rounded_rectangle((sx0+22,ry,sx1-22,ry+110),radius=12,fill=(15,26,46,235),outline=(51,65,85,180));d.rounded_rectangle((sx0+22,ry,sx0+30,ry+110),radius=4,fill=cl)
  d.text((sx0+50,ry+16),_ar(lb,lg),fill=cl,font=_ft(18,True));d.text((sx0+50,ry+54),_ar(vl[:34],lg),fill='#f8fafc',font=_ft(28,True));ry+=126
 d.rounded_rectangle((sx0+22,658,sx0+290,796),radius=12,fill=(34,28,14,225),outline='#eab308',width=1)
 d.text((sx0+156,684),_ar('العائد / المخاطرة' if lg=='ar' else 'Risk / Reward',lg),fill='#eab308',font=_ft(18,True),anchor='mm')
 _rr_txt=(f'1:{abs(tv-ev)/abs(ivv-ev):.1f}' if (ev and tv and ivv and abs(ivv-ev)>1e-9) else str(sc.get('risk_reward') or '1:2.0'))
 d.text((sx0+156,742),_rr_txt,fill='#fef08a',font=_ft(34,True),anchor='mm')
 d.rounded_rectangle((sx0+308,658,sx1-22,796),radius=12,fill=(15,26,46,235),outline=(56,189,248,140),width=1)
 d.text((sx0+442,684),_ar('الإطار الزمني' if lg=='ar' else 'Timeframe',lg),fill='#38bdf8',font=_ft(18,True),anchor='mm')
 d.text((sx0+442,742),iv,fill='#f8fafc',font=_ft(34,True),anchor='mm')
 _warn_tri(d,38,864,12);d.text((58,854),_ar('تحليل تعليمي للقراءة فقط وليس نصيحة مالية' if lg=='ar' else 'Informational only, not financial advice',lg),fill='#94a3b8',font=_ft(16))
 d.text((1350,864),_ar('3LAA G • Binance Square',lg),fill='#64748b',font=_ft(16,True),anchor='rm')
 buf=io.BytesIO();img.convert('RGB').save(buf,format='PNG');return buf.getvalue()
