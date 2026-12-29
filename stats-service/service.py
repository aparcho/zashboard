#!/usr/bin/env python3
"""Zashboard 采样统计服务；仅使用 Python 标准库。"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hmac
import ipaddress
import json
import mimetypes
import os
from pathlib import Path
import queue
import re
import signal
import sqlite3
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen, build_opener, ProxyHandler
from uuid import uuid4

from app_categories import APP_CATEGORIES, APP_CATEGORY_MAP, classify_host

MONTH_ZONE = timezone(timedelta(hours=8))


def month_key(at=None):
    return datetime.fromtimestamp(time.time() if at is None else at, MONTH_ZONE).strftime('%Y-%m')


def month_start(month):
    if not re.fullmatch(r'\d{4}-(?:0[1-9]|1[0-2])', month):
        raise ValueError('月份格式无效')
    return datetime.strptime(month, '%Y-%m').replace(tzinfo=MONTH_ZONE).timestamp()


UNKNOWN = '未映射'
BUILTIN_NODES = frozenset(('DIRECT', 'REJECT', 'REJECT-DROP', 'PASS', 'COMPATIBLE', 'TAILNET'))
PROTOCOL_TOKENS = frozenset((
    'REALITY', 'SS', 'SHADOWSOCKS', 'HY2', 'HYSTERIA2', 'ANYTLS', 'XHTTP',
    'TUIC', 'VMESS', 'VLESS', 'TROJAN', 'WG', 'WIREGUARD', 'WS', 'GRPC',
))
IP_SUFFIX_TOKENS = frozenset(('V4', 'V6', 'IPV4', 'IPV6', 'PREFER', 'EXIT', 'IEPL', 'CMIN2'))
DIMENSIONS = {
    'device': 'device', 'source_ip': 'source_ip', 'policy': 'policy',
    'node': 'node', 'entry_vps': 'entry_vps', 'exit_vps': 'exit_vps',
    'target_ip': 'target_ip', 'host': 'host', 'vps': 'node', 'app': 'app_category',
}
DIRECT_NODE_NAMES = frozenset(('DIRECT', 'REJECT', 'REJECT-DROP', 'PASS', 'COMPATIBLE'))
DIRECT_NODE_SQL = "UPPER(node) IN ('DIRECT','REJECT','REJECT-DROP','PASS','COMPATIBLE')"
OVERFLOW_HOST = '(其他长尾目标)'
OVERFLOW_IP = '其他'


def ip(value):
    try:
        address = ipaddress.ip_address(str(value).split('%')[0])
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            return str(address.ipv4_mapped)
        return str(address)
    except ValueError:
        raise ValueError('请输入有效的 IPv4 或 IPv6 地址') from None


def text(value, limit=256):
    if not isinstance(value, str) or len(value) > limit or '\x00' in value:
        raise ValueError('文本格式或长度不正确')
    return value.strip()


def resolve_vps_path(node, exact_paths, entry_vps='', exit_vps='', vps_rules=None, auto_parse=True, canonical_map=None):
    canonical_map = canonical_map or {}
    path = exact_paths.get(node)
    if path is not None:
        return list(dict.fromkeys(path))
    mapped = [v for v in (entry_vps, exit_vps) if v and v not in (UNKNOWN, '不适用')]
    if mapped:
        return list(dict.fromkeys(mapped))
    for rule in vps_rules or ():
        try:
            if re.search(rule['pattern'], node):
                return list(dict.fromkeys(rule['vps']))
        except re.error:
            continue
    if not auto_parse:
        return []
    # 模式 1：落地-via-中转-协议（例如 SV-via-SVCN2-Reality、HKT-原生-HKN-via-HKG）；中转在前、落地在后。
    parts = re.split(r'-via-', node, maxsplit=1, flags=re.IGNORECASE)
    if len(parts) == 2:
        resolved = _segment_vps(parts[1], canonical_map) + _segment_vps(parts[0], canonical_map)
        return list(dict.fromkeys(resolved))
    # 模式 2：普通节点，协议标记之前的 VPS 代码（例如 HKL-HKG-v4-XHTTP、HKN-v6-HKS-SS-v6、Legend-LAX-HY2）
    return list(dict.fromkeys(_segment_vps(node, canonical_map)))


VPS_CODE = re.compile(r'^[A-Z][A-Z0-9]{1,7}$')
NON_VPS_TOKENS = frozenset(('DIRECT', 'WARP', 'MO', 'RESIDENTIAL', 'NATIVE'))


def _segment_vps(segment, canonical_map):
    """把节点名片段切成 VPS 代码：优先贪婪匹配已知多段名称（如 LEGEND-LAX），其余只认大写代码。"""
    tokens = [t for t in segment.split('-') if t]
    proto_idx = next((i for i, tok in enumerate(tokens) if tok.upper() in PROTOCOL_TOKENS), len(tokens))
    tokens = tokens[:proto_idx]
    result = []
    i = 0
    while i < len(tokens):
        matched = False
        for j in range(len(tokens), i + 1, -1):
            joined = '-'.join(tokens[i:j]).upper()
            if joined in canonical_map:
                result.append(canonical_map[joined])
                i = j
                matched = True
                break
        if matched:
            continue
        tok = tokens[i]
        upper = tok.upper()
        if upper in canonical_map:
            result.append(canonical_map[upper])
        elif tok.isascii() and VPS_CODE.match(tok) and upper not in IP_SUFFIX_TOKENS and upper not in NON_VPS_TOKENS:
            result.append(tok)
        i += 1
    return result


class Store:
    def __init__(self, path, retention_days=90, detail_retention_days=None, max_targets_per_minute=256, app_domain_rules=None):
        self.path = str(path)
        self._is_memory = self.path == ':memory:' or self.path.startswith('file::memory:')
        self.lock = threading.RLock()
        self._read_pool = queue.LifoQueue(maxsize=4)
        self.db = sqlite3.connect(self.path, check_same_thread=False, timeout=5)
        self.db.row_factory = sqlite3.Row
        self.retention = max(1, int(retention_days))
        self.detail_retention = max(1, min(self.retention, int(detail_retention_days))) if detail_retention_days else min(self.retention, 30)
        self.max_targets_per_minute = max(0, int(max_targets_per_minute))
        self.app_domain_rules = {str(k).strip().lower().rstrip('.'): str(v) for k, v in (app_domain_rules or {}).items()}
        self._version = 0
        self._query_cache = {}
        self._query_cache_lock = threading.Lock()
        self._target_cap_minute = -1
        self._minute_targets = set()
        self.db.executescript('''
        PRAGMA journal_mode=WAL;
        PRAGMA synchronous=NORMAL;
        PRAGMA foreign_keys=ON;
        PRAGMA busy_timeout=5000;
        PRAGMA temp_store=MEMORY;
        PRAGMA cache_size=-8000;
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS devices(id TEXT PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS bindings(ip TEXT NOT NULL, device TEXT NOT NULL REFERENCES devices(id),
          since REAL NOT NULL, until REAL, PRIMARY KEY(ip,since));
        CREATE UNIQUE INDEX IF NOT EXISTS active_binding ON bindings(ip) WHERE until IS NULL;
        CREATE TABLE IF NOT EXISTS nodes(node TEXT PRIMARY KEY, entry_vps TEXT NOT NULL, exit_vps TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS snapshots(id TEXT PRIMARY KEY, upload INTEGER NOT NULL, download INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS buckets(minute INTEGER NOT NULL, device TEXT NOT NULL,
          source_ip TEXT NOT NULL, policy TEXT NOT NULL, node TEXT NOT NULL,
          entry_vps TEXT NOT NULL, exit_vps TEXT NOT NULL, target_ip TEXT NOT NULL, host TEXT NOT NULL,
          upload INTEGER NOT NULL, download INTEGER NOT NULL,
          PRIMARY KEY(minute,device,source_ip,policy,node,entry_vps,exit_vps,target_ip,host));
        CREATE TABLE IF NOT EXISTS buckets_hourly(hour INTEGER NOT NULL, device TEXT NOT NULL,
          source_ip TEXT NOT NULL, policy TEXT NOT NULL, node TEXT NOT NULL,
          entry_vps TEXT NOT NULL, exit_vps TEXT NOT NULL,
          upload INTEGER NOT NULL, download INTEGER NOT NULL,
          PRIMARY KEY(hour,device,source_ip,policy,node,entry_vps,exit_vps));
        CREATE TABLE IF NOT EXISTS app_hourly(hour INTEGER NOT NULL, device TEXT NOT NULL,
          source_ip TEXT NOT NULL, policy TEXT NOT NULL, node TEXT NOT NULL, app_category TEXT NOT NULL,
          upload INTEGER NOT NULL, download INTEGER NOT NULL, conns INTEGER NOT NULL DEFAULT 0,
          PRIMARY KEY(hour,device,source_ip,policy,node,app_category));
        CREATE TABLE IF NOT EXISTS coverage(minute INTEGER PRIMARY KEY, upload INTEGER NOT NULL,
          download INTEGER NOT NULL, observed_upload INTEGER NOT NULL, observed_download INTEGER NOT NULL,
          samples INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS events(at REAL NOT NULL, kind TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS chain_totals(name TEXT PRIMARY KEY, upload INTEGER NOT NULL,
          download INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS chain_monthly(month TEXT NOT NULL, name TEXT NOT NULL,
          upload INTEGER NOT NULL, download INTEGER NOT NULL, PRIMARY KEY(month,name));
        CREATE TABLE IF NOT EXISTS source_monthly(month TEXT NOT NULL, device TEXT NOT NULL,
          source_ip TEXT NOT NULL, upload INTEGER NOT NULL, download INTEGER NOT NULL,
          PRIMARY KEY(month,device,source_ip));
        CREATE TABLE IF NOT EXISTS device_origins(device TEXT PRIMARY KEY, origin TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS timeline_events(id INTEGER PRIMARY KEY AUTOINCREMENT,
          ts REAL NOT NULL, grp TEXT NOT NULL, kind TEXT NOT NULL, tone TEXT NOT NULL,
          device TEXT NOT NULL DEFAULT '', title TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '');
        CREATE INDEX IF NOT EXISTS idx_timeline_ts ON timeline_events(ts DESC);
        CREATE INDEX IF NOT EXISTS idx_timeline_grp_ts ON timeline_events(grp, ts DESC);
        PRAGMA user_version=6;
        ''')

        with self.db:
            if not self.meta('monthly_migrated'):
                # Lifetime chain totals are exact only when the entire interval is in one month.
                since = self.meta('chain_since')
                checkpoint = self.meta('checkpoint')
                if since is not None and checkpoint and month_key(since) == month_key(checkpoint['at']):
                    self.db.execute('INSERT INTO chain_monthly SELECT ?,name,upload,download FROM chain_totals', (month_key(since),))
                self.db.execute("""INSERT INTO source_monthly SELECT strftime('%Y-%m',minute,'unixepoch','+8 hours'),
                    device,source_ip,SUM(upload),SUM(download) FROM buckets GROUP BY 1,2,3""")
                self.set_meta('monthly_migrated', True)
            if not self.meta('hourly_migrated'):
                self.db.execute("""INSERT OR REPLACE INTO buckets_hourly
                    SELECT CAST(minute/3600 AS INTEGER)*3600,device,source_ip,policy,node,entry_vps,exit_vps,
                    SUM(upload),SUM(download) FROM buckets GROUP BY 1,2,3,4,5,6,7""")
                self.set_meta('hourly_migrated', True)
            if not self.meta('app_hourly_migrated'):
                app_rows = {}
                for r in self.db.execute("""SELECT CAST(minute/3600 AS INTEGER)*3600 AS hour,
                    device,source_ip,policy,node,host,SUM(upload) AS up,SUM(download) AS down
                    FROM buckets GROUP BY 1,2,3,4,5,6"""):
                    cat = classify_host(r['host'], self.app_domain_rules)
                    key = (r['hour'], r['device'], r['source_ip'], r['policy'], r['node'], cat)
                    prev = app_rows.get(key)
                    app_rows[key] = (prev[0] + r['up'], prev[1] + r['down']) if prev else (r['up'], r['down'])
                if app_rows:
                    self.db.executemany(
                        'INSERT OR REPLACE INTO app_hourly VALUES (?,?,?,?,?,?,?,?,0)',
                        [(*k, v[0], v[1]) for k, v in app_rows.items()],
                    )
                self.set_meta('app_hourly_migrated', True)
            if not self.meta('timeline_migrated'):
                kind_map = {
                    'baseline': ('ok', '统计服务冷启动建立基线', '首次采样不导入启动前历史'),
                    'reset': ('warn', 'Mihomo 内核重启或计数重置', '已重新建立采样基线'),
                    'gap': ('warn', '采样间隔异常或重连恢复', '断线期间不回填，已重建基线'),
                    'fetch_error': ('bad', 'Mihomo 接口请求失败', '采集暂时中断'),
                }
                rows = []
                for r in self.db.execute('SELECT at,kind FROM events ORDER BY at ASC'):
                    tone, title, detail = kind_map.get(r['kind'], ('warn', f"系统事件：{r['kind']}", ''))
                    rows.append((r['at'], 'system', r['kind'], tone, '', title, detail))
                if rows:
                    self.db.executemany(
                        'INSERT INTO timeline_events(ts,grp,kind,tone,device,title,detail) VALUES (?,?,?,?,?,?,?)',
                        rows,
                    )
                self.set_meta('timeline_migrated', True)

        # 内存快照与批量落盘缓冲；避免每秒全量删插 snapshots 表和频繁 fsync。
        self._snapshots = {
            r['id']: (r['upload'], r['download'])
            for r in self.db.execute('SELECT id,upload,download FROM snapshots')
        }
        self._pending_chain = {}
        self._pending_chain_monthly = {}
        self._pending_source_monthly = {}
        self._pending_buckets = {}
        self._pending_hourly = {}
        self._pending_app_hourly = {}
        self._pending_coverage = {}
        self._pending_events = []
        self._pending_timeline = []
        self._proxy_now = {}
        self._proxy_now_ready = False
        self._presence = {}
        self._presence_ready = False
        self._router_presence_ready = False
        self._discovery_seeded = False
        self._live_rates = {}
        self._live_total = (0.0, 0.0, 0.0)
        self._router_topology = {'aps': [], 'clients': {}, 'router_host': '', 'updated_at': 0.0}
        self._checkpoint = self.meta('checkpoint')
        self._chain_since = self.meta('chain_since')
        self._interrupted = bool(self.meta('interrupted', False))
        self._last_error_at = self.meta('last_error_at')
        self._dirty = False

    @contextmanager
    def read_conn(self):
        if self._is_memory:
            with self.lock:
                yield self.db
            return
        try:
            conn = self._read_pool.get_nowait()
        except queue.Empty:
            conn = sqlite3.connect(f'file:{self.path}?mode=ro', uri=True, check_same_thread=False, timeout=5)
            conn.row_factory = sqlite3.Row
            conn.executescript('PRAGMA query_only=ON; PRAGMA busy_timeout=5000; PRAGMA temp_store=MEMORY; PRAGMA cache_size=-8000;')
        try:
            yield conn
        finally:
            try:
                self._read_pool.put_nowait(conn)
            except queue.Full:
                conn.close()

    def close(self):
        self.flush()
        while True:
            try:
                self._read_pool.get_nowait().close()
            except queue.Empty:
                break
        with self.lock:
            self.db.close()

    def meta(self, key, default=None, conn=None):
        db = conn if conn is not None else self.db
        row = db.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_meta(self, key, value):
        self.db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (key, json.dumps(value)))

    def flush(self):
        with self.lock:
            if not self._dirty:
                return
            with self.db:
                if self._chain_since is not None:
                    self.set_meta('chain_since', self._chain_since)
                if self._pending_events:
                    self.db.executemany('INSERT INTO events VALUES (?,?)', self._pending_events)
                    self._pending_events.clear()
                if self._pending_timeline:
                    self.db.executemany(
                        'INSERT INTO timeline_events(ts,grp,kind,tone,device,title,detail) VALUES (?,?,?,?,?,?,?)',
                        self._pending_timeline,
                    )
                    self._pending_timeline.clear()
                if self._pending_chain:
                    self.db.executemany(
                        '''INSERT INTO chain_totals VALUES (?,?,?) ON CONFLICT(name)
                          DO UPDATE SET upload=upload+excluded.upload, download=download+excluded.download''',
                        [(k, v[0], v[1]) for k, v in self._pending_chain.items()],
                    )
                    self._pending_chain.clear()
                if self._pending_chain_monthly:
                    self.db.executemany(
                        '''INSERT INTO chain_monthly VALUES (?,?,?,?) ON CONFLICT(month,name)
                          DO UPDATE SET upload=upload+excluded.upload, download=download+excluded.download''',
                        [(k[0], k[1], v[0], v[1]) for k, v in self._pending_chain_monthly.items()],
                    )
                    self._pending_chain_monthly.clear()
                if self._pending_source_monthly:
                    self.db.executemany(
                        '''INSERT INTO source_monthly VALUES (?,?,?,?,?) ON CONFLICT(month,device,source_ip)
                          DO UPDATE SET upload=upload+excluded.upload, download=download+excluded.download''',
                        [(k[0], k[1], k[2], v[0], v[1]) for k, v in self._pending_source_monthly.items()],
                    )
                    self._pending_source_monthly.clear()
                if self._pending_buckets:
                    self.db.executemany(
                        '''INSERT INTO buckets VALUES (?,?,?,?,?,?,?,?,?,?,?)
                          ON CONFLICT DO UPDATE SET upload=upload+excluded.upload, download=download+excluded.download''',
                        [(*k, v[0], v[1]) for k, v in self._pending_buckets.items()],
                    )
                    self._pending_buckets.clear()
                if self._pending_hourly:
                    self.db.executemany(
                        '''INSERT INTO buckets_hourly VALUES (?,?,?,?,?,?,?,?,?)
                          ON CONFLICT DO UPDATE SET upload=upload+excluded.upload, download=download+excluded.download''',
                        [(*k, v[0], v[1]) for k, v in self._pending_hourly.items()],
                    )
                    self._pending_hourly.clear()
                if self._pending_app_hourly:
                    self.db.executemany(
                        '''INSERT INTO app_hourly VALUES (?,?,?,?,?,?,?,?,?)
                          ON CONFLICT DO UPDATE SET upload=upload+excluded.upload, download=download+excluded.download,
                          conns=conns+excluded.conns''',
                        [(*k, v[0], v[1], v[2]) for k, v in self._pending_app_hourly.items()],
                    )
                    self._pending_app_hourly.clear()
                if self._pending_coverage:
                    self.db.executemany(
                        '''INSERT INTO coverage VALUES (?,?,?,?,?,?) ON CONFLICT(minute) DO UPDATE SET
                          upload=upload+excluded.upload, download=download+excluded.download,
                          observed_upload=observed_upload+excluded.observed_upload,
                          observed_download=observed_download+excluded.observed_download, samples=samples+excluded.samples''',
                        [(k, v[0], v[1], v[2], v[3], v[4]) for k, v in self._pending_coverage.items()],
                    )
                    self._pending_coverage.clear()
                if self._checkpoint is not None:
                    self.set_meta('checkpoint', self._checkpoint)
                    self.db.execute('DELETE FROM snapshots')
                    if self._snapshots:
                        self.db.executemany(
                            'INSERT INTO snapshots VALUES (?,?,?)',
                            [(cid, vals[0], vals[1]) for cid, vals in self._snapshots.items()],
                        )
                self.set_meta('interrupted', self._interrupted)
                self.set_meta('last_error_at', self._last_error_at)
                now = self._checkpoint['at'] if self._checkpoint else time.time()
                if self.meta('last_prune', 0) < now - 3600:
                    detail_cutoff = int((now - self.detail_retention * 86400) // 60) * 60
                    summary_cutoff = int((now - self.retention * 86400) // 3600) * 3600
                    self.db.execute('DELETE FROM buckets WHERE minute < ?', (detail_cutoff,))
                    self.db.execute('DELETE FROM buckets_hourly WHERE hour < ?', (summary_cutoff,))
                    self.db.execute('DELETE FROM app_hourly WHERE hour < ?', (summary_cutoff,))
                    self.db.execute('DELETE FROM coverage WHERE minute < ?', (summary_cutoff,))
                    self.db.execute('DELETE FROM events WHERE at < ?', (summary_cutoff,))
                    self.db.execute('DELETE FROM timeline_events WHERE ts < ?', (summary_cutoff,))
                    self.set_meta('last_prune', now)
            self._dirty = False
            self._version += 1

    def sample(self, payload, policies=None, now=None, interval=1, commit=True):
        now = time.time() if now is None else now
        # Reject malformed samples before changing any checkpoints.
        for key in ('uploadTotal', 'downloadTotal'):
            if type(payload.get(key)) is not int or payload[key] < 0:
                raise ValueError('连接总计数无效')
        connections = payload.get('connections')
        if not isinstance(connections, list):
            raise ValueError('连接数组无效')
        for c in connections:
            if not isinstance(c.get('id'), str) or any(type(c.get(k)) is not int or c[k] < 0 for k in ('upload', 'download')):
                raise ValueError('连接计数无效')
        with self.lock:
            if self._chain_since is None:
                self._chain_since = now
            previous = self._checkpoint
            cold = previous is None
            gap = previous is not None and (now - previous['at'] > max(interval * 3, 5) or now < previous['at'])
            reset = previous is not None and any(payload[k] < previous[k] for k in ('uploadTotal', 'downloadTotal'))
            recovery = bool(self._interrupted)
            baseline = cold or gap or reset or recovery
            if baseline:
                ev_kind = 'baseline' if cold else 'reset' if reset else 'gap'
                self._pending_events.append((now, ev_kind))
                if ev_kind == 'reset':
                    self._pending_timeline.append((now, 'system', 'reset', 'warn', '', 'Mihomo 内核重启或计数重置', '已重新建立采样基线'))
                elif ev_kind == 'gap':
                    self._pending_timeline.append((now, 'system', 'gap', 'warn', '', '采样间隔异常或重连恢复', '断线期间不回填，已重建基线'))
            bindings = {r['ip']: r['device'] for r in self.db.execute('SELECT ip,device FROM bindings WHERE until IS NULL')}
            device_names = {r['id']: r['name'] for r in self.db.execute('SELECT id,name FROM devices')}
            nodes = {r['node']: (r['entry_vps'], r['exit_vps']) for r in self.db.execute('SELECT node,entry_vps,exit_vps FROM nodes')}
            minute = int(now // 60) * 60
            hour = int(now // 3600) * 3600
            mkey = month_key(now)
            if minute != self._target_cap_minute:
                self._target_cap_minute = minute
                self._minute_targets.clear()
            observed_up = observed_down = 0
            active_devices = {}
            per_ip_delta = {}
            next_snapshots = {}
            for c in connections:
                cid = c['id']
                if cid in next_snapshots:
                    continue
                cur_up, cur_down = c['upload'], c['download']
                next_snapshots[cid] = (cur_up, cur_down)
                old = self._snapshots.get(cid)
                is_new_conn = old is None
                up = down = 0
                if not baseline:
                    up = max(0, cur_up - old[0]) if old else cur_up
                    down = max(0, cur_down - old[1]) if old else cur_down
                observed_up += up
                observed_down += down
                m = c.get('metadata') or {}
                raw_src = m.get('sourceIP', '')
                try:
                    source = ip(raw_src)
                except ValueError:
                    source = str(raw_src or '本机/未知')[:128]
                dev_id = bindings.get(source, '')
                if dev_id:
                    active_devices[dev_id] = (device_names.get(dev_id, source), source)
                if up or down:
                    prev_d = per_ip_delta.get(source)
                    per_ip_delta[source] = (prev_d[0] + up, prev_d[1] + down) if prev_d else (up, down)
                    chain = c.get('chains') or []
                    # Each connection contributes once to every actual chain member.
                    # Nested groups overlap; never sum these counters into global totals.
                    for member in set(str(n) for n in chain if isinstance(n, str) and n):
                        prev_c = self._pending_chain.get(member)
                        self._pending_chain[member] = (prev_c[0] + up, prev_c[1] + down) if prev_c else (up, down)
                        cm_key = (mkey, member)
                        prev_cm = self._pending_chain_monthly.get(cm_key)
                        self._pending_chain_monthly[cm_key] = (prev_cm[0] + up, prev_cm[1] + down) if prev_cm else (up, down)
                    node = str(chain[0]) if chain else '未知节点'
                    policy = (policies or {}).get((c.get('rule'), c.get('rulePayload')))
                    policy = policy or (str(chain[-1]) if chain else str(c.get('rule') or '未知策略'))
                    mapping = nodes.get(node)
                    direct = node.upper() in DIRECT_NODE_NAMES
                    entry = mapping[0] if mapping else ('不适用' if direct else UNKNOWN)
                    exit_ = mapping[1] if mapping else ('不适用' if direct else UNKNOWN)
                    raw_dst = str(m.get('destinationIP') or '未知')[:128]
                    raw_host = str(m.get('host') or '')[:512]
                    app_cat = classify_host(raw_host or raw_dst, self.app_domain_rules)
                    # 单分钟高基数目标封顶保护，防止 P2P/扫描撑爆 buckets 明细表。
                    target_pair = (raw_dst, raw_host)
                    if self.max_targets_per_minute > 0:
                        if target_pair not in self._minute_targets:
                            if len(self._minute_targets) >= self.max_targets_per_minute:
                                raw_dst, raw_host = OVERFLOW_IP, OVERFLOW_HOST
                            else:
                                self._minute_targets.add(target_pair)
                    sm_key = (mkey, dev_id, source)
                    prev_sm = self._pending_source_monthly.get(sm_key)
                    self._pending_source_monthly[sm_key] = (prev_sm[0] + up, prev_sm[1] + down) if prev_sm else (up, down)
                    b_key = (minute, dev_id, source, policy, node, entry, exit_, raw_dst, raw_host)
                    prev_b = self._pending_buckets.get(b_key)
                    self._pending_buckets[b_key] = (prev_b[0] + up, prev_b[1] + down) if prev_b else (up, down)
                    h_key = (hour, dev_id, source, policy, node, entry, exit_)
                    prev_h = self._pending_hourly.get(h_key)
                    self._pending_hourly[h_key] = (prev_h[0] + up, prev_h[1] + down) if prev_h else (up, down)
                    ah_key = (hour, dev_id, source, policy, node, app_cat)
                    conn_inc = 1 if is_new_conn else 0
                    prev_ah = self._pending_app_hourly.get(ah_key)
                    self._pending_app_hourly[ah_key] = (prev_ah[0] + up, prev_ah[1] + down, prev_ah[2] + conn_inc) if prev_ah else (up, down, conn_inc)
            self._snapshots = next_snapshots
            self._observe_presence_locked(active_devices, now)
            # Global deltas and attributed deltas are independent: never manufacture per-device traffic.
            total_up = 0 if baseline else payload['uploadTotal'] - previous['uploadTotal']
            total_down = 0 if baseline else payload['downloadTotal'] - previous['downloadTotal']
            if not baseline and previous and now > previous['at']:
                dt = max(0.2, now - previous['at'])
                for src_ip, (du, dd) in per_ip_delta.items():
                    self._live_rates[src_ip] = (du / dt, dd / dt, now)
                stale_before = now - max(6.0, interval * 4.0)
                for src_ip in [k for k, v in self._live_rates.items() if v[2] < stale_before]:
                    self._live_rates.pop(src_ip, None)
                self._live_total = (max(0.0, total_up / dt), max(0.0, total_down / dt), now)
            prev_cov = self._pending_coverage.get(minute)
            if prev_cov:
                self._pending_coverage[minute] = (
                    prev_cov[0] + total_up, prev_cov[1] + total_down,
                    prev_cov[2] + observed_up, prev_cov[3] + observed_down, prev_cov[4] + 1,
                )
            else:
                self._pending_coverage[minute] = (total_up, total_down, observed_up, observed_down, 1)
            self._checkpoint = {'at': now, 'uploadTotal': payload['uploadTotal'], 'downloadTotal': payload['downloadTotal']}
            self._interrupted = False
            self._last_error_at = None
            self._dirty = True
            if commit or baseline:
                self.flush()

    def failure(self, now=None):
        with self.lock:
            at = time.time() if now is None else now
            if not self._interrupted:
                self._pending_events.append((at, 'fetch_error'))
                self._pending_timeline.append((at, 'system', 'fetch_error', 'bad', '', 'Mihomo 接口请求失败', '采集暂时中断'))
            self._interrupted = True
            self._last_error_at = at
            self._dirty = True
            self.flush()

    def _format_duration(self, seconds):
        sec = max(0, int(seconds))
        if sec < 60:
            return f'{sec} 秒'
        mins = sec // 60
        if mins < 60:
            return f'{mins} 分钟'
        hrs, rem = divmod(mins, 60)
        if hrs < 24:
            return f'{hrs} 小时 {rem} 分钟' if rem else f'{hrs} 小时'
        days, rem_h = divmod(hrs, 24)
        return f'{days} 天 {rem_h} 小时'

    def _lookup_cached_link(self, dev_id, src_ip, now):
        topo = self._router_topology
        if not topo or not topo.get('clients') or now - topo.get('updated_at', 0) > 300:
            return ''
        info = None
        if dev_id.startswith('auto:'):
            info = topo['clients'].get(dev_id[5:].lower())
        if not info and src_ip:
            for item in topo['clients'].values():
                if item.get('ip') == src_ip:
                    info = item
                    break
        if not info:
            return ''
        band = info.get('band') or ''
        rssi = info.get('rssi') or ''
        return f'{band} ({rssi} dBm)' if (band and rssi and band != '有线') else band

    def _observe_presence_locked(self, active_devices, now, offline_grace=180):
        # 双源离线防抖设为 150s（覆盖至少两次 60s 主路由轮询，容忍 2.4G↔5G 漫游切换与进门弱信号空窗）。
        grace = 150 if self._router_presence_ready else offline_grace
        if not self._presence_ready:
            for dev_id, (name, src_ip) in active_devices.items():
                self._presence[dev_id] = {'online': True, 'since': now, 'last_seen': now, 'name': name, 'ip': src_ip}
            self._presence_ready = True
            return
        for dev_id, (name, src_ip) in active_devices.items():
            state = self._presence.get(dev_id)
            if not state or not state['online']:
                self._presence[dev_id] = {'online': True, 'since': now, 'last_seen': now, 'name': name, 'ip': src_ip}
                link_desc = self._lookup_cached_link(dev_id, src_ip, now)
                detail = ' · '.join(p for p in ['设备上线', link_desc, src_ip] if p) if link_desc else f'设备上线 ({src_ip})'
                self._pending_timeline.append((now, 'presence', 'online', 'ok', dev_id, name, detail))
            else:
                state['last_seen'] = now
                state['name'] = name
                state['ip'] = src_ip
        for dev_id, state in list(self._presence.items()):
            if state['online'] and now - state['last_seen'] >= grace:
                state['online'] = False
                dur = self._format_duration(state['last_seen'] - state['since'])
                self._pending_timeline.append((now, 'presence', 'offline', 'off', dev_id, state['name'], f'设备离线 · 本次在线 {dur}'))

    def update_router_presence(self, online_clients, now=None):
        """融合主路由 AiMesh 物理在线列表（Wi-Fi 频段/RSSI/有线），避免设备静默误报离线。"""
        if not isinstance(online_clients, dict) or not online_clients:
            return
        at = time.time() if now is None else float(now)
        with self.lock:
            bindings = {r['ip']: r['device'] for r in self.db.execute('SELECT ip,device FROM bindings WHERE until IS NULL')}
            device_names = {r['id']: r['name'] for r in self.db.execute('SELECT id,name FROM devices')}
            events_to_write = []
            for mac, info in online_clients.items():
                src_ip = info.get('ip') or ''
                dev_id = bindings.get(src_ip) or ('auto:' + mac if ('auto:' + mac) in device_names else '')
                if not dev_id:
                    continue
                name = device_names.get(dev_id, src_ip or mac)
                band = info.get('band') or ''
                rssi = info.get('rssi') or ''
                link_desc = f'{band} ({rssi} dBm)' if (band and rssi and band != '有线') else band
                detail = ' · '.join(p for p in ['设备上线', link_desc, src_ip] if p)
                state = self._presence.get(dev_id)
                if not self._router_presence_ready:
                    if not state or not state['online']:
                        self._presence[dev_id] = {'online': True, 'since': at, 'last_seen': at, 'name': name, 'ip': src_ip}
                    else:
                        state['last_seen'] = max(state['last_seen'], at)
                        state['name'] = name
                    continue
                if not state or not state['online']:
                    self._presence[dev_id] = {'online': True, 'since': at, 'last_seen': at, 'name': name, 'ip': src_ip}
                    events_to_write.append((at, 'presence', 'online', 'ok', dev_id, name, detail))
                else:
                    state['last_seen'] = max(state['last_seen'], at)
                    state['name'] = name
                    if src_ip:
                        state['ip'] = src_ip
            self._router_presence_ready = True
            self._presence_ready = True
            if events_to_write:
                with self.db:
                    self.db.executemany(
                        'INSERT INTO timeline_events(ts,grp,kind,tone,device,title,detail) VALUES (?,?,?,?,?,?,?)',
                        events_to_write,
                    )
                    self._version += 1

    def update_router_topology(self, topology, router_host='', now=None):
        """缓存主路由 AiMesh 拓扑树（AP 节点与终端物理归属）。"""
        if not isinstance(topology, dict):
            return
        at = time.time() if now is None else float(now)
        with self.lock:
            self._router_topology = {
                'aps': list(topology.get('aps') or []),
                'clients': dict(topology.get('clients') or {}),
                'router_host': str(router_host or '').strip(),
                'updated_at': at,
            }

    _OUI_VENDORS = {
        # Apple
        '00:1c:b3': 'Apple', '00:25:00': 'Apple', '28:cf:da': 'Apple', '3c:15:c2': 'Apple',
        '40:a6:d9': 'Apple', '50:bc:96': 'Apple', '64:a2:f9': 'Apple', '70:56:81': 'Apple',
        '7c:d1:c3': 'Apple', '88:66:a5': 'Apple', 'a4:83:e7': 'Apple', 'ac:bc:32': 'Apple',
        'bc:52:b7': 'Apple', 'c0:c7:db': 'Apple', 'd0:d2:b0': 'Apple', 'd4:a3:3d': 'Apple',
        'dc:a9:04': 'Apple', 'f0:18:98': 'Apple', 'f4:5c:89': 'Apple',
        # 小米 / 米家 / Aqara / 绿米
        '04:cf:8c': 'Xiaomi / 米家', '28:6c:07': 'Xiaomi / 米家', '34:ce:00': 'Xiaomi / 米家',
        '50:ec:50': 'Xiaomi / 米家', '54:48:e6': 'Aqara / 绿米', '64:90:c1': 'Xiaomi / 米家',
        '78:11:dc': 'Xiaomi / 米家', '7c:49:eb': 'Xiaomi / 米家', '9c:99:a0': 'Xiaomi / 米家',
        'b0:e2:35': 'Xiaomi / 米家', 'f0:b4:29': 'Xiaomi / 米家',
        # 华硕 / 路由器 / 网络
        '24:4b:fe': 'ASUS / 华硕', '60:cf:84': 'ASUS / 华硕', '04:d4:c4': 'ASUS / 华硕',
        'ac:9e:17': 'ASUS / 华硕', 'bc:ee:7b': 'ASUS / 华硕', '00:aa:bb': '以太网适配器',
        # 虚拟化 / 服务器 / NAS
        'bc:24:11': 'Proxmox VE', '00:0c:29': 'VMware', '52:54:00': 'QEMU / KVM',
        '00:11:32': 'Synology / 群晖', '00:14:ee': 'Western Digital', 'b8:27:eb': 'Raspberry Pi',
        'dc:a6:32': 'Raspberry Pi', 'e4:5f:01': 'Raspberry Pi',
        # 影音 / 游戏 / 显卡 / PC
        '00:04:4b': 'NVIDIA', 'e4:0d:36': 'Intel / PC', '6c:1f:f7': 'Intel / PC',
        '08:e9:f6': '智能家电 / IoT', '00:1f:a7': 'Sony', '7c:bb:8a': 'Nintendo',
        '98:b6:e9': 'Nintendo', 'dc:68:eb': 'Nintendo', '00:0e:58': 'Sonos',
        # 常见 IoT 模组（乐鑫 / 涂鸦 / 海康 / 华为 / 三星）
        '24:0a:c4': 'Espressif (ESP IoT)', '30:ae:a4': 'Espressif (ESP IoT)',
        '7c:9e:bd': 'Espressif (ESP IoT)', 'a4:cf:12': 'Espressif (ESP IoT)',
        '10:d5:61': 'Tuya / 涂鸦 IoT', 'd8:1f:12': 'Tuya / 涂鸦 IoT',
        '28:57:be': 'Hikvision / 海康', '44:19:b6': 'Hikvision / 海康',
        '00:e0:fc': 'Huawei / 华为', '48:46:fb': 'Huawei / 华为',
        '00:16:32': 'Samsung', '5c:3c:27': 'Samsung',
    }

    @classmethod
    def _lookup_vendor(cls, mac):
        m = str(mac or '').strip().lower()
        if len(m) < 8 or ':' not in m:
            return ''
        prefix = m[:8]
        if prefix in cls._OUI_VENDORS:
            return cls._OUI_VENDORS[prefix]
        try:
            first_octet = int(m[:2], 16)
            if first_octet & 0x02:
                return '随机 MAC（隐私地址）'
        except ValueError:
            pass
        return ''

    @staticmethod
    def _classify_device(name, mac='', band=''):
        low = str(name or '').lower()
        m = str(mac or '').lower()
        # 服务器 / 网络设备
        if (
            any(k in low for k in ('proxmox', 'pve', 'debian', 'ubuntu', 'openwrt', 'nas', 'fnos', 'synology',
                                   'unraid', 'docker', 'linux', 'raspberry', 'server', 'be88u', 'rt-', 'router',
                                   'ap-', 'switch', 'mikrotik', 'esxi', 'truenas', 'istore', 'immortal'))
            or m.startswith(('bc:24:11', '00:14:ee', '00:0c:29', '52:54:00'))
        ):
            return 'server', 'server'
        # 影音与音频
        if any(k in low for k in ('appletv', 'apple-tv', 'apple tv', 'homepod', 'tv', 'sony', 'lgwebos',
                                  'sonos', 'bose', 'marshall', 'speaker', 'audio', 'shield', 'firetv',
                                  'playstation', 'ps5', 'ps4', 'xbox', 'nintendo', 'airplay', 'projector', 'atv')):
            return 'media', 'tv'
        # 智能家居 IoT
        if (
            any(k in low for k in ('xiaomi', 'mijia', 'aqara', 'tuya', 'esp', 'yeelight', 'roborock', 'dreame',
                                   'camera', 'cam', 'sensor', 'lamp', 'light', 'plug', 'curtain', 'vacuum',
                                   'washer', 'fridge', 'aircon', 'midea', 'gree', 'haier', 'switchbot',
                                   'homekit', 'matter', 'iot', 'lumi', 'chuangmi', 'zhimi', 'yunmi', 'miot'))
            or m.startswith(('78:11:dc', '54:48:e6', '04:cf:8c', '64:90:c1', '28:6c:07', '34:ce:00', '50:ec:50'))
        ):
            return 'iot', 'iot'
        # 个人终端细分图标
        if any(k in low for k in ('macbook', 'mbp', 'imac', 'mac-', 'macmini', 'macstudio', 'thinkpad', 'laptop', 'desktop', 'pc', 'win-', 'windows')):
            return 'personal', 'laptop'
        if any(k in low for k in ('ipad', 'tablet', 'pad')):
            return 'personal', 'tablet'
        if any(k in low for k in ('watch',)):
            return 'personal', 'watch'
        if any(k in low for k in ('iphone', 'pixel', 'galaxy', 'oneplus', 'oppo', 'vivo', 'redmi', 'huawei', 'honor', 'phone', 'android', 'mi-')):
            return 'personal', 'phone'
        if band == '有线':
            return 'server', 'server'
        if band == '2.4G':
            return 'iot', 'iot'
        return 'other', 'generic'

    def topology_snapshot(self, config):
        """生成实时全屋网络拓扑图快照（WAN -> 主路由 -> AP/有线 -> 终端 + 实时速率）。"""
        now = time.time()
        with self.lock:
            topo = dict(self._router_topology)
            live_rates = dict(self._live_rates)
            live_total = self._live_total
            presence = {k: dict(v) for k, v in self._presence.items()}
        with self.read_conn() as db:
            devices = {r['id']: r['name'] for r in db.execute('SELECT id,name FROM devices')}
            active_bindings = list(db.execute('SELECT ip,device FROM bindings WHERE until IS NULL'))
            wan_ip = self.meta('last_wan_ip', '', conn=db)
            custom_cats = self.meta('device_categories', {}, conn=db) or {}
            # 近期 24 小时每源 IP 访问流量 Top 3 域名（辅助识别未知终端）
            recent_since = int((now - 86400) // 60) * 60
            recent_hosts_by_ip = {}
            for r in db.execute(
                '''SELECT source_ip, host, SUM(upload + download) AS total
                   FROM buckets
                   WHERE minute >= ? AND host != '' AND host != ?
                   GROUP BY source_ip, host
                   ORDER BY source_ip, total DESC''',
                (recent_since, OVERFLOW_HOST),
            ):
                lst = recent_hosts_by_ip.setdefault(r['source_ip'], [])
                if len(lst) < 3:
                    lst.append(r['host'])
        ip_to_dev = {r['ip']: r['device'] for r in active_bindings}
        dev_to_ips = {}
        for r in active_bindings:
            dev_to_ips.setdefault(r['device'], []).append(r['ip'])

        def hosts_for_ips(ips):
            out = []
            for a in ips:
                for h in recent_hosts_by_ip.get(a, []):
                    if h not in out:
                        out.append(h)
                    if len(out) >= 3:
                        return out
            return out

        def resolve_category(dev_id, name, mac_l, band):
            category, device_kind = self._classify_device(name, mac_l, band)
            override = custom_cats.get(dev_id)
            if isinstance(override, dict) and override.get('category') in ('personal', 'media', 'iot', 'server', 'other'):
                category = override['category']
                if override.get('device_kind'):
                    device_kind = override['device_kind']
                elif category == 'iot':
                    device_kind = 'iot'
                elif category == 'media':
                    device_kind = 'tv'
                elif category == 'server':
                    device_kind = 'server'
                elif category == 'personal' and device_kind in ('iot', 'server', 'tv', 'generic'):
                    device_kind = 'phone'
            return category, device_kind

        stale_before = now - max(6.0, float(config.get('interval', 1)) * 4.0)
        def rate_for_ips(ips):
            up = down = 0.0
            for a in ips:
                entry = live_rates.get(a)
                if entry and entry[2] >= stale_before:
                    up += entry[0]
                    down += entry[1]
            return round(up, 1), round(down, 1)

        router_host = topo.get('router_host') or (config.get('router_dhcp') or {}).get('host', '') or '192.168.50.1'
        router_dev_id = ip_to_dev.get(router_host, '')
        router_mac_hint = router_dev_id[5:].lower() if router_dev_id.startswith('auto:') else ''
        raw_aps = topo.get('aps') or []
        aps = []
        ap_id_by_mac = {}
        primary_ap_id = ''
        ap_macs = set()
        has_mac_hint = bool(router_mac_hint and any(str(a.get('mac') or '').lower() == router_mac_hint for a in raw_aps))
        for idx, ap in enumerate(raw_aps):
            ap_mac = str(ap.get('mac') or '').lower()
            ap_macs.add(ap_mac)
            ap_id = f'ap:{ap_mac}' if ap_mac else f'ap:{idx}'
            ap_id_by_mac[ap_mac] = ap_id
            is_primary = (ap_mac == router_mac_hint) if has_mac_hint else bool(ap.get('is_primary'))
            ap_ip = str(ap.get('ip') or (router_host if is_primary else ''))
            dev_id = (f'auto:{ap_mac}' if f'auto:{ap_mac}' in devices else '') or ip_to_dev.get(ap_ip, '')
            if not ap_ip and dev_id:
                cand_ips = dev_to_ips.get(dev_id, [])
                ap_ip = next((a for a in cand_ips if ':' not in a), cand_ips[0] if cand_ips else '')
            ap_name = devices.get(dev_id) or (f'主路由 ({ap_ip})' if is_primary and ap_ip else (f'AP ({ap_ip})' if ap_ip else f'AP-{ap_mac[-5:].upper()}'))
            if is_primary:
                primary_ap_id = ap_id
            aps.append({
                'id': ap_id,
                'mac': ap_mac,
                'name': ap_name,
                'ip': ap_ip,
                'is_primary': is_primary,
                'uplink': 'WAN' if is_primary else (ap.get('uplink') if ap.get('uplink') and ap.get('uplink') != 'WAN' else '有线回程'),
            })
        if not aps:
            primary_ap_id = 'ap:primary'
            aps.append({
                'id': primary_ap_id,
                'mac': '',
                'name': f'主路由 ({router_host})' if router_host else '主路由',
                'ip': router_host,
                'is_primary': True,
                'uplink': 'WAN',
            })
        elif not primary_ap_id:
            primary_ap_id = aps[0]['id']
            aps[0]['is_primary'] = True

        clients = []
        seen_devs = set()
        seen_ips = set()
        raw_clients = topo.get('clients') or {}
        for mac, info in raw_clients.items():
            mac_l = str(mac).lower()
            if mac_l in ap_macs:
                continue
            src_ip = str(info.get('ip') or '').strip()
            dev_id = ip_to_dev.get(src_ip) or (f'auto:{mac_l}' if f'auto:{mac_l}' in devices else f'mac:{mac_l}')
            # 合并同一物理设备多 IP（如 IPv4 + IPv6）的实时速率
            ips = list(dict.fromkeys([a for a in ([src_ip] + dev_to_ips.get(dev_id, [])) if a]))
            name = devices.get(dev_id) or src_ip or mac_l.upper()
            band = str(info.get('band') or '有线')
            rssi_raw = str(info.get('rssi') or '').strip()
            try:
                rssi = int(rssi_raw) if rssi_raw else None
            except ValueError:
                rssi = None
            ap_id = ap_id_by_mac.get(str(info.get('ap_mac') or '').lower(), primary_ap_id)
            up_bps, down_bps = rate_for_ips(ips)
            category, device_kind = resolve_category(dev_id, name, mac_l, band)
            seen_devs.add(dev_id)
            seen_ips.update(ips)
            clients.append({
                'id': dev_id,
                'mac': mac_l,
                'ip': src_ip or (ips[0] if ips else ''),
                'ips': ips,
                'name': name,
                'ap_id': ap_id,
                'band': band,
                'rssi': rssi,
                'online': True,
                'category': category,
                'device_kind': device_kind,
                'vendor': self._lookup_vendor(mac_l),
                'recent_hosts': hosts_for_ips(ips),
                'up_bps': up_bps,
                'down_bps': down_bps,
                'last_seen': topo.get('updated_at') or now,
            })

        # 补充仅在 Mihomo / 设备库中已知的终端（在线但未出现在 clientlist 或离线历史设备）
        for dev_id, name in devices.items():
            if dev_id in seen_devs:
                continue
            mac_l = dev_id[5:].lower() if dev_id.startswith('auto:') else ''
            if mac_l and mac_l in ap_macs:
                continue
            ips = dev_to_ips.get(dev_id, [])
            if any(a in seen_ips for a in ips):
                continue
            primary_ip = next((a for a in ips if ':' not in a), ips[0] if ips else '')
            if primary_ip and primary_ip == router_host:
                continue
            pstate = presence.get(dev_id)
            up_bps, down_bps = rate_for_ips(ips)
            is_online = bool((pstate and pstate.get('online')) or up_bps > 0 or down_bps > 0)
            band = '有线' if is_online else '未知'
            category, device_kind = resolve_category(dev_id, name, mac_l, band)
            clients.append({
                'id': dev_id,
                'mac': mac_l,
                'ip': primary_ip,
                'ips': ips,
                'name': name,
                'ap_id': primary_ap_id,
                'band': band,
                'rssi': None,
                'online': is_online,
                'category': category,
                'device_kind': device_kind,
                'vendor': self._lookup_vendor(mac_l),
                'recent_hosts': hosts_for_ips(ips),
                'up_bps': up_bps,
                'down_bps': down_bps,
                'last_seen': (pstate or {}).get('last_seen', 0),
            })

        # 拓扑节点采用稳定排序（在线优先、再按名称与 IP），避免实时速率波动导致节点上下跳动
        clients.sort(key=lambda x: (not x['online'], x['name'].lower(), x['ip'], x['mac']))
        total_up, total_down, total_at = live_total
        if total_at < stale_before:
            total_up = total_down = 0.0
        sum_up = sum(c['up_bps'] for c in clients)
        sum_down = sum(c['down_bps'] for c in clients)
        router_node = next((a for a in aps if a['is_primary']), aps[0])
        return {
            'generated_at': now,
            'topology_updated_at': topo.get('updated_at') or 0,
            'wan_ip': wan_ip,
            'router': {
                **router_node,
                'up_bps': round(max(total_up, sum_up), 1),
                'down_bps': round(max(total_down, sum_down), 1),
            },
            'aps': aps,
            'clients': clients,
        }

    def record_timeline(self, grp, kind, tone, title, detail='', device='', ts=None):
        at = time.time() if ts is None else float(ts)
        with self.lock, self.db:
            self.db.execute(
                'INSERT INTO timeline_events(ts,grp,kind,tone,device,title,detail) VALUES (?,?,?,?,?,?,?)',
                (at, grp, kind, tone, device or '', str(title)[:200], str(detail)[:500]),
            )
            self._version += 1

    def update_wan_ip(self, wan_ip, now=None):
        cand = str(wan_ip or '').strip()
        if not cand:
            return
        at = time.time() if now is None else float(now)
        with self.lock, self.db:
            prev = self.meta('last_wan_ip', '')
            if prev == cand:
                return
            self.set_meta('last_wan_ip', cand)
            if prev:
                self.db.execute(
                    'INSERT INTO timeline_events(ts,grp,kind,tone,device,title,detail) VALUES (?,?,?,?,?,?,?)',
                    (at, 'wan', 'wan_ip_change', 'warn', '', '宽带公网 IP 变更', f'{prev} → {cand}'),
                )
                self._version += 1

    def observe_proxy_groups(self, proxies_payload, now=None):
        proxies = (proxies_payload or {}).get('proxies')
        if not isinstance(proxies, dict):
            return
        at = time.time() if now is None else float(now)
        current = {}
        for name, item in proxies.items():
            if not isinstance(item, dict) or name == 'GLOBAL':
                continue
            if item.get('all') and isinstance(item.get('now'), str) and item['now']:
                current[name] = item['now']
        with self.lock:
            if not self._proxy_now_ready:
                self._proxy_now = current
                self._proxy_now_ready = True
                return
            changes = []
            for group, new_now in current.items():
                old_now = self._proxy_now.get(group)
                if old_now and old_now != new_now:
                    changes.append((at, 'route', 'proxy_switch', 'blue', '', f'{group} 切换节点', f'{old_now} → {new_now}'))
            self._proxy_now = current
            if changes:
                with self.db:
                    self.db.executemany(
                        'INSERT INTO timeline_events(ts,grp,kind,tone,device,title,detail) VALUES (?,?,?,?,?,?,?)',
                        changes,
                    )
                    self._version += 1

    def timeline(self, params):
        now = time.time()
        since = float(params.get('since', [now - 7 * 86400])[0])
        until = float(params.get('until', [now + 1])[0])
        if since < 0 or until < since:
            raise ValueError('时间范围无效')
        grp = params.get('group', [''])[0].strip()
        if grp and grp not in ('presence', 'ip', 'wan', 'route', 'operation', 'system'):
            raise ValueError('事件分类无效')
        device = params.get('device', [''])[0].strip()
        keyword = params.get('q', [''])[0].strip().lower()
        limit = max(1, min(300, int(params.get('limit', ['120'])[0])))
        if self._dirty:
            self.flush()
        where = ['ts>=?', 'ts<=?']
        args = [since, until]
        if grp:
            where.append('grp=?')
            args.append(grp)
        if device:
            where.append('device=?')
            args.append(device)
        if keyword:
            where.append('(LOWER(title) LIKE ? OR LOWER(detail) LIKE ?)')
            like = f'%{keyword}%'
            args.extend([like, like])
        condition = ' AND '.join(where)
        with self.read_conn() as db:
            names = {r['id']: r['name'] for r in db.execute('SELECT id,name FROM devices')}
            rows = [dict(r) for r in db.execute(
                f'SELECT id,ts,grp,kind,tone,device,title,detail FROM timeline_events WHERE {condition} ORDER BY ts DESC, id DESC LIMIT ?',
                [*args, limit + 1],
            )]
            has_more = len(rows) > limit
            entries = rows[:limit]
            for e in entries:
                if e['device'] and e['device'] in names:
                    e['device_name'] = names[e['device']]
            next_until = entries[-1]['ts'] - 0.0001 if has_more and entries else 0
            wan_ip = self.meta('last_wan_ip', '', conn=db)
            return dict(entries=entries, next=next_until, wan_ip=wan_ip)

    def status_snapshot(self, config):
        with self.read_conn() as db:
            checkpoint = self._checkpoint or self.meta('checkpoint', conn=db)
            last = checkpoint['at'] if checkpoint else None
            interrupted = self._interrupted if self._checkpoint is not None else bool(self.meta('interrupted', False, conn=db))
            last_error = self._last_error_at if self._checkpoint is not None else self.meta('last_error_at', conn=db)
            return dict(
                source_id=config['source_id'],
                controller_label=config.get('controller_label', ''),
                auth_required=config.get('require_auth', False),
                hostname_source='router-dhcp-mdns' if config.get('router_dhcp') else 'local-mdns',
                host_refresh_interval=config.get('host_refresh_interval', 60),
                router_dhcp_synced_at=self.meta('router_dhcp_synced_at', conn=db),
                router_dhcp_error_at=self.meta('router_dhcp_error_at', conn=db),
                last_sample=last,
                last_error_at=last_error,
                interval=config['interval'],
                healthy=bool(last and time.time() - last < max(5, config['interval'] * 3) and not interrupted),
                retention_days=self.retention,
                detail_retention_days=self.detail_retention,
                sampling=True,
            )

    def devices(self):
        with self.read_conn() as db:
            by_dev = {}
            for r in db.execute('SELECT device,ip FROM bindings WHERE until IS NULL ORDER BY ip'):
                by_dev.setdefault(r['device'], []).append(r['ip'])
            return [dict(r, ips=by_dev.get(r['id'], [])) for r in db.execute('SELECT * FROM devices ORDER BY name')]

    def save_device(self, data, now=None):
        name = text(data.get('name', ''), 100)
        if not name:
            raise ValueError('请输入设备名称')
        addresses = data.get('ips', [])
        if not isinstance(addresses, list) or len(addresses) > 100:
            raise ValueError('每台设备最多绑定 100 个 IP')
        addresses = sorted(set(ip(a) for a in addresses))
        device_id = text(data.get('id', ''), 100) or str(uuid4())
        now = time.time() if now is None else now
        with self.lock, self.db:
            for address in addresses:
                other = self.db.execute('SELECT device FROM bindings WHERE ip=? AND until IS NULL', (address,)).fetchone()
                if other and other[0] != device_id:
                    raise ValueError(f'{address} 已绑定其他设备，请先解除原绑定')
            self.db.execute('INSERT OR REPLACE INTO devices VALUES (?,?)', (device_id, name))
            self.db.execute('INSERT OR REPLACE INTO device_origins VALUES (?,?)', (device_id, 'manual'))
            current = {r[0] for r in self.db.execute('SELECT ip FROM bindings WHERE device=? AND until IS NULL', (device_id,))}
            keep_ips = bool(data.get('keep_ips'))
            final_addresses = sorted(set(addresses) | current) if keep_ips else addresses
            for address in current - set(final_addresses):
                self.db.execute('UPDATE bindings SET until=? WHERE ip=? AND until IS NULL', (now, address))
            for address in set(final_addresses) - current:
                self.db.execute('INSERT INTO bindings VALUES (?,?,?,NULL)', (address, device_id, now))
            raw_cat = data.get('category')
            if raw_cat is not None:
                cats = dict(self.meta('device_categories', {}) or {})
                cat_val = str(raw_cat).strip().lower()
                if cat_val in ('personal', 'media', 'iot', 'server', 'other'):
                    cats[device_id] = {'category': cat_val}
                else:
                    cats.pop(device_id, None)
                self.set_meta('device_categories', cats)
            self.db.execute(
                'INSERT INTO timeline_events(ts,grp,kind,tone,device,title,detail) VALUES (?,?,?,?,?,?,?)',
                (now, 'operation', 'device_save', 'blue', device_id, f'更新设备绑定：{name}', f'关联 {len(addresses)} 个地址' if addresses else '已解除全部地址绑定'),
            )
            self._version += 1
        return device_id

    def discover_hosts(self, records, links, now=None):
        now = time.time() if now is None else now
        found = {r['ip']: r for r in records}
        with self.lock, self.db:
            for address in set(links) | set(found):
                current = self.db.execute('SELECT device FROM bindings WHERE ip=? AND until IS NULL', (address,)).fetchone()
                current_id = current[0] if current else None
                origin = self.db.execute('SELECT origin FROM device_origins WHERE device=?', (current_id,)).fetchone() if current_id else None
                # 手动绑定始终最高优先级，不得被主路由 DHCP 或 mDNS 自动覆盖。
                if current_id and (not origin or origin[0] == 'manual'):
                    continue
                record = found.get(address)
                mac = links.get(address, '')
                desired = 'auto:' + (mac or address)
                if current_id and mac and current_id != desired:
                    self.db.execute('UPDATE bindings SET until=? WHERE ip=? AND until IS NULL', (now, address))
                    current_id = None
                if not record:
                    if current_id and origin and origin[0].startswith('主路由 DHCP'):
                        self.db.execute('UPDATE bindings SET until=? WHERE ip=? AND until IS NULL', (now, address))
                    continue
                name = text(record['name'], 100)
                if not name:
                    continue
                device = current_id or desired
                target_origin = self.db.execute('SELECT origin FROM device_origins WHERE device=?', (device,)).fetchone()
                is_manual_target = bool(target_origin and target_origin[0] == 'manual')
                if not is_manual_target:
                    self.db.execute('INSERT OR REPLACE INTO devices VALUES (?,?)', (device, name))
                    self.db.execute('INSERT OR REPLACE INTO device_origins VALUES (?,?)', (device, record['source']))
                else:
                    row_name = self.db.execute('SELECT name FROM devices WHERE id=?', (device,)).fetchone()
                    if row_name:
                        name = row_name[0]
                if not current_id:
                    seen_recently = self.db.execute(
                        'SELECT 1 FROM bindings WHERE ip=? AND device=? AND since>=? LIMIT 1',
                        (address, device, now - 86400),
                    ).fetchone()
                    self.db.execute('INSERT INTO bindings VALUES (?,?,?,NULL)', (address, device, now))
                    if self._discovery_seeded and not seen_recently:
                        self.db.execute(
                            'INSERT INTO timeline_events(ts,grp,kind,tone,device,title,detail) VALUES (?,?,?,?,?,?,?)',
                            (now, 'ip', 'ip_change', 'blue', device, name, f"新分配地址 {address}（{record['source']}）"),
                        )
            self._discovery_seeded = True

    def group_totals(self, month=None, interval=1):
        month = month or month_key()
        start = month_start(month)
        with self.read_conn() as db:
            checkpoint = self._checkpoint or self.meta('checkpoint', conn=db)
            chain_since = self._chain_since if self._chain_since is not None else self.meta('chain_since', start, conn=db)
            interrupted = self._interrupted if self._checkpoint is not None else bool(self.meta('interrupted', False, conn=db))
            merged = {
                r['name']: [r['upload'], r['download']]
                for r in db.execute('SELECT name,upload,download FROM chain_monthly WHERE month=?', (month,))
            }
            for (pmonth, name), (up, down) in list(self._pending_chain_monthly.items()):
                if pmonth == month:
                    cur = merged.get(name)
                    merged[name] = [cur[0] + up, cur[1] + down] if cur else [up, down]
            rows = [{'name': name, 'upload': vals[0], 'download': vals[1]} for name, vals in sorted(merged.items())]
            return dict(
                month=month,
                since=max(start, chain_since if chain_since is not None else start),
                last_sample=checkpoint['at'] if checkpoint else None,
                healthy=bool(checkpoint and time.time() - checkpoint['at'] < max(5, interval * 3) and not interrupted),
                rows=rows,
            )

    def device_usage(self, month=None):
        month = month or month_key()
        month_start(month)
        with self.read_conn() as db:
            active_bindings = {
                r['ip']: (r['device'], r['name'])
                for r in db.execute('SELECT b.ip,b.device,d.name FROM bindings b JOIN devices d ON d.id=b.device WHERE b.until IS NULL')
            }
            merged = {}
            for r in db.execute('SELECT source_ip,SUM(upload) AS upload,SUM(download) AS download FROM source_monthly WHERE month=? GROUP BY source_ip', (month,)):
                merged[r['source_ip']] = [r['upload'], r['download']]
            for (pmonth, _dev, src), (up, down) in list(self._pending_source_monthly.items()):
                if pmonth == month:
                    cur = merged.get(src)
                    merged[src] = [cur[0] + up, cur[1] + down] if cur else [up, down]
            rows = [
                {'source_ip': src, 'name': active_bindings[src][1] if src in active_bindings else '', 'upload': vals[0], 'download': vals[1]}
                for src, vals in sorted(merged.items(), key=lambda kv: (-(kv[1][0] + kv[1][1]), kv[0]))
            ]
            # 按物理设备（同一绑定 device_id / MAC）归并双栈与轮换 IPv6 临时地址。
            grouped_devices = {}
            for row in rows:
                src = row['source_ip']
                bound = active_bindings.get(src)
                dev_key = bound[0] if bound else ('unbound:' + src)
                dev_name = bound[1] if bound else ''
                entry = grouped_devices.setdefault(dev_key, {
                    'id': dev_key, 'name': dev_name, 'upload': 0, 'download': 0, 'ips': [],
                })
                entry['upload'] += row['upload']
                entry['download'] += row['download']
                entry['ips'].append({'source_ip': src, 'upload': row['upload'], 'download': row['download']})
            devices = sorted(
                grouped_devices.values(),
                key=lambda d: (-(d['upload'] + d['download']), d['name'] or d['id']),
            )
            months = sorted({r[0] for r in db.execute('SELECT DISTINCT month FROM source_monthly')} | {m for m, _, _ in list(self._pending_source_monthly.keys())}, reverse=True)
            return dict(month=month, rows=rows, devices=devices, months=months)

    def save_node(self, data):
        node = text(data.get('node', ''))
        if not node:
            raise ValueError('请输入完整节点名称')
        with self.lock, self.db:
            entry_val = text(data.get('entry_vps', '')) or UNKNOWN
            exit_val = text(data.get('exit_vps', '')) or UNKNOWN
            self.db.execute('INSERT OR REPLACE INTO nodes VALUES (?,?,?)', (node, entry_val, exit_val))
            self.db.execute(
                'INSERT INTO timeline_events(ts,grp,kind,tone,device,title,detail) VALUES (?,?,?,?,?,?,?)',
                (time.time(), 'operation', 'node_save', 'blue', '', f'更新节点映射：{node}', f'{entry_val} → {exit_val}'),
            )
            self._version += 1

    def configure_vps(self, paths, rules=None, auto_parse=True):
        if not isinstance(paths, dict):
            raise ValueError('vps_paths 必须为节点到 VPS 列表的映射')
        checked = {}
        for node, path in paths.items():
            if not isinstance(path, list) or not path or len(path) > 16:
                raise ValueError('每个节点必须有 1 至 16 个 VPS')
            checked[text(node)] = list(dict.fromkeys(text(v) for v in path if text(v)))
            if not checked[text(node)]:
                raise ValueError('VPS 名称不能为空')
        checked_rules = []
        if rules:
            if not isinstance(rules, list):
                raise ValueError('vps_rules 必须为规则数组')
            for rule in rules:
                if not isinstance(rule, dict) or not isinstance(rule.get('pattern'), str) or not isinstance(rule.get('vps'), list):
                    raise ValueError('每条 vps_rules 必须包含 pattern 与 vps 列表')
                re.compile(rule['pattern'])
                vps_list = list(dict.fromkeys(text(v) for v in rule['vps'] if text(v)))
                if not vps_list:
                    raise ValueError('规则的 VPS 列表不能为空')
                checked_rules.append({'pattern': rule['pattern'], 'vps': vps_list})
        with self.lock, self.db:
            self.set_meta('vps_paths', checked)
            self.set_meta('vps_rules', checked_rules)
            self.set_meta('vps_auto_parse', bool(auto_parse))
            self._version += 1

    def query(self, params):
        dimension = params.get('dimension', ['device'])[0]
        if dimension not in DIMENSIONS:
            raise ValueError('统计维度无效')
        now = time.time()
        start = int(params.get('start', [int(now - 86400)])[0])
        end = int(params.get('end', [int(now) + 60])[0])
        if start < 0 or end <= start or end - start > 366 * 86400:
            raise ValueError('时间范围必须为 1 秒至 366 天')
        step_raw = params.get('step', [''])[0].strip()
        step = int(step_raw) if step_raw else 3600
        if step not in (60, 180, 300, 900, 3600):
            raise ValueError('趋势步长无效')
        # Bucket boundaries are returned so clients do not imply sub-minute precision.
        start = start // 60 * 60
        end = (end + 59) // 60 * 60
        vps_filter = params.get('vps', [''])[0].strip()
        app_filter = params.get('app_category', [''])[0].strip()
        if app_filter and app_filter not in APP_CATEGORY_MAP:
            raise ValueError('应用分类无效')
        if self._dirty:
            self.flush()

        filter_vals = tuple((k, params.get(k, [''])[0]) for k in ('device', 'source_ip', 'policy', 'node', 'entry_vps', 'exit_vps'))
        cache_key = (dimension, start, end, step, vps_filter, app_filter, filter_vals)
        cur_ver = self._version
        with self._query_cache_lock:
            cached = self._query_cache.get(cache_key)
            if cached and cached[0] == cur_ver:
                return cached[1]

        use_hourly = (
            step >= 3600
            and dimension not in ('host', 'target_ip')
            and (end - start >= 3600)
            and (start % 3600 == 0)
        )
        use_app_hourly = use_hourly and (dimension == 'app' or (bool(app_filter) and not params.get('entry_vps', [''])[0] and not params.get('exit_vps', [''])[0] and not vps_filter))
        table = 'app_hourly' if use_app_hourly else ('buckets_hourly' if use_hourly else 'buckets')
        time_col = 'hour' if use_hourly else 'minute'
        q_end = ((end + 3599) // 3600) * 3600 if use_hourly else end
        where = [f'{time_col}>=?', f'{time_col}<?']
        args = [start, q_end]
        for key, value in filter_vals:
            if value:
                if use_app_hourly and key in ('entry_vps', 'exit_vps'):
                    continue
                where.append(f'{key}=?')
                args.append(value)
        if use_app_hourly and app_filter:
            where.append('app_category=?')
            args.append(app_filter)
        condition = ' AND '.join(where)
        column = DIMENSIONS[dimension]
        with self.read_conn() as db:
            names = {r['id']: r['name'] for r in db.execute('SELECT * FROM devices')}
            paths = self.meta('vps_paths', {}, conn=db)
            rules = self.meta('vps_rules', [], conn=db)
            auto_parse = self.meta('vps_auto_parse', True, conn=db)
            known_vps = {v.upper(): v for p in paths.values() for v in p}
            for rule in rules:
                for v in rule.get('vps', []):
                    known_vps.setdefault(v.upper(), v)
            unmapped_nodes = []

            if app_filter and not use_app_hourly:
                # 在 buckets 上按应用分类下钻（如查看 AI / LLM 分类下的 Top 域名）
                cand_hosts = [
                    r[0] for r in db.execute(f'SELECT DISTINCT host FROM {table} WHERE {condition}', args)
                    if classify_host(r[0], self.app_domain_rules) == app_filter
                ]
                if not cand_hosts:
                    coverage = dict(db.execute('''SELECT COALESCE(SUM(upload),0) upload,COALESCE(SUM(download),0) download,
                      COALESCE(SUM(observed_upload),0) observed_upload,COALESCE(SUM(observed_download),0) observed_download,
                      COALESCE(SUM(samples),0) samples FROM coverage WHERE minute>=? AND minute<?''', (start, end)).fetchone())
                    events = [dict(r) for r in db.execute('SELECT kind,COUNT(*) count FROM events WHERE at>=? AND at<? GROUP BY kind', (start, end))]
                    return dict(rows=[], total={'upload': 0, 'download': 0},
                                split={'proxy_upload': 0, 'proxy_download': 0, 'direct_upload': 0, 'direct_download': 0},
                                series=[], split_series=[], coverage=coverage, events=events,
                                start=start, end=end, step=step, truncated=False)
                placeholders = ','.join('?' for _ in cand_hosts)
                where.append(f'host IN ({placeholders})')
                args.extend(cand_hosts)
                condition = ' AND '.join(where)

            if vps_filter:
                # 若按 vps 过滤，则先在已解析路径上筛出匹配的节点集合
                cand_sql = f'SELECT DISTINCT node,entry_vps,exit_vps FROM {table} WHERE {condition}' if table != 'app_hourly' else f"SELECT DISTINCT node,'' AS entry_vps,'' AS exit_vps FROM {table} WHERE {condition}"
                cand_rows = db.execute(cand_sql, args)
                matched_nodes = []
                for item in cand_rows:
                    nd = item['node']
                    if nd.upper() in BUILTIN_NODES:
                        continue
                    resolved = resolve_vps_path(nd, paths, item['entry_vps'], item['exit_vps'], rules, auto_parse, known_vps)
                    if not resolved:
                        resolved = ['未识别：' + nd]
                    if vps_filter in resolved:
                        matched_nodes.append(nd)
                if not matched_nodes:
                    coverage = dict(db.execute('''SELECT COALESCE(SUM(upload),0) upload,COALESCE(SUM(download),0) download,
                      COALESCE(SUM(observed_upload),0) observed_upload,COALESCE(SUM(observed_download),0) observed_download,
                      COALESCE(SUM(samples),0) samples FROM coverage WHERE minute>=? AND minute<?''', (start, end)).fetchone())
                    events = [dict(r) for r in db.execute('SELECT kind,COUNT(*) count FROM events WHERE at>=? AND at<? GROUP BY kind', (start, end))]
                    return dict(rows=[], total={'upload': 0, 'download': 0},
                                split={'proxy_upload': 0, 'proxy_download': 0, 'direct_upload': 0, 'direct_download': 0},
                                series=[], split_series=[], coverage=coverage, events=events,
                                start=start, end=end, step=step, truncated=False, unmapped_nodes=[])
                placeholders = ','.join('?' for _ in matched_nodes)
                where.append(f'node IN ({placeholders})')
                args.extend(matched_nodes)
                condition = ' AND '.join(where)

            if dimension == 'app':
                grouped = {}
                if table == 'app_hourly':
                    raw = db.execute(f"""SELECT app_category,
                      SUM(upload) AS upload, SUM(download) AS download,
                      SUM(CASE WHEN {DIRECT_NODE_SQL} THEN upload+download ELSE 0 END) AS direct_bytes,
                      SUM(CASE WHEN {DIRECT_NODE_SQL} THEN 0 ELSE upload+download END) AS proxy_bytes,
                      SUM(conns) AS conns
                      FROM app_hourly WHERE {condition} GROUP BY app_category""", args)
                    for item in raw:
                        cat_id = item['app_category']
                        meta = APP_CATEGORY_MAP.get(cat_id, APP_CATEGORY_MAP['other'])
                        grouped[cat_id] = dict(
                            key=cat_id, label=meta['label'], color=meta['color'],
                            upload=item['upload'], download=item['download'],
                            proxy_bytes=item['proxy_bytes'], direct_bytes=item['direct_bytes'],
                            conns=item['conns'],
                        )
                else:
                    raw = db.execute(f"""SELECT host, target_ip, node,
                      SUM(upload) AS upload, SUM(download) AS download
                      FROM buckets WHERE {condition} GROUP BY host, target_ip, node""", args)
                    for item in raw:
                        cat_id = classify_host(item['host'] or item['target_ip'], self.app_domain_rules)
                        meta = APP_CATEGORY_MAP.get(cat_id, APP_CATEGORY_MAP['other'])
                        row = grouped.setdefault(cat_id, dict(
                            key=cat_id, label=meta['label'], color=meta['color'],
                            upload=0, download=0, proxy_bytes=0, direct_bytes=0, conns=0,
                        ))
                        total_b = item['upload'] + item['download']
                        row['upload'] += item['upload']
                        row['download'] += item['download']
                        if item['node'].upper() in DIRECT_NODE_NAMES:
                            row['direct_bytes'] += total_b
                        else:
                            row['proxy_bytes'] += total_b
                rows = sorted(grouped.values(), key=lambda r: r['upload'] + r['download'], reverse=True)
            elif dimension == 'vps':
                # 按明确配置与规则解析完整路径展开；一条路径内同一 VPS 只计一次。
                grouped = {}
                unmapped_set = set()
                raw = db.execute(f"""SELECT node,entry_vps,exit_vps,
                  SUM(upload) upload,SUM(download) download FROM {table} WHERE {condition}
                  GROUP BY node,entry_vps,exit_vps""", args)
                for item in raw:
                    node = item['node']
                    if node.upper() in BUILTIN_NODES:
                        continue
                    path = resolve_vps_path(node, paths, item['entry_vps'], item['exit_vps'], rules, auto_parse, known_vps)
                    if not path:
                        unmapped_set.add(node)
                        path = ['未识别：' + node]
                    for vps in set(path):
                        row = grouped.setdefault(vps, dict(key=vps, label=vps, upload=0, download=0))
                        row['upload'] += item['upload']
                        row['download'] += item['download']
                unmapped_nodes = sorted(unmapped_set)[:50]
                rows = sorted(grouped.values(), key=lambda r: r['upload'] + r['download'], reverse=True)[:500]
            elif dimension == 'device':
                # 没有历史设备 ID 的记录按当时的来源 IP 独立汇总，不回写归属。
                rows = [dict(r) for r in db.execute(f"""SELECT device AS key,
                  CASE WHEN device='' THEN source_ip ELSE '' END AS source_ip,
                  SUM(upload) AS upload,SUM(download) AS download,
                  SUM(CASE WHEN {DIRECT_NODE_SQL} THEN 0 ELSE upload+download END) AS proxy_bytes,
                  SUM(CASE WHEN {DIRECT_NODE_SQL} THEN upload+download ELSE 0 END) AS direct_bytes
                  FROM {table} WHERE {condition}
                  GROUP BY device,CASE WHEN device='' THEN source_ip ELSE '' END
                  ORDER BY SUM(upload+download) DESC LIMIT 500""", args)]
                current_names = {r['ip']: r['name'] for r in db.execute(
                    'SELECT b.ip,d.name FROM bindings b JOIN devices d ON d.id=b.device WHERE b.until IS NULL')}
                for row in rows:
                    if row['key']:
                        row['label'] = names.get(row['key'], row['key'])
                    else:
                        source = row['source_ip'] or '本机/未知'
                        row['key'] = 'unbound:' + source
                        row['label'] = source
                        row['current_name'] = current_names.get(source, '')
            else:
                rows = [dict(r) for r in db.execute(f"""SELECT {column} AS key,
                  SUM(upload) AS upload,SUM(download) AS download,
                  SUM(CASE WHEN {DIRECT_NODE_SQL} THEN 0 ELSE upload+download END) AS proxy_bytes,
                  SUM(CASE WHEN {DIRECT_NODE_SQL} THEN upload+download ELSE 0 END) AS direct_bytes
                  FROM {table} WHERE {condition}
                  GROUP BY {column} ORDER BY SUM(upload+download) DESC LIMIT 500""", args)]
                for row in rows:
                    row['label'] = row['key'] or '未知'

            tot_row = db.execute(f'''SELECT
              COALESCE(SUM(upload),0) upload, COALESCE(SUM(download),0) download,
              COALESCE(SUM(CASE WHEN {DIRECT_NODE_SQL} THEN 0 ELSE upload END),0) proxy_upload,
              COALESCE(SUM(CASE WHEN {DIRECT_NODE_SQL} THEN 0 ELSE download END),0) proxy_download,
              COALESCE(SUM(CASE WHEN {DIRECT_NODE_SQL} THEN upload ELSE 0 END),0) direct_upload,
              COALESCE(SUM(CASE WHEN {DIRECT_NODE_SQL} THEN download ELSE 0 END),0) direct_download
              FROM {table} WHERE {condition}''', args).fetchone()
            total = {'upload': tot_row['upload'], 'download': tot_row['download']}
            split = {
                'proxy_upload': tot_row['proxy_upload'], 'proxy_download': tot_row['proxy_download'],
                'direct_upload': tot_row['direct_upload'], 'direct_download': tot_row['direct_download'],
            }
            bucket_expr = 'hour' if use_hourly else f'CAST(minute/{step} AS INTEGER)*{step}'
            raw_series = db.execute(f'''SELECT {bucket_expr} AS at,
              SUM(upload) upload, SUM(download) download,
              SUM(CASE WHEN {DIRECT_NODE_SQL} THEN 0 ELSE upload END) proxy_upload,
              SUM(CASE WHEN {DIRECT_NODE_SQL} THEN 0 ELSE download END) proxy_download,
              SUM(CASE WHEN {DIRECT_NODE_SQL} THEN upload ELSE 0 END) direct_upload,
              SUM(CASE WHEN {DIRECT_NODE_SQL} THEN download ELSE 0 END) direct_download
              FROM {table} WHERE {condition} GROUP BY at ORDER BY at''', args).fetchall()
            series = [{'at': r['at'], 'upload': r['upload'], 'download': r['download']} for r in raw_series]
            split_series = [{
                'at': r['at'],
                'proxy_upload': r['proxy_upload'], 'proxy_download': r['proxy_download'],
                'direct_upload': r['direct_upload'], 'direct_download': r['direct_download'],
            } for r in raw_series]
            coverage = dict(db.execute('''SELECT COALESCE(SUM(upload),0) upload,COALESCE(SUM(download),0) download,
              COALESCE(SUM(observed_upload),0) observed_upload,COALESCE(SUM(observed_download),0) observed_download,
              COALESCE(SUM(samples),0) samples FROM coverage WHERE minute>=? AND minute<?''', (start, end)).fetchone())
            events = [dict(r) for r in db.execute('SELECT kind,COUNT(*) count FROM events WHERE at>=? AND at<? GROUP BY kind', (start, end))]
            result = dict(
                rows=rows, total=total, split=split, series=series, split_series=split_series,
                coverage=coverage, events=events, start=start, end=end, step=step,
                truncated=len(rows) == 500,
            )
            if unmapped_nodes:
                result['unmapped_nodes'] = unmapped_nodes
            with self._query_cache_lock:
                if len(self._query_cache) >= 16:
                    self._query_cache.clear()
                self._query_cache[cache_key] = (cur_ver, result)
            return result


class Collector(threading.Thread):
    def __init__(self, store, config, stop):
        super().__init__(daemon=True)
        self.store, self.config, self.stop = store, config, stop
        self.policies = {}
        self.rules_at = 0
        self.proxies_at = 0
        # 默认每 5 秒批量落盘一次；极短间隔（如测试 0.2s）按比例缩短。
        default_flush = min(5.0, max(1.0, float(config['interval']) * 5.0))
        self.flush_interval = max(0.0, float(config.get('flush_interval', default_flush)))
        self.last_flush = time.monotonic()
        # Do not send LAN credentials through environment HTTP proxies.
        self.opener = build_opener(ProxyHandler({}))

    def fetch(self, path):
        req = Request(self.config['controller'].rstrip('/') + path,
                      headers={'Authorization': 'Bearer ' + self.config.get('controller_secret', '')})
        try:
            with self.opener.open(req, timeout=self.config.get('timeout', 5)) as response:
                raw = response.read(32 * 1024 * 1024 + 1)
                if len(raw) > 32 * 1024 * 1024:
                    raise ValueError('连接快照过大')
                return json.loads(raw)
        except HTTPError as error:
            error.close()
            raise

    def run(self):
        try:
            while not self.stop.is_set():
                started = time.monotonic()
                try:
                    if time.time() - self.rules_at > 60:
                        try:
                            self.policies = {(r.get('type'), r.get('payload')): r.get('proxy') for r in self.fetch('/rules').get('rules', [])}
                            self.rules_at = time.time()
                        except Exception:
                            # Rule lookup is supplemental; chain fallback remains available.
                            pass
                    if time.time() - self.proxies_at > 5:
                        try:
                            self.store.observe_proxy_groups(self.fetch('/proxies'))
                            self.proxies_at = time.time()
                        except Exception:
                            pass
                    should_flush = self.flush_interval <= 0 or (started - self.last_flush >= self.flush_interval)
                    self.store.sample(self.fetch('/connections'), self.policies, interval=self.config['interval'], commit=should_flush)
                    if should_flush:
                        self.last_flush = time.monotonic()
                except Exception:
                    self.store.failure()
                    self.last_flush = time.monotonic()
                self.stop.wait(max(.05, self.config['interval'] - (time.monotonic() - started)))
        finally:
            self.store.flush()


def make_handler(store, config):
    class Handler(SimpleHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(30)

        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=config.get('static_dir', 'dist'), **kwargs)

        def log_message(self, *_):
            pass  # Never log request paths, query strings or credentials.

        def origin_allowed(self):
            origin = self.headers.get('Origin')
            return not origin or origin in config.get('allowed_origins', []) or origin == f'http://{self.headers.get("Host")}' or origin == f'https://{self.headers.get("Host")}'

        def end_headers(self):
            origin = self.headers.get('Origin')
            if origin and self.origin_allowed():
                self.send_header('Access-Control-Allow-Origin', origin)
                self.send_header('Access-Control-Expose-Headers', 'X-Stats-Source-Id')
                self.send_header('Vary', 'Origin')
            self.send_header('X-Content-Type-Options', 'nosniff')
            super().end_headers()

        def reply(self, status, data):
            body = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Stats-Source-Id', config['source_id'])
            self.end_headers()
            self.wfile.write(body)

        def authorized(self):
            token = self.headers.get('Authorization', '')
            if not self.origin_allowed() or (config.get('require_auth', False) and not hmac.compare_digest(token.encode(), ('Bearer ' + config['api_token']).encode())):
                self.reply(401, {'error': '统计服务认证失败或来源不受允许'})
                return False
            return True

        def do_OPTIONS(self):
            if not self.origin_allowed():
                self.reply(403, {'error': '来源不受允许'})
                return
            self.send_response(204)
            self.send_header('Access-Control-Allow-Methods', 'GET, PUT, OPTIONS')
            self.send_header('Access-Control-Allow-Headers', 'Authorization, Content-Type')
            self.end_headers()

        def serve_static(self, req_path):
            root = Path(config.get('static_dir', 'dist')).resolve()
            if not root.is_dir():
                self.reply(404, {'error': '尚未构建前端'})
                return
            rel = req_path.lstrip('/') or 'index.html'
            target = (root / rel).resolve()
            if not target.is_relative_to(root):
                self.reply(404, {'error': '文件不存在'})
                return
            if target.is_dir():
                target = target / 'index.html'
            if not target.is_file():
                self.reply(404, {'error': '文件不存在'})
                return
            accept_enc = self.headers.get('Accept-Encoding', '')
            gz_target = target.with_name(target.name + '.gz')
            use_gz = 'gzip' in accept_enc and gz_target.is_file() and gz_target.resolve().is_relative_to(root)
            serve_file = gz_target if use_gz else target
            ctype = mimetypes.guess_type(str(target))[0] or 'application/octet-stream'
            stat = serve_file.stat()
            self.send_response(200)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(stat.st_size))
            if use_gz:
                self.send_header('Content-Encoding', 'gzip')
                self.send_header('Vary', 'Accept-Encoding')
            if req_path.startswith('/assets/'):
                self.send_header('Cache-Control', 'public, max-age=31536000, immutable')
            else:
                self.send_header('Cache-Control', 'no-cache')
            self.end_headers()
            with serve_file.open('rb') as f:
                while chunk := f.read(65536):
                    self.wfile.write(chunk)

        def do_GET(self):
            path = urlsplit(self.path).path
            if not path.startswith('/api/stats/'):
                # Static UI only; do not expose database/config files or directory listings.
                return self.serve_static(path)
            if not self.authorized():
                return
            try:
                if path == '/api/stats/status':
                    self.reply(200, store.status_snapshot(config))
                elif path == '/api/stats/group-totals':
                    params = parse_qs(urlsplit(self.path).query)
                    self.reply(200, store.group_totals(params.get('month', [None])[0], interval=config['interval']))
                elif path == '/api/stats/device-usage':
                    self.reply(200, store.device_usage(parse_qs(urlsplit(self.path).query).get('month', [None])[0]))
                elif path == '/api/stats/summary':
                    self.reply(200, store.query(parse_qs(urlsplit(self.path).query)))
                elif path == '/api/stats/timeline':
                    self.reply(200, store.timeline(parse_qs(urlsplit(self.path).query)))
                elif path == '/api/stats/topology':
                    self.reply(200, store.topology_snapshot(config))
                elif path == '/api/stats/devices':
                    self.reply(200, store.devices())
                elif path == '/api/stats/nodes':
                    with store.read_conn() as db:
                        self.reply(200, [dict(r) for r in db.execute('SELECT * FROM nodes ORDER BY node')])
                else:
                    self.reply(404, {'error': '接口不存在'})
            except (ValueError, TypeError):
                self.reply(400, {'error': '查询参数无效'})

        def do_PUT(self):
            if not self.authorized():
                return
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 65536:
                    raise ValueError('请求体为空或过大')
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError('请求体必须是对象')
                path = urlsplit(self.path).path
                if path == '/api/stats/devices':
                    self.reply(200, {'id': store.save_device(data)})
                elif path == '/api/stats/nodes':
                    store.save_node(data)
                    self.reply(200, {'ok': True})
                else:
                    self.reply(404, {'error': '接口不存在'})
            except (ValueError, TypeError) as error:
                self.reply(400, {'error': str(error)})

        def list_directory(self, _):
            self.reply(404, {'error': '文件不存在'})

        def translate_path(self, path):
            root = Path(config.get('static_dir', 'dist')).resolve()
            translated = Path(super().translate_path(path)).resolve()
            if not translated.is_relative_to(root):
                return str(root / '__not_found__')
            return str(translated)

    return Handler


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', required=True)
    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text())
    config['api_token'] = os.environ.get('STATS_API_TOKEN', config.get('api_token', ''))
    config['controller_secret'] = os.environ.get('MIHOMO_SECRET', config.get('controller_secret', ''))
    if config.get('require_auth', False) and len(config['api_token']) < 24:
        parser.error('api_token 至少需要 24 个字符，可通过 STATS_API_TOKEN 设置')
    controller = urlsplit(config.get('controller', ''))
    if controller.scheme not in ('http', 'https') or not controller.hostname or controller.username or controller.query or controller.fragment:
        parser.error('controller 必须是有效的 HTTP(S) 地址，密钥请单独设置')
    if not config.get('source_id'):
        parser.error('请设置稳定的 source_id，以便前端明确绑定采集源')
    config['interval'] = float(config.get('interval', 1))
    if not .2 <= config['interval'] <= 60:
        parser.error('interval 必须在 0.2 至 60 秒之间')
    os.umask(0o077)
    db_path = Path(config.get('database', 'stats-service/data/stats.sqlite3')).resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    store = Store(
        str(db_path),
        max(1, int(config.get('retention_days', 90))),
        config.get('detail_retention_days'),
        max_targets_per_minute=config.get('max_targets_per_minute', 256),
        app_domain_rules=config.get('app_domain_rules'),
    )
    store.configure_vps(
        config.get('vps_paths', {}),
        rules=config.get('vps_rules'),
        auto_parse=config.get('vps_auto_parse', True),
    )
    with store.lock, store.db:
        identity = {'source_id': config['source_id'], 'controller': config['controller'].rstrip('/')}
        if store.meta('identity', identity) != identity:
            parser.error('数据库已绑定其他采集源或 controller；请使用独立数据库，防止混合统计')
        store.set_meta('identity', identity)
    stop = threading.Event()
    server = ThreadingHTTPServer((config.get('listen', '127.0.0.1'), int(config.get('port', 9099))), make_handler(store, config))
    server.daemon_threads = True
    collector = Collector(store, config, stop)
    collector.start()
    discovery = None
    if config.get('discover_hosts', bool(config.get('router_dhcp')) or Path('/etc/config/dhcp').exists()):
        from discovery import HostDiscovery
        discovery = HostDiscovery(store, config, stop)
        discovery.start()
    # Signal handlers only set an event; shutdown must run outside serve_forever's thread.
    server.timeout = .5
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    print('Zashboard 统计服务已启动（连接采样统计）', flush=True)
    try:
        while not stop.is_set():
            server.handle_request()
    finally:
        stop.set()
        collector.join(timeout=12)
        if discovery:
            discovery.join(timeout=10)
        server.server_close()
        store.close()


if __name__ == '__main__':
    main()
