from __future__ import annotations
import json
from datetime import UTC,datetime
from pathlib import Path
from typing import Any
STRATEGY_PATH = Path('data/contrarian_strategy.json')
def load_strategy()->dict[str,Any]:
 try:
  if STRATEGY_PATH.exists():
   d=json.loads(STRATEGY_PATH.read_text(encoding='utf-8'));return d if isinstance(d,dict) else {}
 except Exception:pass
 return {}
def get_strategy_for_prompt()->str:
 st=load_strategy()
 if not st:return ''
 pts=[]
 if st.get('market_regime_thesis'):pts.append(f'فرضية السوق: {st['market_regime_thesis']}')
 if st.get('winning_edges'):pts.append('الاستراتيجيات والمزايا المكتشفة: '+' '.join(st['winning_edges'][:4]))
 if st.get('avoid_traps'):pts.append('فخاخ متكررة تجنبها: '+' '.join(st['avoid_traps'][:4]))
 if st.get('preferred_contrarian_setup'):pts.append(f'أفضل إعداد حاليا: {st['preferred_contrarian_setup']}')
 return '\n'.join(pts)
async def evolve_contrarian_strategy(runtime=None)->dict[str,Any]:
 ai=getattr(runtime,'ai_client',None)
 if ai is None or not hasattr(ai,'ask_json'):return {}
 from app.engines.outcome_tracker import _load,get_performance_summary
 rows=[r for r in _load() if r.get('status') in {'target_hit','stopped_out'}]
 if len(rows)<3:return {}
 sm=get_performance_summary()
 ls=[str(r.get('symbol'))+':'+str(r.get('status'))+':'+str(r.get('lesson')) for r in rows[-10:] if r.get('lesson')]
 pr='أنت عقل كمي حر يبحث في السوق ونتائج الصفقات ليكتشف ويبني أي استراتيجية تداول مربحة (اتجاه اختراق ارتداد سيولة أو ذكاء عكسي).\nالأداء:\n'+str(sm)+'\nالدروس:'+str(ls)+'\nالسابق:'+str(load_strategy())+'\nابتكر أفضل 3 استراتيجيات مربحة الآن وتجنب الفخاخ الخاسرة. أعد JSON فقط بمفاتيح: market_regime_thesis, winning_edges, avoid_traps, preferred_contrarian_setup'
 res=await ai.ask_json(pr)
 if not isinstance(res,dict) or not res.get('market_regime_thesis'):return {}
 out={'updated_at':datetime.now(UTC).isoformat(),'closed_trades_seen':len(rows),'market_regime_thesis':str(res.get('market_regime_thesis',''))[:240],'winning_edges':[str(x)[:180] for x in (res.get('winning_edges') or [])[:4]],'avoid_traps':[str(x)[:180] for x in (res.get('avoid_traps') or [])[:4]],'preferred_contrarian_setup':str(res.get('preferred_contrarian_setup',''))[:240]}
 STRATEGY_PATH.parent.mkdir(parents=bool(1),exist_ok=bool(1));STRATEGY_PATH.write_text(json.dumps(out,ensure_ascii=bool(0),indent=2),encoding='utf-8');return out
