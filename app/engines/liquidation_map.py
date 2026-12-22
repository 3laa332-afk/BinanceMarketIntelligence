from __future__ import annotations
import time
from typing import Any
import httpx

_cache: dict[str, tuple[float, dict[str, Any]]] = {}

def fetch_liquidation_map(symbol: str, price: float | None = None) -> dict[str, Any]:
    sym = str(symbol).upper()
    now = time.monotonic()
    cached = _cache.get(sym)
    cache_ok = bool(cached and now - cached[0] < 120)
    if cache_ok and price and price > 0:
        c_mid = cached[1].get("ob_mid")
        if c_mid and abs(float(c_mid) - float(price)) / float(price) > 0.005:
            cache_ok = False
    if cache_ok:
        data = dict(cached[1])
    else:
        data = {"symbol": sym}
        try:
            with httpx.Client(timeout=3.0) as client:
                r1 = client.get("https://fapi.binance.com/futures/data/topLongShortPositionRatio", params={"symbol": sym, "period": "1h", "limit": 1})
                if r1.status_code == 200 and r1.json():
                    row = r1.json()[0]
                    data["top_long_pct"] = round(float(row["longAccount"]) * 100, 1)
                    data["top_short_pct"] = round(float(row["shortAccount"]) * 100, 1)
                    data["top_ls_ratio"] = round(float(row["longShortRatio"]), 2)
                r2 = client.get("https://fapi.binance.com/futures/data/globalLongShortAccountRatio", params={"symbol": sym, "period": "1h", "limit": 1})
                if r2.status_code == 200 and r2.json():
                    row2 = r2.json()[0]
                    data["retail_ls_ratio"] = round(float(row2["longShortRatio"]), 2)
                r3=client.get("https://fapi.binance.com/fapi/v1/depth",params={"symbol":sym,"limit":500})
                if r3.status_code==200:
                    ob=r3.json();bd=[(float(p),float(q)) for p,q in (ob.get("bids") or [])];ak=[(float(p),float(q)) for p,q in (ob.get("asks") or [])]
                    if bd and ak:
                        mid=(bd[0][0]+ak[0][0])/2
                        data["ob_mid"]=round(mid,6)
                        bd=[(p,q) for p,q in bd if p>=mid*0.985];ak=[(p,q) for p,q in ak if p<=mid*1.015]
                    bs,as_=sum(p*q for p,q in bd),sum(p*q for p,q in ak)
                    if bs+as_>0: data["ob_imbalance_pct"]=round((bs-as_)/(bs+as_)*100,1)
                    if bd: bp,bq=max(bd,key=lambda t:t[0]*t[1]);data["bid_wall_price"],data["bid_wall_k"]=round(bp,6),round(bp*bq/1000,1)
                    if ak: ap,aq=max(ak,key=lambda t:t[0]*t[1]);data["ask_wall_price"],data["ask_wall_k"]=round(ap,6),round(ap*aq/1000,1)
                    lo=min((p for p,_ in bd),default=mid*0.997);hi=max((p for p,_ in ak),default=mid*1.003);step=max(hi-lo,1e-9)/60;bins=[]
                    for i in range(60):
                        b0,b1=lo+i*step,lo+(i+1)*step
                        bk=sum(p*q for p,q in bd if b0<=p<b1)/1000
                        akv=sum(p*q for p,q in ak if b0<=p<b1)/1000
                        bins.append({"p":round((b0+b1)/2,6),"b":round(bk,1),"a":round(akv,1)})
                    data["depth_bins"]=bins
                r4=client.get("https://fapi.binance.com/futures/data/takerlongshortRatio",params={"symbol":sym,"period":"1h","limit":12})
                if r4.status_code==200 and r4.json():
                    rs=r4.json();data["taker_ratio_1h"]=round(float(rs[-1]["buySellRatio"]),2)
                    tb,ts=sum(float(x["buyVol"]) for x in rs),sum(float(x["sellVol"]) for x in rs)
                    if tb+ts>0: data["cvd_12h_pct"]=round((tb-ts)/(tb+ts)*100,1)
        except Exception:
            pass
        if len(data) > 1: _cache[sym] = (now, dict(data))
    if price and price > 0:
        ob_mid = data.get("ob_mid")
        if ob_mid and abs(float(ob_mid) - float(price)) / float(price) > 0.005:
            data["ob_stale"] = True
            for k in ("ask_wall_price", "ask_wall_k", "bid_wall_price", "bid_wall_k", "ob_imbalance_pct", "depth_bins"):
                data.pop(k, None)
        else:
            if data.get("ask_wall_price") and float(data["ask_wall_price"]) <= float(price):
                data.pop("ask_wall_price", None); data.pop("ask_wall_k", None)
            if data.get("bid_wall_price") and float(data["bid_wall_price"]) >= float(price):
                data.pop("bid_wall_price", None); data.pop("bid_wall_k", None)
        data["short_liq_50x"] = round(price * 1.018, 6)
        data["short_liq_25x"] = round(price * 1.036, 6)
        data["long_liq_50x"] = round(price * 0.982, 6)
        data["long_liq_25x"] = round(price * 0.964, 6)
    return data
