from __future__ import annotations
import time
from typing import Any
import httpx
_cache: dict[str, Any] = {'ts': 0.0, 'data': {}}
_chain_map = {'ETH':'Ethereum','SOL':'Solana','BNB':'BSC','AVAX':'Avalanche','SUI':'Sui','ADA':'Cardano'}
def _get_j(cl, url):
 try:
  r = cl.get(url)
  return r.json() if r.status_code == 200 else {}
 except Exception: return {}
def fetch_onchain_snapshot(symbol: str | None = None) -> dict[str, Any]:
 now = time.monotonic()
 if now - _cache['ts'] < 600 and _cache['data']: base = dict(_cache['data'])
 else:
  base = {'chains': {}}
  with httpx.Client(timeout=3.5) as cl:
   ch = _get_j(cl, 'https://api.llama.fi/v2/chains')
   if isinstance(ch, list) and ch:
    base['total_tvl_b'] = round(sum(float(x.get('tvl') or 0) for x in ch) / 1e9, 2)
    base['chains'] = {x.get('name'): round(float(x.get('tvl') or 0) / 1e9, 2) for x in ch if x.get('name') in _chain_map.values()}
   sc = _get_j(cl, 'https://stablecoins.llama.fi/stablecoins?includePrices=true')
   pegs = (sc.get('peggedAssets') or []) if isinstance(sc, dict) else []
   if pegs:
    cur = sum(float((p.get('circulating') or {}).get('peggedUSD') or 0) for p in pegs[:15])
    prv = sum(float((p.get('circulatingPrevDay') or {}).get('peggedUSD') or 0) for p in pegs[:15])
    base['stable_mcap_b'] = round(cur / 1e9, 2)
    if prv > 0: base['stable_24h_m'] = round((cur - prv) / 1e6, 1)
   mp = _get_j(cl, 'https://mempool.space/api/v1/fees/recommended')
   if isinstance(mp, dict) and mp.get('fastestFee') is not None: base['btc_fee_sat'] = int(mp.get('fastestFee') or 0)
   tk = _get_j(cl, 'https://api.binance.com/api/v3/ticker/24hr?symbol=BTCUSDT')
   if isinstance(tk, dict) and tk.get('lastPrice'):
    base['btc_price'] = round(float(tk['lastPrice']), 1)
    base['btc_chg_24h'] = round(float(tk.get('priceChangePercent') or 0), 2)
   pm = _get_j(cl, 'https://fapi.binance.com/fapi/v1/premiumIndex?symbol=BTCUSDT')
   if isinstance(pm, dict) and pm.get('lastFundingRate') is not None: base['funding_pct'] = round(float(pm['lastFundingRate']) * 100, 4)
   oi = _get_j(cl, 'https://fapi.binance.com/fapi/v1/openInterest?symbol=BTCUSDT')
   if isinstance(oi, dict) and oi.get('openInterest') and base.get('btc_price'): base['oi_b'] = round(float(oi['openInterest']) * base['btc_price'] / 1e9, 2)
   lsr = _get_j(cl, 'https://fapi.binance.com/futures/data/topLongShortPositionRatio?symbol=BTCUSDT&period=4h&limit=1')
   if isinstance(lsr, list) and lsr: base['top_ls'] = round(float(lsr[-1].get('longShortRatio') or 0), 2)
   tkr = _get_j(cl, 'https://fapi.binance.com/futures/data/takerlongshortRatio?symbol=BTCUSDT&period=4h&limit=1')
   if isinstance(tkr, list) and tkr: base['taker_ratio'] = round(float(tkr[-1].get('buySellRatio') or 0), 2)
  _cache['data'] = dict(base); _cache['ts'] = now
 out = {k: v for k, v in base.items() if k != 'chains'}
 if symbol:
  ast = str(symbol).upper().removesuffix('USDT'); cn = _chain_map.get(ast)
  if cn and cn in (base.get('chains') or {}): out['chain_name'] = cn; out['chain_tvl_b'] = base['chains'][cn]
 return out
def market_takeaway(oc: dict[str, Any]) -> str:
 chg=float(oc.get('btc_chg_24h') or 0);s24=float(oc.get('stable_24h_m') or 0);fr=float(oc.get('funding_pct') or 0);tk=float(oc.get('taker_ratio') or 1.0)
 if chg>=2.0 and s24<=-200: msg='تباين حذر: صعود السعر رغم خروج سيولة مستقرة — راقب استمرار الزخم'
 elif chg>=2.0 and s24>=200: msg='صعود مدعوم بتدفق سيولة جديدة إلى العملات المستقرة'
 elif chg<=-2.0 and s24>=200: msg='تباين إيجابي: هبوط السعر مع دخول سيولة مستقرة (احتمال تجميع)'
 elif chg<=-2.0 and s24<=-200: msg='ضغط بيعي متزامن مع خروج سيولة من السوق'
 else: msg='حركة متوازنة بين السعر وتدفق العملات المستقرة'
 if fr>=0.03: msg+=' | تمويل مرتفع يرفع خطر ضغط الشراء'
 elif fr<=-0.01: msg+=' | تمويل سلبي يرفع احتمال ضغط الشورتات'
 elif tk>=1.12: msg+=' | تفوق واضح لمشتري السوق'
 elif tk<=0.88: msg+=' | تفوق واضح لبائعي السوق'
 return msg
def format_onchain_post(symbol: str) -> str | None:
    oc = fetch_onchain_snapshot(symbol)
    if not oc or oc.get("stable_mcap_b") is None:
        return None
    s24 = float(oc.get("stable_24h_m") or 0)
    lrm = "‎"
    mag = f"${abs(s24)/1000:.2f}B" if abs(s24) >= 1000 else f"${abs(s24):.1f}M"
    flw = (f"ضخ {lrm}{mag}{lrm}" if s24 >= 0 else f"سحب {lrm}{mag}{lrm}")
    bp = oc.get("btc_price")
    bc = oc.get("btc_chg_24h")
    fr = oc.get("funding_pct")
    oi = oc.get("oi_b")
    tls = oc.get("top_ls")
    tkr = oc.get("taker_ratio")
    ls = ["📊 رادار السوق والأون-تشين (Market Pulse)"]
    if bp and bc is not None:
        ls.append(f"• {lrm}BTC: ${bp:,.0f} ({bc:+.2f}% خلال 24س) | OI: ${oi}B{lrm}")
    if fr is not None or tls is not None:
        ls.append(f"• التمويل: {lrm}{fr:+.4f}%{lrm} | الحيتان L/S: {lrm}{tls}{lrm} | شراء/بيع: {lrm}{tkr}{lrm}")
    ls.append(f"• المستقرات: {lrm}${oc['stable_mcap_b']}B{lrm} ({flw} خلال 24س) | {lrm}TVL: ${oc.get('total_tvl_b', 0)}B{lrm}")
    if oc.get("chain_name") and oc.get("chain_tvl_b") is not None:
        ls.append(f"• سيولة {oc['chain_name']}: {lrm}${oc['chain_tvl_b']}B{lrm}")
    ls.extend([
        f"💡 القراءة: {market_takeaway(oc)}",
        "⚠️ بيانات للقراءة فقط وليست نصيحة استثمارية.",
        f"{lrm}#BTC #OnChain #Crypto{lrm}",
    ])
    return chr(10).join(ls)
