"""Persistent knowledge ledger, separate from expiring visitor conversations.

Originals and revisions are append-only. FTS is a rebuildable index, never the
authority for membership, publication or source identity. No model weights live here.
"""
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time

from .sessions import fail, uid

LOCAL_ACTOR = 'system:local-open'


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    return salt + ':' + hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 600000).hex()


def terms(text):
    text = text.lower()[:200000]
    latin = re.findall(r'[a-z0-9_./-]{2,80}', text)
    chinese = re.findall(r'[\u4e00-\u9fff]+', text)
    return latin + [word[i:i+2] for word in chinese for i in range(max(1, len(word)-1))]


_QUERY_WORDS = frozenset(('如何', '怎么', '哪些', '什么', '是否', '查询', '请问'))
_IDENTIFIER_QUERY = re.compile(
    r'(?:资料编号|设备序列号?|序列号|VIN|车身号|工件编号|批次号)[\s:：#]*'
    r'([a-z0-9][a-z0-9_.\-/]{3,79})', re.I,
)
_LOOKUP_FIELDS = ('product', 'batch', 'line', 'station', 'source_record', 'occurred_at')


def explicit_identifiers(query):
    """A typed identifier needs identity evidence, even on a related topic."""
    return {value.lower().rstrip('./-') for value in _IDENTIFIER_QUERY.findall(query)
            if any(ch.isdigit() for ch in value)}


def lookup_values(metadata):
    provenance = metadata.get('source_provenance') or {}
    return ' '.join(str(value) for value in
                    [*(metadata.get(key) for key in _LOOKUP_FIELDS), provenance.get('reference_id')]
                    if isinstance(value, (str, int)))


class KnowledgeStore:
    def __init__(self, settings):
        self.settings = settings
        self.root = settings.data_dir / 'knowledge'
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        for name in ('originals', 'previews', 'incoming', 'model-responses'):
            (self.root / name).mkdir(exist_ok=True, mode=0o700)
        self.path = self.root / 'knowledge.sqlite3'
        with self.tx() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,username TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,admin INTEGER NOT NULL DEFAULT 0,active INTEGER NOT NULL DEFAULT 1,revision INTEGER DEFAULT 1);
            CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,user_id TEXT,revision INTEGER,expires REAL,subject TEXT DEFAULT '');
            CREATE TABLE IF NOT EXISTS bases(id TEXT PRIMARY KEY,title TEXT,scope TEXT,created REAL);
            CREATE TABLE IF NOT EXISTS members(base_id TEXT,user_id TEXT,role TEXT,PRIMARY KEY(base_id,user_id));
            CREATE TABLE IF NOT EXISTS batches(id TEXT PRIMARY KEY,base_id TEXT,owner TEXT,title TEXT,key TEXT,
                created REAL, UNIQUE(owner,key));
            CREATE TABLE IF NOT EXISTS assets(id TEXT PRIMARY KEY,base_id TEXT,sha TEXT,path TEXT,bytes INTEGER,
                UNIQUE(base_id,sha));
            CREATE TABLE IF NOT EXISTS records(id TEXT PRIMARY KEY,base_id TEXT,batch_id TEXT,asset_id TEXT,
                filename TEXT,metadata TEXT,source_key TEXT,fingerprint TEXT,state TEXT,detail TEXT DEFAULT '',
                author TEXT,active_revision TEXT,version INTEGER DEFAULT 1,created REAL,suppressed INTEGER DEFAULT 0,UNIQUE(base_id,source_key));
            CREATE TABLE IF NOT EXISTS revisions(id TEXT PRIMARY KEY,record_id TEXT,number INTEGER,author TEXT,
                reviewer TEXT,status TEXT,content TEXT,reason TEXT,created REAL,UNIQUE(record_id,number));
            CREATE TABLE IF NOT EXISTS chunks(id TEXT PRIMARY KEY,base_id TEXT,record_id TEXT,revision_id TEXT,
                text TEXT,location TEXT);
            CREATE TABLE IF NOT EXISTS image_features(record_id TEXT,preview TEXT,features TEXT,PRIMARY KEY(record_id,preview));
            CREATE TABLE IF NOT EXISTS preparations(record_id TEXT PRIMARY KEY,signature TEXT,payload TEXT);
            CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(id UNINDEXED,terms,tokenize='unicode61');
            CREATE TABLE IF NOT EXISTS calls(id TEXT PRIMARY KEY,record_id TEXT,cache_key TEXT,state TEXT,
                result TEXT,created REAL);
            CREATE INDEX IF NOT EXISTS calls_cache ON calls(cache_key,state);
            CREATE TABLE IF NOT EXISTS budgets(day TEXT PRIMARY KEY,used INTEGER);
            CREATE TABLE IF NOT EXISTS semantic_jobs(record_id TEXT PRIMARY KEY,revision_id TEXT,state TEXT,detail TEXT DEFAULT '');
            CREATE TABLE IF NOT EXISTS semantic_vectors(record_id TEXT,revision_id TEXT,signature TEXT,kind TEXT,location TEXT,
                vector BLOB,PRIMARY KEY(record_id,revision_id,signature,kind,location));
            CREATE TABLE IF NOT EXISTS embedding_calls(id TEXT PRIMARY KEY,record_id TEXT,cache_key TEXT,state TEXT,result TEXT,created REAL);
            CREATE INDEX IF NOT EXISTS embedding_cache ON embedding_calls(cache_key,state);
            CREATE TABLE IF NOT EXISTS audit(id TEXT PRIMARY KEY,actor TEXT,action TEXT,target TEXT,detail TEXT,created REAL);
            ''')
            if 'caption_version' not in {r['name'] for r in db.execute('PRAGMA table_info(semantic_jobs)')}:
                db.execute("ALTER TABLE semantic_jobs ADD COLUMN caption_version TEXT NOT NULL DEFAULT 'v1'")
            # A crash after reserving an external inference is an unknown outcome.
            db.execute("UPDATE records SET state='unknown',detail='服务重启；模型调用结果待核对，未自动重发' WHERE state='analyzing'")
            db.execute("UPDATE records SET state='queued' WHERE state='parsing'")
            db.execute("UPDATE calls SET state='unknown' WHERE state='reserved'")
            db.execute("UPDATE semantic_jobs SET state='unknown',detail='服务重启；向量调用结果待核对' WHERE state='indexing'")
            db.execute("UPDATE embedding_calls SET state='unknown' WHERE state='reserved'")
            base = db.execute('SELECT id FROM bases ORDER BY created LIMIT 1').fetchone()
            if not base:
                base = uid()
                title = '整车制造图文知识库' if settings.industry_policy == 'automotive' else '工厂图文知识库'
                db.execute('INSERT INTO bases VALUES (?,?,?,?)', (base, title, '按工厂、产线或产品分别整理资料', time.time()))
            else:
                base = base['id']
            if not settings.knowledge_auth_required:
                # Stable bookkeeping identity, not a person or a login account.
                local = db.execute('SELECT active FROM users WHERE id=?', (LOCAL_ACTOR,)).fetchone()
                if not local:
                    db.execute('INSERT INTO users(id,username,password,admin) VALUES (?,?,?,1)',
                               (LOCAL_ACTOR, 'system/local-open', password_hash(secrets.token_urlsafe(40))))
                elif not local['active']:
                    db.execute('UPDATE users SET active=1,revision=revision+1 WHERE id=?', (LOCAL_ACTOR,))
            else:
                db.execute('UPDATE users SET active=0,revision=revision+1 WHERE id=? AND active=1', (LOCAL_ACTOR,))
            if settings.knowledge_auth_required and not db.execute("SELECT 1 FROM users WHERE username NOT LIKE 'system/%'").fetchone():
                credentials = {}
                access_file = self.root / 'initial-access.json'
                previous = json.loads(access_file.read_text()) if access_file.exists() else {}
                for name, role, admin in [('admin', 'editor', 1), ('reviewer', 'reviewer', 0)]:
                    ident, password = uid(), previous.get(name) or secrets.token_urlsafe(20)
                    db.execute('INSERT INTO users(id,username,password,admin) VALUES (?,?,?,?)',
                               (ident, name, password_hash(password), admin))
                    db.execute('INSERT INTO members VALUES (?,?,?)', (base, ident, role))
                    credentials[name] = password
                # No credentials are returned by an API or logged. Operator reads this local file.
                if not access_file.exists():
                    with access_file.open('x') as out:
                        os.chmod(out.name, 0o600)
                        json.dump(credentials, out)
        os.chmod(self.path, 0o600)
        self.recover_originals()

    def recover_originals(self):
        """Recover fsynced original receipts left before a DB transaction committed."""
        for receipt in sorted((self.root/'originals').glob('*.receipt.json')):
            try:
                if receipt.is_symlink():
                    continue
                record = json.loads(receipt.read_text())
                if self.one('SELECT id FROM records WHERE id=?', (record['id'],)):
                    continue
                path = (self.root/record['path']).resolve()
                if not path.is_relative_to((self.root/'originals').resolve()) or path.is_symlink():
                    continue
                check = hashlib.sha256()
                with path.open('rb') as source:
                    for block in iter(lambda:source.read(1024*1024), b''):
                        check.update(block)
                if check.hexdigest()!=record['sha'] or path.stat().st_size!=record['bytes']:
                    continue
                with self.tx() as db:
                    batch = db.execute('SELECT * FROM batches WHERE id=? AND base_id=?', (record['batch_id'],record['base_id'])).fetchone()
                    if not batch or not db.execute('SELECT id FROM users WHERE id=?', (record['author'],)).fetchone():
                        continue
                    if db.execute('SELECT id FROM records WHERE base_id=? AND source_key=?', (record['base_id'],record['source_key'])).fetchone():
                        continue
                    db.execute('INSERT OR IGNORE INTO assets VALUES (?,?,?,?,?)', (record['asset_id'],record['base_id'],record['sha'],record['path'],record['bytes']))
                    db.execute('INSERT INTO records(id,base_id,batch_id,asset_id,filename,metadata,source_key,fingerprint,state,author,created) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                               (record['id'],record['base_id'],record['batch_id'],record['asset_id'],record['filename'],record['metadata'],record['source_key'],record['fingerprint'],'queued',record['author'],record['created']))
                    self.audit(db,'system:recovery','original.recovered',record['id'])
            except (OSError,ValueError,KeyError,TypeError,sqlite3.Error):
                # Preserve a corrupt/conflicting receipt and original for operator inspection.
                continue

    @contextmanager
    def tx(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA synchronous=FULL')
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def rows(self, sql, args=()):
        with self.tx() as db:
            return [dict(r) for r in db.execute(sql, args)]

    def one(self, sql, args=()):
        values = self.rows(sql, args)
        return values[0] if values else None

    def execute(self, sql, args=()):
        with self.tx() as db:
            db.execute(sql, args)

    def audit(self, db, actor, action, target, detail=None):
        db.execute('INSERT INTO audit VALUES (?,?,?,?,?,?)',
                   (uid(), actor, action, target, json.dumps(detail or {}, ensure_ascii=False), time.time()))

    def processing_paused(self):
        return (self.root/'processing.pause').is_file()

    def login(self, username, password, subject=''):
        if username.startswith('system/'):
            fail('knowledge_credentials', '知识库账号或密码不正确', 401)
        user = self.one('SELECT * FROM users WHERE username=? AND active=1', (username,))
        stored = user['password'] if user else password_hash('not-a-user')
        valid = hmac.compare_digest(stored, password_hash(password, stored.split(':')[0]))
        if not user or not valid:
            fail('knowledge_credentials', '知识库账号或密码不正确', 401)
        raw = secrets.token_urlsafe(40)
        self.execute('INSERT INTO sessions VALUES (?,?,?,?,?)',
                     (hashlib.sha256(raw.encode()).hexdigest(), user['id'], user['revision'], time.time()+28800, subject))
        return raw

    def local_principal(self):
        if self.settings.knowledge_auth_required:
            fail('knowledge_login', '当前知识库要求登录', 401)
        user = self.one('SELECT id,admin,revision FROM users WHERE id=? AND active=1', (LOCAL_ACTOR,))
        if not user:
            fail('knowledge_unavailable', '知识库尚未就绪，请刷新页面', 503)
        return {**user, 'username': '本机使用者'}

    def principal(self, raw, subject=''):
        user = self.one('SELECT u.*,s.token AS session_id,s.expires AS session_expires,s.subject FROM sessions s JOIN users u ON s.user_id=u.id '
                        'WHERE s.token=? AND s.expires>? AND s.revision=u.revision AND u.active=1',
                        (hashlib.sha256(raw.encode()).hexdigest(), time.time()))
        if not user or not hmac.compare_digest(user['subject'], subject):
            fail('knowledge_login', '请先登录知识库管理账户', 401)
        return {k: user[k] for k in ('id', 'username', 'admin', 'revision', 'session_id', 'session_expires')}

    def require(self, user, base_id, write=False, review=False):
        if user.get('session_id') and not self.one('SELECT token FROM sessions WHERE token=? AND expires>?', (user['session_id'], time.time())):
            fail('knowledge_session_expired', '知识库会话已过期或退出', 401)
        current = self.one('SELECT active,revision FROM users WHERE id=?', (user['id'],))
        if not current or not current['active'] or current['revision'] != user['revision']:
            fail('knowledge_authorization_changed', '知识库权限已变化，请重新登录', 403)
        base = self.one('SELECT * FROM bases WHERE id=?', (base_id,))
        member = self.one('SELECT role FROM members WHERE base_id=? AND user_id=?', (base_id, user['id']))
        if not base or (not user['admin'] and (not member or write and member['role'] != 'editor'
                                              or review and member['role'] != 'reviewer')):
            fail('knowledge_scope', '无权访问此知识库或办理该动作', 403)
        return base

    def bases(self, user):
        return self.rows("SELECT b.*,(SELECT role FROM members WHERE base_id=b.id AND user_id=?) AS role FROM bases b WHERE ?=1 OR EXISTS "
                         '(SELECT 1 FROM members m WHERE m.base_id=b.id AND m.user_id=?) ORDER BY b.created',
                         (user['id'], user['admin'], user['id']))

    def record(self, user, ident, write=False, review=False):
        row = self.one('SELECT * FROM records WHERE id=?', (ident,))
        if not row:
            fail('knowledge_not_found', '资料不存在', 404)
        self.require(user, row['base_id'], write, review)
        return row

    def detail(self, user, ident):
        self.record(user, ident)
        # A detail response is one coherent revision/state snapshot even while
        # extraction and indexing commit in other background workers.
        with self.tx() as db:
            row=dict(db.execute('SELECT * FROM records WHERE id=?',(ident,)).fetchone())
            row['metadata']=json.loads(row['metadata'])
            row['revisions']=[dict(r) for r in db.execute('SELECT * FROM revisions WHERE record_id=? ORDER BY number DESC',(ident,))]
            for revision in row['revisions']:revision['content']=json.loads(revision['content'])
            row['calls']=[dict(r) for r in db.execute('SELECT id,state,created FROM calls WHERE record_id=? ORDER BY created',(ident,))]
            semantic=db.execute('SELECT state,detail FROM semantic_jobs WHERE record_id=?',(ident,)).fetchone()
            row['semantic']=dict(semantic) if semantic else None
            prepared=db.execute('SELECT payload FROM preparations WHERE record_id=?',(ident,)).fetchone()
        if row['semantic']:
            row['semantic']['enabled']=bool(self.settings.knowledge_embedding_model and self.settings.knowledge_allow_cloud)
        row['previews'] = [Path(p['path']).name for p in json.loads(prepared['payload'])[1]] if prepared else [p.name for p in sorted((self.root/'previews').glob(ident+'-*.png'))]
        return row

    def index(self, db, row, revision_id, pages):
        db.execute('DELETE FROM semantic_vectors WHERE record_id=?', (row['id'],))
        db.execute('INSERT OR REPLACE INTO semantic_jobs(record_id,revision_id,state,detail) VALUES (?,?,?,?)',
                   (row['id'],revision_id,'queued' if pages else 'withdrawn',''))
        ids = [r[0] for r in db.execute('SELECT id FROM chunks WHERE record_id=?', (row['id'],))]
        for ident in ids:
            db.execute('DELETE FROM search WHERE id=?', (ident,))
        db.execute('DELETE FROM chunks WHERE record_id=?', (row['id'],))
        for page in pages:
            text = page['text']
            for start in range(0, len(text), 880):
                snippet = text[start:start+1000]
                ident = uid()
                db.execute('INSERT INTO chunks VALUES (?,?,?,?,?,?)',
                           (ident, row['base_id'], row['id'], revision_id, snippet, page['location']))
                searchable = row['filename']+' '+row['metadata']+' '+snippet
                db.execute('INSERT INTO search VALUES (?,?)', (ident, ' '.join(terms(searchable))))

    def extracted(self, ident, pages, detail, expected_version):
        with self.tx() as db:
            row = db.execute('SELECT * FROM records WHERE id=?', (ident,)).fetchone()
            if row['version'] != expected_version or row['state'] not in ('parsing', 'analyzing'):
                return False
            revision = uid()
            number = db.execute('SELECT coalesce(max(number),0)+1 FROM revisions WHERE record_id=?', (ident,)).fetchone()[0]
            db.execute('INSERT INTO revisions VALUES (?,?,?,?,?,?,?,?,?)',
                       (revision, ident, number, row['author'], '', 'source', json.dumps(pages, ensure_ascii=False),
                        '原文/模型观察；未经人工确认，不代表工艺批准', time.time()))
            # Reprocessing never replaces a previously human-published revision.
            active = db.execute('SELECT status FROM revisions WHERE id=?', (row['active_revision'],)).fetchone()
            if not row['suppressed'] and (not active or active['status'] == 'source'):
                self.index(db, row, revision, pages)
                db.execute('UPDATE records SET active_revision=? WHERE id=?', (revision, ident))
            db.execute("UPDATE records SET state='ready',detail=?,version=version+1 WHERE id=?", (detail, ident))
            self.audit(db, 'system:extractor', 'extracted', ident)
            return True

    def revise(self, user, ident, version, text, reason, observations=None):
        self.record(user, ident, write=True)
        with self.tx() as db:
            row = db.execute('SELECT * FROM records WHERE id=?', (ident,)).fetchone()
            if row['version'] != version or row['state'] in ('parsing','analyzing'):
                fail('knowledge_version', '资料已变化，请刷新', 409)
            number = db.execute('SELECT coalesce(max(number),0)+1 FROM revisions WHERE record_id=?', (ident,)).fetchone()[0]
            revision = uid()
            pages = [{'text': text, 'location': '人工修订；适用范围以本记录元数据为限'}]
            if observations:
                pages[0]['review_observations'] = observations
            db.execute('INSERT INTO revisions VALUES (?,?,?,?,?,?,?,?,?)',
                       (revision, ident, number, user['id'], '', 'pending', json.dumps(pages, ensure_ascii=False), reason, time.time()))
            db.execute('UPDATE records SET version=version+1 WHERE id=?', (ident,))
            self.audit(db, user['id'], 'revision.submitted', ident, {'revision': revision})
        return revision

    def review(self, user, ident, revision, version, action, reason):
        self.record(user, ident, review=True)
        with self.tx() as db:
            row = db.execute('SELECT * FROM records WHERE id=?', (ident,)).fetchone()
            rev = db.execute('SELECT * FROM revisions WHERE id=? AND record_id=?', (revision, ident)).fetchone()
            if row['version'] != version or not rev:
                fail('knowledge_version', '资料或修订版本已变化', 409)
            if action in ('publish', 'reject'):
                if rev['status'] not in ('pending', 'source'):
                    fail('knowledge_revision', '只能确认待核版本', 409)
                if self.settings.knowledge_auth_required and rev['author'] == user['id']:
                    fail('knowledge_independent_review', '只能独立审核待核版本，贡献者不可自审', 409)
                if action == 'publish':
                    self.index(db, row, revision, json.loads(rev['content']))
                    if row['active_revision'] and row['active_revision'] != revision:
                        db.execute("UPDATE revisions SET status='retired' WHERE id=?", (row['active_revision'],))
                    db.execute('UPDATE records SET active_revision=?,suppressed=0 WHERE id=?', (revision, ident))
                    confirmation = '人工独立审核通过' if self.settings.knowledge_auth_required else '人工已确认（免登录共享模式）'
                    db.execute("UPDATE records SET state='ready',detail=? WHERE id=?", (confirmation+'；不代表设备执行或质量放行', ident))
                elif row['active_revision'] == revision:
                    self.index(db,row,revision,[])
                    db.execute('UPDATE records SET active_revision=NULL,suppressed=1 WHERE id=?', (ident,))
            elif action == 'withdraw':
                if row['active_revision'] != revision:
                    fail('knowledge_revision', '只能撤回当前生效版本', 409)
                self.index(db, row, revision, [])
                db.execute('UPDATE records SET active_revision=NULL,suppressed=1 WHERE id=?', (ident,))
            elif action == 'restore':
                if rev['status'] != 'retired' or not rev['reviewer']:
                    fail('knowledge_revision', '只能恢复曾经人工确认通过的历史版本', 409)
                self.index(db, row, revision, json.loads(rev['content']))
                if row['active_revision']:
                    db.execute("UPDATE revisions SET status='retired' WHERE id=?", (row['active_revision'],))
                db.execute('UPDATE records SET active_revision=?,suppressed=0 WHERE id=?', (revision, ident))
            status = {'publish': 'published', 'reject': 'rejected', 'withdraw': 'retired', 'restore': 'published'}[action]
            db.execute('UPDATE revisions SET status=?,reviewer=? WHERE id=?', (status, user['id'], revision))
            db.execute('UPDATE records SET version=version+1 WHERE id=?', (ident,))
            self.audit(db, user['id'], 'revision.'+action, ident, {'revision': revision, 'reason': reason,
                       'review_mode': 'independent_accounts' if self.settings.knowledge_auth_required else 'local_confirmation',
                       'identity_verified': self.settings.knowledge_auth_required})

    def search(self, user, base_ids, query, limit=5):
        if not base_ids:
            return []
        for base in base_ids:
            self.require(user, base)
        values = list(dict.fromkeys(terms(query)))[:64]
        if not values:
            return []
        automotive = self.settings.industry_policy == 'automotive'
        requested_ids = explicit_identifiers(query) if automotive else set()
        identifiers=[v for v in values if len(v)>=8 and re.search(r'[0-9]',v)
                     and re.fullmatch(r'[a-z0-9_./-]+',v)]
        placeholders = ','.join('?' for _ in base_ids)
        if identifiers:
            keys=','.join('?' for _ in identifiers)
            exact=self.rows('SELECT r.id AS record_id,r.base_id,r.active_revision AS revision_id,r.version,r.filename,r.metadata,r.detail,'
                'v.number,v.status,v.content,b.title AS base_title FROM records r JOIN revisions v ON v.id=r.active_revision '
                'JOIN bases b ON b.id=r.base_id '
                f"WHERE r.base_id IN ({placeholders}) AND v.status IN ('source','published') AND "
                f"(lower(r.filename) IN ({keys}) OR lower(json_extract(r.metadata,'$.source_record')) IN ({keys}) "
                f"OR lower(json_extract(r.metadata,'$.source_provenance.reference_id')) IN ({keys})) ORDER BY r.created LIMIT ?",
                (*base_ids,*identifiers,*identifiers,*identifiers,limit))
            if exact:
                if requested_ids:
                    exact = [item for item in exact if requested_ids.intersection(
                        terms(item['filename'] + ' ' + lookup_values(json.loads(item['metadata']))))]
                if not exact:
                    return []
                for item in exact:
                    pages=json.loads(item.pop('content'))
                    if automotive:
                        # The source description is available in metadata. Give
                        # the actual technical pages the exact-lookup text budget.
                        pages.sort(key=lambda page: page.get('source_kind') == 'unverified_source_labels')
                    item.update(id='reference:'+item['record_id'],metadata=json.loads(item['metadata']),
                        text='\n'.join(p['location']+'\n'+p['text'] for p in pages)[:3000],
                        location='资料编号精确匹配；当前版本节选，最多3000字符',retrieval_kind='source_identifier_exact')
                return exact
        match = ' OR '.join('"'+v.replace('"', '""')+'"' for v in values)
        rows = self.rows('SELECT c.*,r.filename,r.metadata,r.version,r.detail,v.status,v.number,b.title AS base_title '
                         'FROM search JOIN chunks c ON search.id=c.id JOIN records r ON c.record_id=r.id '
                         'JOIN revisions v ON v.id=c.revision_id JOIN bases b ON b.id=c.base_id '
                         f'WHERE search MATCH ? AND c.base_id IN ({placeholders}) AND r.active_revision=v.id '
                         "AND v.status IN ('source','published') ORDER BY bm25(search),r.created DESC LIMIT ?",
                         (match, *base_ids, min(limit*12, 240) if automotive else min(limit*4, 80)))
        query_terms = set(values) - _QUERY_WORDS
        result, per_record = [], {}
        for r in rows:
            if per_record.get(r['record_id'], 0) >= 2:
                continue
            metadata = json.loads(r['metadata'])
            if automotive:
                # Legacy FTS contains serialized metadata alongside each
                # chunk. Rank candidates with it, but require actual evidence.
                text = r['text'] + ' ' + lookup_values(metadata)
                if r['status'] == 'source':
                    text += ' ' + r['filename']
                supported = set(terms(text))
                if requested_ids and not requested_ids.intersection(supported):
                    continue
                overlap = query_terms.intersection(supported)
                if not overlap or len(overlap) < min(2, len(query_terms)):
                    continue
            per_record[r['record_id']] = per_record.get(r['record_id'], 0)+1
            r['metadata'] = metadata
            result.append(r)
            if len(result) >= limit:
                break
        return result

    def validate_context(self, user, evidence):
        for item in evidence:
            row = self.record(user, item['record_id'])
            if row['active_revision'] != item['revision_id'] or row['version'] != item['version']:
                fail('knowledge_context_changed', '知识依据在处理期间变化，旧回答未提交，请重新查询', 409)

    def retrieval_record(self,user,match):
        self.validate_context(user,[match])
        row=self.one('SELECT r.id AS record_id,r.base_id,r.version,r.filename,r.metadata,r.detail,r.active_revision AS revision_id,'
            'v.number,v.status,v.content,b.title AS base_title,p.payload AS preparation '
            'FROM records r JOIN revisions v ON v.id=r.active_revision JOIN bases b ON b.id=r.base_id '
            'LEFT JOIN preparations p ON p.record_id=r.id WHERE r.id=? AND r.version=? AND r.active_revision=?',
            (match['record_id'],match['version'],match['revision_id']))
        if not row:fail('knowledge_context_changed','知识版本在检索期间变化，请重新查询',409)
        row['metadata']=json.loads(row['metadata'])
        return row

    def search_image(self, user, base_ids, path, limit=3):
        """Actual local appearance matching; deliberately not a semantic embedding model."""
        from .knowledge_processing import appearance_features
        from PIL import Image
        for base in base_ids:
            self.require(user, base)
        if not base_ids:
            return []
        with Image.open(path) as image:
            query = appearance_features(image)
        placeholders = ','.join('?' for _ in base_ids)
        rows = self.rows('SELECT f.features,f.preview,r.id AS record_id,r.active_revision AS revision_id,r.base_id,r.version '
                         'FROM image_features f JOIN records r ON r.id=f.record_id '
                         'JOIN revisions v ON v.id=r.active_revision '
                         f"WHERE r.base_id IN ({placeholders}) AND v.status IN ('source','published')", base_ids)
        candidates = {}
        for row in rows:
            vector = json.loads(row.pop('features'))
            score = sum(a*b for a,b in zip(query, vector, strict=True))
            if row['record_id'] not in candidates or candidates[row['record_id']]['score'] < score:
                row['score']=score
                candidates[row['record_id']] = row
        from .knowledge_sources import focused_context
        result=[]
        for match in sorted(candidates.values(),key=lambda r:r['score'],reverse=True)[:limit]:
            item=self.retrieval_record(user,match)
            pages=json.loads(item.pop('content'));prepared=item.pop('preparation')
            text,location=focused_context(pages,'appearance',match['preview'],json.loads(prepared) if prepared else None)
            item.update(id='image:'+match['record_id'],text=text,location='相似外观检索：'+location,
                        preview=match['preview'],matched_preview=match['preview'],appearance_similarity=round(match['score'],6),
                        retrieval_kind='local_appearance_not_defect_or_causal_probability')
            result.append(item)
        self.validate_context(user,result)
        return result
