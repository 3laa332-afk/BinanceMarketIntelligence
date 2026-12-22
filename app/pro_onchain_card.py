from __future__ import annotations
import io
from datetime import datetime,timezone
from typing import Any
from PIL import Image,ImageDraw
from app.pro_chart_card import _ar,_ft,_warn_tri,MA,ME
from app.engines.onchain_engine import market_takeaway
def render_onchain_cover(symbol:str,oc:dict[str,Any],lang:str='ar')->bytes:
 lg='en' if str(lang).lower().startswith('en') else 'ar';w,h=1600,900
 img=Image.new('RGBA',(w,h),'#060d18');d=ImageDraw.Draw(img)
 for x in range(0,w,64):d.line((x,0,x,h),fill=(18,34,58,90),width=1)
 for y in range(0,h,64):d.line((0,y,w,y),fill=(18,34,58,90),width=1)
 d.rectangle((0,0,w,96),fill=(9,18,34,250));d.line((0,96,w,96),fill=(45,212,191,130),width=2)
 d.rounded_rectangle((28,18,120,78),radius=10,fill='#0f766e');d.text((74,48),'MKT',fill='#fff',font=_ft(22,True),anchor='mm')
 d.text((138,24),_ar('رادار السوق والأون-تشين' if lg=='ar' else 'Market & On-Chain Radar',lg),fill='#f8fafc',font=_ft(34,True))
 nw=datetime.now(timezone.utc);ds=f'{nw.day} {MA[nw.month]} {nw.year}' if lg=='ar' else f'{nw.day} {ME[nw.month]} {nw.year}'
 d.rounded_rectangle((1280,14,1572,82),radius=10,fill=(15,28,52,230),outline=(45,212,191,95))
 d.text((1426,48),_ar(ds,lg),fill='#e2e8f0',font=_ft(22,True),anchor='mm')
 bp=float(oc.get('btc_price') or 0);bc=float(oc.get('btc_chg_24h') or 0);oi=float(oc.get('oi_b') or 0);fr=float(oc.get('funding_pct') or 0);tls=float(oc.get('top_ls') or 0);tkr=float(oc.get('taker_ratio') or 0)
 sm=float(oc.get('stable_mcap_b') or 0);s24=float(oc.get('stable_24h_m') or 0);tvl=float(oc.get('total_tvl_b') or 0);fee=int(oc.get('btc_fee_sat') or 0)
 d.text((34,114),_ar('أولا: حركة السوق والعقود الآجلة' if lg=='ar' else 'Market & Futures',lg),fill='#38bdf8',font=_ft(22,True))
 p_sub=(f'صعود قوي ({bc:+.2f}%)' if bc>=3 else (f'صعود ({bc:+.2f}%)' if bc>0 else f'هبوط ({bc:+.2f}%)'))
 f_sub=('مرتفع: خطر هبوط مفاجئ' if fr>=0.03 else ('سلبي: احتمال ارتداد صاعد' if fr<=-0.01 else 'متوازن: لا يوجد جشع مفرط'))
 l_sub=('أغلب الكبار في شراء' if tls>=1.2 else ('أغلب الكبار في بيع' if 0<tls<=0.85 else 'توازن بين الشراء والبيع'))
 top=[('سعر بيتكوين اليوم','$'+f'{bp:,.0f}' if bp else '--',p_sub,'#22c55e' if bc>=0 else '#ef4444'),('حجم الصفقات المفتوحة','$'+f'{oi:.2f}B' if oi else '--','أموال العقود بالرافعة','#38bdf8'),('رسوم التمويل',f'{fr:+.4f}%',f_sub,'#ef4444' if fr>=0.03 else ('#22c55e' if fr<=-0.01 else '#eab308')),('توجه كبار المتداولين',f'{tls:.2f}x' if tls else '--',l_sub,'#c084fc')]
 cw=370
 for ix,(lb,vl,sb,cl) in enumerate(top):
  x0=28+ix*(cw+21);d.rounded_rectangle((x0,156,x0+cw,396),radius=14,fill=(10,20,38,242),outline=cl,width=2)
  d.text((x0+22,182),_ar(lb,lg),fill='#94a3b8',font=_ft(19,True));d.text((x0+22,244),vl,fill='#f8fafc',font=_ft(42,True));d.text((x0+22,332),_ar(sb,lg),fill=cl,font=_ft(18,True))
 d.text((34,424),_ar('ثانيا: السيولة في السوق والشبكة (On-Chain)' if lg=='ar' else 'On-Chain Liquidity',lg),fill='#2dd4bf',font=_ft(22,True))
 flw=(f'ضخ {s24:.1f}M$ (سيولة داخلة)' if s24>=0 else f'سحب {abs(s24):.1f}M$ (سيولة خارجة)')
 fe_s=('رخيصة جدا — الشبكة هادئة' if fee<=10 else ('متوسطة — نشاط طبيعي' if fee<=30 else 'مرتفعة — ازدحام عال'))
 bot=[('العملات المستقرة (السيولة)','$'+f'{sm:,.2f}B',flw,'#22c55e' if s24>=0 else '#ef4444'),('الأموال المودعة في DeFi','$'+f'{tvl:,.2f}B','سيولة التطبيقات اللامركزية','#38bdf8'),('رسوم تحويل بيتكوين',f'{fee} sat/vB',fe_s,'#facc15')]
 bw=500
 for ix,(lb,vl,sb,cl) in enumerate(bot):
  x0=28+ix*(bw+22);d.rounded_rectangle((x0,466,x0+bw,698),radius=14,fill=(10,20,38,242),outline=cl,width=2)
  d.text((x0+24,492),_ar(lb,lg),fill='#94a3b8',font=_ft(20,True));d.text((x0+24,554),vl,fill='#f8fafc',font=_ft(44,True));d.text((x0+24,634),_ar(sb,lg),fill=cl,font=_ft(19,True))
 tk_txt='الخلاصة: '+market_takeaway(oc)
 d.rounded_rectangle((28,726,1572,816),radius=12,fill=(12,26,46,240),outline=(45,212,191,130),width=2)
 d.text((800,771),_ar(tk_txt,lg),fill='#f1f5f9',font=_ft(23,True),anchor='mm')
 _warn_tri(d,38,858,12);d.text((58,848),_ar('بيانات حية للقراءة فقط — المصادر: Binance Futures • DefiLlama • Mempool.space',lg),fill='#94a3b8',font=_ft(16))
 buf=io.BytesIO();img.convert('RGB').save(buf,format='PNG');return buf.getvalue()
