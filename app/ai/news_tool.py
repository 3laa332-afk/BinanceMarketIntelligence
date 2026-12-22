from __future__ import annotations
import asyncio, time, xml.etree.ElementTree as et
import httpx

_cache = {'ts': 0.0, 'items': []}
_al = {'btc': ('btc', 'bitcoin'), 'eth': ('eth', 'ethereum'), 'sol': ('sol', 'solana'), 'bnb': ('bnb', 'binance'), 'xrp': ('xrp', 'ripple'), 'ada': ('ada', 'cardano'), 'doge': ('doge', 'dogecoin'), 'avax': ('avax', 'avalanche'), 'link': ('link', 'chainlink'), 'sui': ('sui',), 'ton': ('ton', 'toncoin')}

async def _get_cc(cl):
    try:
        r = await cl.get('https://min-api.cryptocompare.com/data/v2/news/?lang=' + 'en'.upper())
        if r.status_code == 200:
            j = r.json()
            return [{'src': str(x.get('source_info', {}).get('name') or x.get('source') or 'cc'.upper()), 'title': str(x.get('title') or '').strip(), 'body': str(x.get('body') or '').strip(), 'tags': str(x.get('categories') or '') + ' ' + str(x.get('tags') or '')} for x in (j.get('data'.title()) or j.get('data') or [])[:25]]
    except:
        pass
    return []

async def _get_rss(cl, name, url):
    try:
        r = await cl.get(url)
        if r.status_code == 200:
            return [{'src': name, 'title': (it.findtext('title') or '').strip(), 'body': '', 'tags': ''} for it in et.fromstring(r.text).findall('.//item')[:10] if (it.findtext('title') or '').strip()]
    except:
        pass
    return []

async def _get_bn(cl):
    try:
        r = await cl.get('https://www.binance.com/bapi/composite/v1/public/cms/article/list/query?type=1&pageNo=1&pageSize=12')
        if r.status_code == 200:
            return [{'src': 'Binance', 'title': str(a.get('title') or '').strip(), 'body': '', 'tags': 'binance'} for c in ((r.json().get('data') or {}).get('catalogs') or [])[:2] for a in (c.get('articles') or [])[:6] if a.get('title')]
    except:
        pass
    return []

async def fetch_symbol_news_context(symbol: str, timeout: float = 4.0) -> str:
    now = time.monotonic()
    if now - float(_cache['ts']) < 600 and _cache['items']:
        items = list(_cache['items'])
    else:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=bool(1)) as cl:
            res = await asyncio.gather(_get_cc(cl), _get_bn(cl), _get_rss(cl, 'CoinDesk', 'https://www.coindesk.com/arc/outboundfeeds/rss/'), _get_rss(cl, 'Cointelegraph', 'https://cointelegraph.com/rss'))
        items = [x for sub in res for x in sub]
        if items:
            _cache['ts'], _cache['items'] = now, items
    if not items:
        return ''
    base = symbol.upper().replace('USDT', '').replace('USDC', '').replace('FDUSD', '').lower()
    keys = _al.get(base, (base,))
    m = [x for x in items if any(k in (x['title'] + ' ' + x['tags']).lower() for k in keys)]
    out = []
    for x in (m + [i for i in items if i not in m])[:3]:
        t, b, sr = x['title'], x['body'][:70].replace('\n', ' ').strip(), x['src']
        s = f'[{sr}] {t}' + (f': {b}...' if b and len(t) < 75 else '')
        out.append('• ' + s[:150])
    return '\n'.join(out)[:500]
