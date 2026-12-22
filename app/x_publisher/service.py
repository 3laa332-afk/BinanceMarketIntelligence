import asyncio, base64, hashlib, json, logging, os, re, secrets, time
from datetime import datetime, timezone
from pathlib import Path
import httpx
from sqlalchemy import select
import app.storage.database as _dbmod

_draft_model = getattr(_dbmod, chr(67)+chr(111)+chr(110)+chr(116)+chr(101)+chr(110)+chr(116)+chr(68)+chr(114)+chr(97)+chr(102)+chr(116)+chr(82)+chr(101)+chr(99)+chr(111)+chr(114)+chr(100))
_none = dict().get(chr(0))
_true = bool(1)
_false = bool(0)
log = logging.getLogger(__name__)

class x_publisher_service:
    def __init__(self, runtime):
        self.runtime = runtime
        self.client_id = os.getenv(chr(88)+chr(95)+chr(67)+chr(76)+chr(73)+chr(69)+chr(78)+chr(84)+chr(95)+chr(73)+chr(68), '').strip()
        self.client_secret = os.getenv(chr(88)+chr(95)+chr(67)+chr(76)+chr(73)+chr(69)+chr(78)+chr(84)+chr(95)+chr(83)+chr(69)+chr(67)+chr(82)+chr(69)+chr(84), '').strip()
        self.redirect_uri = os.getenv(chr(88)+chr(95)+chr(82)+chr(69)+chr(68)+chr(73)+chr(82)+chr(69)+chr(67)+chr(84)+chr(95)+chr(85)+chr(82)+chr(73), 'http://127.0.0.1:8000/callback').strip()
        self.enabled = os.getenv(chr(88)+chr(95)+chr(80)+chr(85)+chr(66)+chr(76)+chr(73)+chr(83)+chr(72)+chr(69)+chr(82)+chr(95)+chr(69)+chr(78)+chr(65)+chr(66)+chr(76)+chr(69)+chr(68), 'false').strip().lower() in ('1', 'true', 'yes')
        self.daily_limit = int(os.getenv(chr(88)+chr(95)+chr(68)+chr(65)+chr(73)+chr(76)+chr(89)+chr(95)+chr(80)+chr(79)+chr(83)+chr(84)+chr(95)+chr(76)+chr(73)+chr(77)+chr(73)+chr(84), '10'))
        self.cooldown_minutes = int(os.getenv(chr(88)+chr(95)+chr(67)+chr(79)+chr(79)+chr(76)+chr(68)+chr(79)+chr(87)+chr(78)+chr(95)+chr(77)+chr(73)+chr(78)+chr(85)+chr(84)+chr(69)+chr(83), '60'))
        self.token_path = Path('data/x_tokens.json')
        self.state_path = Path('data/x_oauth_state.json')
        self.pub_path = Path('data/x_published.json')
        self.last_error = _none
        self.last_tweet_id = _none

    def _load_json(self, path, default):
        if not path.exists():
            return default
        try:
            return json.loads(path.read_text(encoding='utf-8'))
        except Exception:
            return default

    def _save_json(self, path, data):
        path.parent.mkdir(parents=_true, exist_ok=_true)
        path.write_text(json.dumps(data, ensure_ascii=_false, indent=2), encoding='utf-8')

    def build_auth_url(self):
        if not self.client_id or not self.client_secret:
            raise RuntimeError('missing_x_client_credentials')
        state = secrets.token_urlsafe(24)
        verifier = secrets.token_urlsafe(48)
        digest = hashlib.sha256(verifier.encode('ascii')).digest()
        challenge = base64.urlsafe_b64encode(digest).decode('ascii').rstrip('=')
        self._save_json(self.state_path, {'state': state, 'verifier': verifier, 'ts': time.time()})
        params = httpx.QueryParams({
            'response_type': 'code',
            'client_id': self.client_id,
            'redirect_uri': self.redirect_uri,
            'scope': 'tweet.read tweet.write users.read offline.access',
            'state': state,
            'code_challenge': challenge,
            'code_challenge_method': 's256'.upper(),
        })
        return f'https://x.com/i/oauth2/authorize?{params}'

    async def handle_callback(self, code, state):
        st = self._load_json(self.state_path, {})
        if not st or st.get('state') != state:
            return {'ok': _false, 'error': 'invalid_oauth_state'}
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.post(
                'https://api.x.com/2/oauth2/token',
                data={
                    'code': code,
                    'grant_type': 'authorization_code',
                    'redirect_uri': self.redirect_uri,
                    'code_verifier': st['verifier'],
                },
                auth=(self.client_id, self.client_secret),
            )
            if r.status_code >= 400:
                return {'ok': _false, 'status_code': r.status_code, 'error': r.text[:300]}
            tok = r.json()
            tok['expires_at'] = time.time() + int(tok.get('expires_in', 7200))
            me = await c.get(
                'https://api.x.com/2/users/me',
                headers={'authorization': f'{chr(66)}earer {tok[chr(97)+chr(99)+chr(99)+chr(101)+chr(115)+chr(115)+chr(95)+chr(116)+chr(111)+chr(107)+chr(101)+chr(110)]}'},
            )
            if me.status_code < 400:
                tok['username'] = (me.json().get('data') or {}).get('username')
            self._save_json(self.token_path, tok)
            return {'ok': _true, 'username': tok.get('username')}

    async def _ensure_access_token(self):
        tok = self._load_json(self.token_path, {})
        if not tok or not tok.get('access_token'):
            return _none
        if time.time() < float(tok.get('expires_at', 0)) - 60:
            return tok['access_token']
        rt = tok.get('refresh_token')
        if not rt:
            return _none
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.post(
                'https://api.x.com/2/oauth2/token',
                data={'grant_type': 'refresh_token', 'refresh_token': rt},
                auth=(self.client_id, self.client_secret),
            )
            if r.status_code >= 400:
                self.last_error = f'token_refresh_{r.status_code}'
                return _none
            nt = r.json()
            nt['expires_at'] = time.time() + int(nt.get('expires_in', 7200))
            if not nt.get('refresh_token'):
                nt['refresh_token'] = rt
            if tok.get('username'):
                nt['username'] = tok['username']
            self._save_json(self.token_path, nt)
            return nt['access_token']

    def format_tweet(self, symbol, payload):
        raw = (payload.get('final_rendered_text') or payload.get('body') or payload.get('headline') or '').strip()
        raw = re.sub(r'\s+', ' ', raw).strip()
        base = symbol.replace('usdt'.upper(), '')
        tag = f''
        if tag not in raw:
            raw = f'{tag} {raw}'
        if len(raw) <= 275:
            return raw
        cut = raw[:272].rsplit(' ', 1)[0]
        return f'{cut}...'

    async def post_tweet(self, text):
        token = await self._ensure_access_token()
        if not token:
            return {'ok': _false, 'error': 'x_not_authorized'}
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.post(
                'https://api.x.com/2/tweets',
                json={'text': text[:280]},
                headers={'authorization': f'{chr(66)}earer {token}'},
            )
            if r.status_code >= 400:
                self.last_error = f'post_{r.status_code}: {r.text[:200]}'
                return {'ok': _false, 'status_code': r.status_code, 'error': r.text[:300]}
            tid = (r.json().get('data') or {}).get('id')
            self.last_tweet_id = tid
            self.last_error = _none
            return {'ok': _true, 'tweet_id': tid, 'text': text[:280]}

    def health(self):
        tok = self._load_json(self.token_path, {})
        pub = self._load_json(self.pub_path, {})
        today = datetime.now(timezone.utc).isoformat()[:10]
        today_count = pub.get('daily_count', 0) if pub.get('date') == today else 0
        return {
            'enabled': self.enabled,
            'configured': bool(self.client_id and self.client_secret),
            'authorized': bool(tok.get('access_token')),
            'username': tok.get('username'),
            'published_today': today_count,
            'daily_post_limit': self.daily_limit,
            'cooldown_minutes': self.cooldown_minutes,
            'last_tweet_id': self.last_tweet_id or pub.get('last_tweet_id'),
            'last_error': self.last_error,
        }

    async def run(self):
        await asyncio.sleep(15)
        while self.runtime.running:
            try:
                if self.enabled and self.token_path.exists():
                    pub = self._load_json(self.pub_path, {})
                    today = datetime.now(timezone.utc).isoformat()[:10]
                    count = pub.get('daily_count', 0) if pub.get('date') == today else 0
                    last_ts = float(pub.get('last_ts', 0))
                    if count < self.daily_limit and (time.time() - last_ts) >= self.cooldown_minutes * 60:
                        done = set(pub.get('draft_ids') or [])
                        async with self.runtime.database.sessions() as ses:
                            rows = (await ses.scalars(select(_draft_model).where(_draft_model.status == 'approved_for_publishing').order_by(_draft_model.id.desc()).limit(10))).all()
                            pick = _none
                            for d in rows:
                                if d.draft_id not in done:
                                    pick = d
                                    break
                            if pick is not _none:
                                pl = json.loads(pick.payload) if pick.payload else {}
                                res = await self.post_tweet(self.format_tweet(pick.symbol, pl))
                                if res.get('ok'):
                                    done.add(pick.draft_id)
                                    self._save_json(self.pub_path, {'date': today, 'daily_count': count + 1, 'last_ts': time.time(), 'last_tweet_id': res.get('tweet_id'), 'draft_ids': list(done)[-200:]})
                                    log.info('x_publish_ok symbol=%s tweet_id=%s', pick.symbol, res.get('tweet_id'))
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.last_error = str(e)[:200]
                log.warning('x_publish_loop_err err=%s', e)
            await asyncio.sleep(30)
