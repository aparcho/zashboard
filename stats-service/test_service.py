import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from http.server import ThreadingHTTPServer

from service import Store, make_handler, Collector


def connection(upload=100, download=200, id='a', source='192.168.50.10', node='HK-HKG', policy='YouTube', host='example.com'):
    return dict(id=id, upload=upload, download=download, metadata={'sourceIP': source, 'destinationIP': '1.1.1.1', 'host': host}, chains=[node, policy], rule='RuleSet', rulePayload='youtube')


def payload(up, down, *connections):
    return dict(uploadTotal=up, downloadTotal=down, connections=list(connections))


class AccountingTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(':memory:')
        self.device = self.store.save_device({'name': 'MacBook', 'ips': ['192.168.50.10', '2001:db8::1']}, now=99)
        self.store.save_node({'node': 'HK-HKG', 'entry_vps': 'HK', 'exit_vps': 'HKG'})

    def tearDown(self):
        self.store.db.close()

    def query(self, dimension='device', **filters):
        return self.store.query({k: [str(v)] for k, v in dict(start=60, end=300, dimension=dimension, **filters).items()})

    def test_vps_relay_both_ends_and_same_vps_deduplicated(self):
        s = self.store
        s.configure_vps({'HK-HKG':['HK','HKG','HK'], 'HKG-direct':['HKG']})
        s.sample(payload(0,0),now=100)
        s.sample(payload(150,300,connection(100,200),connection(50,100,id='b',node='HKG-direct')),now=101)
        rows={r['key']:r for r in self.query('vps')['rows']}
        self.assertEqual(rows['HK']['upload'],100)
        self.assertEqual(rows['HKG']['upload'],150)
        self.assertEqual(rows['HKG']['download'],300)
        self.assertEqual(self.query('vps')['total'],{'upload':150,'download':300})
        self.assertEqual(len(self.query('vps',source_ip='192.168.50.99')['rows']),0)
        self.assertEqual(self.query('node')['rows'][0]['key'],'HK-HKG')

    def test_vps_unknown_and_direct(self):
        s=self.store
        s.sample(payload(0,0),now=100)
        s.sample(payload(30,60,connection(10,20,node='DIRECT'),connection(20,40,id='b',node='new-node')),now=101)
        self.assertEqual([r['key'] for r in self.query('vps')['rows']],['未识别：new-node'])

    def test_baseline_delta_new_connection_and_no_double_count(self):
        s = self.store
        s.sample(payload(100, 200, connection()), now=100)
        s.sample(payload(160, 300, connection(140, 270), connection(20, 30, id='b', source='2001:db8::1')), now=101)
        s.sample(payload(160, 300, connection(140, 270), connection(20, 30, id='b', source='2001:db8::1')), now=102)
        q = self.query()
        self.assertEqual(q['total'], {'upload': 60, 'download': 100})
        self.assertEqual(q['rows'][0]['key'], self.device)
        self.assertEqual(self.query('entry_vps')['rows'][0]['key'], 'HK')
        self.assertEqual(self.query('exit_vps')['rows'][0]['key'], 'HKG')
        self.assertEqual(self.query('policy')['rows'][0]['key'], 'YouTube')
        self.assertEqual(self.query(device='other')['rows'], [])
        self.assertEqual(self.query(source_ip='2001:db8::1')['total']['download'], 30)

    def test_close_short_connections_coverage_difference(self):
        self.store.sample(payload(0, 0), now=100)
        self.store.sample(payload(500, 900, connection(100, 200)), now=101)
        q = self.query()
        self.assertEqual(q['coverage']['download'], 900)
        self.assertEqual(q['total']['download'], 200)
        self.assertEqual(q['coverage']['observed_download'], 200)
        self.assertEqual(q['series'][0]['download'], 200)

    def test_reset_failure_and_gap_rebaseline(self):
        s = self.store
        s.sample(payload(100, 200, connection()), now=100)
        s.sample(payload(1, 2, connection(1, 2)), now=101)
        s.sample(payload(2, 4, connection(2, 4)), now=102)
        s.failure(now=103)
        s.sample(payload(20, 40, connection(20, 40)), now=104)
        s.sample(payload(30, 60, connection(30, 60)), now=120)
        s.sample(payload(32, 64, connection(32, 64)), now=121)
        q = self.query()
        self.assertEqual(q['total'], {'upload': 3, 'download': 6})
        self.assertEqual({e['kind']: e['count'] for e in q['events']}, {'baseline': 1, 'fetch_error': 1, 'gap': 2, 'reset': 1})

    def test_device_reassignment_retains_history(self):
        s = self.store
        s.sample(payload(0, 0), now=100)
        s.sample(payload(10, 20, connection(10, 20)), now=101)
        s.save_device({'id': self.device, 'name': '旧机器', 'ips': []}, now=101.5)
        other = s.save_device({'name': '新机器', 'ips': ['192.168.50.10']}, now=101.6)
        s.sample(payload(30, 60, connection(30, 60)), now=102)
        q = {r['key']: r for r in self.query()['rows']}
        self.assertEqual(q[self.device]['download'], 20)
        self.assertEqual(q[other]['download'], 40)
        self.assertEqual(q[self.device]['label'], '旧机器')
        self.assertEqual(s.db.execute('SELECT COUNT(*) FROM bindings WHERE until IS NOT NULL').fetchone()[0], 2)

    def test_binding_conflicts_and_ipv6_normalization(self):
        with self.assertRaises(ValueError):
            self.store.save_device({'name': 'other', 'ips': ['::ffff:192.168.50.10']})
        with self.assertRaises(ValueError):
            self.store.save_device({'name': 'other', 'ips': ['invalid']})
        self.assertEqual(len(self.store.devices()), 1)

    def test_node_mapping_changes_only_future_and_rule_lookup(self):
        s = self.store
        s.sample(payload(0, 0), now=100)
        s.sample(payload(10, 20, connection(10, 20)), {('RuleSet', 'youtube'): '视频'}, now=101)
        s.save_node({'node': 'HK-HKG', 'entry_vps': 'HK2', 'exit_vps': 'HKG'})
        s.sample(payload(20, 40, connection(20, 40)), now=102)
        self.assertEqual({r['key'] for r in self.query('entry_vps')['rows']}, {'HK', 'HK2'})
        self.assertEqual(self.query('policy', policy='视频')['total']['download'], 20)

    def test_invalid_payload_does_not_advance_checkpoint(self):
        self.store.sample(payload(0, 0), now=100)
        with self.assertRaises(ValueError):
            self.store.sample(payload(3, 4, {'id': 'a', 'upload': -1, 'download': 1}), now=101)
        self.assertEqual(self.store.meta('checkpoint')['at'], 100)
        with self.assertRaises(ValueError):
            self.query("node; DROP TABLE buckets")

    def test_database_reopen_preserves_checkpoints(self):
        with tempfile.TemporaryDirectory() as temp:
            path = str(Path(temp) / 'stats.sqlite3')
            s = Store(path)
            s.sample(payload(100, 200, connection()), now=100)
            s.db.close()
            s = Store(path)
            s.sample(payload(130, 250, connection(130, 250)), now=101)
            q = s.query({'start': ['60'], 'end': ['300']})
            self.assertEqual(q['total'], {'upload': 30, 'download': 50})
            s.db.close()

    def test_direct_and_unmapped_nodes_and_retention(self):
        self.store.sample(payload(0, 0), now=100)
        self.store.sample(payload(2, 4, connection(1, 2, node='DIRECT'), connection(1, 2, id='b', node='new-node')), now=101)
        self.assertEqual({r['key'] for r in self.query('exit_vps')['rows']}, {'不适用', '未映射'})
        self.store.sample(payload(3, 6), now=100 + 91 * 86400)
        self.assertEqual(self.query()['rows'], [])

    def test_nested_group_counters_deduplicate_and_survive_node_switch(self):
        s = self.store
        s.sample(payload(0, 0), now=100)
        first = connection(10, 20)
        first['chains'] = ['node-a', 'HKS', 'Proxy', 'Microsoft', 'HKS']
        s.sample(payload(10, 20, first), now=101)
        second = connection(30, 60, id='b')
        second['chains'] = ['node-b', 'SG', 'Proxy', 'Microsoft']
        s.sample(payload(40, 80, first, second), now=102)
        s.sample(payload(40, 80, first, second), now=103)
        counters = {r['name']: dict(r) for r in s.db.execute('SELECT * FROM chain_totals')}
        self.assertEqual(counters['HKS']['download'], 20)
        self.assertEqual(counters['SG']['download'], 60)
        self.assertEqual(counters['Microsoft']['download'], 80)
        self.assertEqual(counters['Proxy']['download'], 80)
        self.assertEqual(self.query()['total']['download'], 80)
        self.assertEqual(s.meta('chain_since'), 100)
        # Retention removes minute history, but lifetime card counters remain.
        s.sample(payload(40, 80), now=100 + 91*86400)
        self.assertEqual(s.db.execute('SELECT download FROM chain_totals WHERE name=?', ('Microsoft',)).fetchone()[0], 80)

    def test_schema_one_migrates_without_rewriting_history(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as temp:
            path = str(Path(temp) / 'stats.sqlite3')
            s = Store(path)
            s.sample(payload(0, 0), now=100)
            s.sample(payload(10, 20, connection(10, 20)), now=101)
            s.db.execute('DROP TABLE chain_totals')
            s.db.execute("DELETE FROM meta WHERE key='chain_since'")
            s.db.execute('PRAGMA user_version=1')
            s.db.commit(); s.db.close()
            s = Store(path)
            self.assertEqual(s.db.execute('PRAGMA user_version').fetchone()[0], 6)
            self.assertEqual(s.db.execute('SELECT COUNT(*) FROM chain_totals').fetchone()[0], 0)
            s.sample(payload(20, 40, connection(20, 40)), now=102)
            self.assertEqual(s.db.execute('SELECT download FROM chain_totals WHERE name=?', ('YouTube',)).fetchone()[0], 20)
            self.assertEqual(s.query({'start':['60'], 'end':['300']})['total']['download'], 40)
            s.db.close()
            s = Store(path)
            self.assertEqual(s.db.execute('SELECT download FROM chain_totals WHERE name=?', ('YouTube',)).fetchone()[0], 20)
            self.assertEqual(s.meta('chain_since'), 102)
            s.db.close()

    def test_unbound_history_is_split_by_ip_without_reassigning(self):
        s=self.store
        s.sample(payload(0,0),now=100)
        s.sample(payload(30,60,connection(10,20,source='192.168.1.8'),connection(20,40,id='b',source='192.168.1.9')),now=101)
        before=self.query()
        self.assertEqual({r['label'] for r in before['rows']},{'192.168.1.8','192.168.1.9'})
        self.assertEqual(before['total'],{'upload':30,'download':60})
        s.save_device({'name':'现在的名称','ips':['192.168.1.8']},now=102)
        after=self.query()
        row=next(r for r in after['rows'] if r['source_ip']=='192.168.1.8')
        self.assertEqual(row['label'],'192.168.1.8')
        self.assertEqual(row['current_name'],'现在的名称')
        self.assertEqual(after['total'],before['total'])
        self.assertEqual(s.db.execute("SELECT COUNT(*) FROM buckets WHERE device='' ").fetchone()[0],2)
        self.assertEqual(self.query(source_ip='192.168.1.9')['total']['download'],40)

    def test_month_boundary_uses_shanghai_and_keeps_history(self):
        from service import month_start
        s = self.store
        edge = month_start('2026-11')
        s.sample(payload(0,0),now=edge-2)
        s.sample(payload(10,20,connection(10,20)),now=edge-1)
        self.assertEqual(s.group_totals('2026-11')['rows'],[])
        s.sample(payload(30,60,connection(30,60)),now=edge)
        self.assertEqual(s.group_totals('2026-10')['rows'][0]['download'],20)
        self.assertEqual(s.group_totals('2026-11')['rows'][0]['download'],40)
        self.assertEqual(s.device_usage('2026-10')['rows'][0]['download'],20)
        self.assertEqual(s.device_usage('2026-11')['rows'][0]['download'],40)
        s.sample(payload(30,60),now=edge+100*86400)
        self.assertEqual(s.device_usage('2026-10')['rows'][0]['download'],20)
        self.assertEqual(s.group_totals('2026-10')['rows'][0]['download'],20)
        for month in ['2026-13','2026-00','2026-1',"2026-10' OR 1=1"]:
            with self.assertRaises(ValueError):s.device_usage(month)

    def test_discovery_preserves_manual_and_detects_ip_reassignment(self):
        s=self.store
        def record(address,name,mac):return {'ip':address,'name':name,'mac':mac,'source':'mDNS'}
        address='192.168.50.22'
        s.discover_hosts([record(address,'Laptop','aa')],{address:'aa'},now=100)
        auto=next(d for d in s.devices() if address in d['ips'])
        s.discover_hosts([record('192.168.50.23','Laptop','bb')],{'192.168.50.23':'bb'},now=101)
        self.assertEqual(len([d for d in s.devices() if d['name']=='Laptop']),2)
        s.discover_hosts([], {address:'cc'},now=102)
        self.assertFalse(any(address in d['ips'] for d in s.devices()))
        s.discover_hosts([record(address,'New','cc')],{address:'cc'},now=103)
        self.assertNotEqual(next(d['id'] for d in s.devices() if address in d['ips']),auto['id'])
        new=next(d for d in s.devices() if address in d['ips'])
        s.save_device({'id':new['id'],'name':'手动名称','ips':[address]},now=104)
        s.discover_hosts([record(address,'Changed','dd')],{address:'dd'},now=105)
        self.assertEqual(next(d['name'] for d in s.devices() if address in d['ips']),'手动名称')

    def test_month_migration_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temp:
            path=str(Path(temp)/'stats.sqlite3')
            s=Store(path)
            s.sample(payload(0,0),now=100)
            s.sample(payload(10,20,connection(10,20)),now=101)
            for table in ['chain_monthly','source_monthly']:s.db.execute('DROP TABLE '+table)
            s.db.execute("DELETE FROM meta WHERE key='monthly_migrated'")
            s.db.commit();s.db.close()
            for _ in range(2):
                s=Store(path)
                self.assertEqual(s.group_totals('1970-01')['rows'][0]['download'],20)
                self.assertEqual(s.device_usage('1970-01')['rows'][0]['download'],20)
                s.close()

    def test_buckets_hourly_migration_and_buffered_flush(self):
        with tempfile.TemporaryDirectory() as temp:
            path = str(Path(temp) / 'stats.sqlite3')
            s = Store(path)
            s.sample(payload(0, 0), now=3600, commit=False)
            s.sample(payload(100, 200, connection(100, 200)), now=3601, commit=False)
            s.sample(payload(150, 350, connection(150, 350)), now=3602, commit=False)
            # 未 flush 前主库为空，flush 后落盘且 buckets 与 buckets_hourly 一致
            self.assertEqual(s.db.execute('SELECT COUNT(*) FROM buckets_hourly').fetchone()[0], 0)
            s.flush()
            q = s.query({'dimension': ['node'], 'start': ['3600'], 'end': ['7200']})
            self.assertEqual(q['total'], {'upload': 150, 'download': 350})
            self.assertEqual(q['series'], [{'at': 3600, 'upload': 150, 'download': 350}])
            # 模拟旧库清空 hourly 表并重新打开触发迁移
            s.db.execute('DELETE FROM buckets_hourly')
            s.db.execute("DELETE FROM meta WHERE key='hourly_migrated'")
            s.db.commit()
            s.close()
            s2 = Store(path)
            q2 = s2.query({'dimension': ['node'], 'start': ['3600'], 'end': ['7200']})
            self.assertEqual(q2['total'], {'upload': 150, 'download': 350})
            s2.close()

    def test_manual_binding_not_overwritten_by_router_dhcp(self):
        s = Store(':memory:')
        s.save_device({'name': '我的主电脑', 'ips': ['192.168.50.10']}, now=100)
        s.discover_hosts(
            [{'ip': '192.168.50.10', 'mac': 'aa:bb:cc:dd:ee:01', 'name': 'dhcp-auto', 'source': '主路由 DHCP'}],
            {'192.168.50.10': 'aa:bb:cc:dd:ee:01'},
            now=110,
        )
        labels = {ip: d['name'] for d in s.devices() for ip in d['ips']}
        self.assertEqual(labels['192.168.50.10'], '我的主电脑')
        s.close()

    def test_vps_auto_parse_and_filter(self):
        s = Store(':memory:')
        s.configure_vps({'HKL-Reality-v4': ['HKL'], 'LAX-Reality-v6': ['LAX'], 'LEGEND-LAX-Reality-v4': ['LEGEND-LAX'], 'HKG-Reality': ['HKG']})
        s.sample(payload(0, 0), now=3600)
        s.sample(payload(60, 120,
            connection(10, 20, id='a', node='SV-via-SVCN2-Reality'),
            connection(20, 40, id='b', node='HKL-SS-v6'),
            connection(15, 30, id='c', node='HKL-HKG-v4-XHTTP'),
            connection(15, 30, id='d', node='Legend-LAX-HY2'),
        ), now=3601)
        q = s.query({'dimension': ['vps'], 'start': ['3600'], 'end': ['7200']})
        by_vps = {r['key']: r['download'] for r in q['rows']}
        self.assertEqual(by_vps['SV'], 20)
        self.assertEqual(by_vps['SVCN2'], 20)
        self.assertEqual(by_vps['HKL'], 70)
        self.assertEqual(by_vps['HKG'], 30)
        self.assertEqual(by_vps['LEGEND-LAX'], 30)
        self.assertNotIn('unmapped_nodes', q)
        qf = s.query({'dimension': ['node'], 'start': ['3600'], 'end': ['7200'], 'vps': ['HKL']})
        self.assertEqual({r['key'] for r in qf['rows']}, {'HKL-SS-v6', 'HKL-HKG-v4-XHTTP'})
        s.close()

    def test_vps_name_parsing_edge_cases(self):
        from service import resolve_vps_path
        known = {k: k for k in ('HK', 'HKL', 'HKG', 'LAX', 'LEGEND-LAX', 'OCI')}
        cases = {
            'HKL-HKN-via-HKG': ['HKG', 'HKL', 'HKN'],
            'HKT-原生-HKN-via-HKG': ['HKG', 'HKT', 'HKN'],
            'HKN-原生66-SS-via-HKG': ['HKG', 'HKN'],
            'HKL-HKN-direct-v4': ['HKL', 'HKN'],
            'HK-v6-HKL-SS-Exit-v4': ['HK', 'HKL'],
            'LEGEND-LAX-via-LAX-SS-v6': ['LAX', 'LEGEND-LAX'],
            'Legend-LAX-HY2': ['LEGEND-LAX'],
            'OCI-Reality-v4-MO-WARP': ['OCI'],
            'HKL-Reality-v4-US-Residential': ['HKL'],
            'Reality-cmin2-v6': [],
        }
        for node, expected in cases.items():
            self.assertEqual(resolve_vps_path(node, {}, canonical_map=known), expected, node)
        # 精确配置优先于自动解析
        self.assertEqual(resolve_vps_path('HKL-HKN-via-HKG', {'HKL-HKN-via-HKG': ['X']}, canonical_map=known), ['X'])

    def test_read_conn_pool_does_not_leak_across_ephemeral_threads(self):
        with tempfile.TemporaryDirectory() as temp:
            s = Store(str(Path(temp) / 'stats.sqlite3'))
            s.sample(payload(0, 0), now=3600)
            for _ in range(40):
                t = threading.Thread(target=lambda: s.device_usage('1970-01'))
                t.start()
                t.join()
            self.assertLessEqual(s._read_pool.qsize(), 4)
            s.close()

    def test_app_categories_split_short_step_and_device_grouping(self):
        s = Store(':memory:', max_targets_per_minute=2)
        dev_id = s.save_device({'name': 'MacBook', 'ips': ['192.168.50.6', '2409:8a00::6']}, now=3659)
        s.sample(payload(0, 0), now=3660)
        s.sample(payload(100, 300,
            connection(10, 100, id='c1', source='192.168.50.6', node='HKL-SS-v6', host='api.openai.com'),
            connection(20, 80, id='c2', source='2409:8a00::6', node='DIRECT', host='upos.bilivideo.com'),
            connection(30, 60, id='c3', source='192.168.50.6', node='HKL-SS-v6', host='r1.googlevideo.com'),
            connection(40, 60, id='c4', source='192.168.50.99', node='DIRECT', host='github.com'),
        ), now=3661)
        # 高基数封顶：max_targets_per_minute=2，第 3、4 个目标归入 (其他长尾目标)，但不影响应用分类
        hosts = {r['host'] for r in s.db.execute('SELECT DISTINCT host FROM buckets')}
        self.assertIn('(其他长尾目标)', hosts)
        self.assertLessEqual(len(hosts), 3)

        # 短窗口 60s 步长 + 代理/直连拆分（短窗口查 buckets，被封顶的第 3/4 项在 buckets 中归入 other）
        q_app = s.query({'dimension': ['app'], 'start': ['3600'], 'end': ['3720'], 'step': ['60']})
        by_app = {r['key']: r for r in q_app['rows']}
        self.assertEqual(by_app['ai']['download'], 100)
        self.assertEqual(by_app['streaming']['download'], 80)
        self.assertEqual(q_app['split']['proxy_download'], 160)
        self.assertEqual(q_app['split']['direct_download'], 140)
        self.assertEqual(q_app['step'], 60)
        self.assertEqual(q_app['series'][0]['at'], 3660)

        # 长窗口查 app_hourly：在封顶前已按原始域名精确归类，不受高基数封顶影响
        q_app_hour = s.query({'dimension': ['app'], 'start': ['3600'], 'end': ['7200']})
        by_app_h = {r['key']: r for r in q_app_hour['rows']}
        self.assertEqual(by_app_h['streaming']['download'], 140)
        self.assertEqual(by_app_h['dev']['download'], 60)

        # 按应用分类下钻到设备维度（走 app_hourly）
        q_drill = s.query({'dimension': ['device'], 'start': ['3600'], 'end': ['7200'], 'app_category': ['ai']})
        self.assertEqual(len(q_drill['rows']), 1)
        self.assertEqual(q_drill['rows'][0]['key'], dev_id)
        self.assertEqual(q_drill['rows'][0]['download'], 100)

        # 设备用量按物理设备合并双栈 IP
        usage = s.device_usage('1970-01')
        self.assertEqual(len(usage['rows']), 3)
        self.assertEqual(len(usage['devices']), 2)
        mac_dev = next(d for d in usage['devices'] if d['id'] == dev_id)
        self.assertEqual(mac_dev['download'], 240)
        self.assertEqual(len(mac_dev['ips']), 2)
        s.close()

    def test_timeline_events_wan_proxy_presence_and_pagination(self):
        from router_dhcp import parse_snapshot_with_meta
        s = Store(':memory:')
        dev_id = s.save_device({'name': 'iPhone', 'ips': ['192.168.50.72']}, now=1000)
        # 策略组切换：首次基线不记录，二次变化记录
        s.observe_proxy_groups({'proxies': {'Proxy': {'all': ['A', 'B'], 'now': 'A'}}}, now=1001)
        s.observe_proxy_groups({'proxies': {'Proxy': {'all': ['A', 'B'], 'now': 'B'}}}, now=1002)
        # WAN 公网 IP 变更：首次基线，二次变更记录
        _, meta = parse_snapshot_with_meta('ZASH_DHCP_V1\n\nZASH_LEASES\n\nZASH_WAN\n1.2.3.4\nZASH_END\n')
        self.assertEqual(meta['wan_ip'], '1.2.3.4')
        s.update_wan_ip('1.2.3.4', now=1003)
        s.update_wan_ip('5.6.7.8', now=1004)
        # 设备上线与离线（超过 180s 无活动）
        s.sample(payload(0, 0), now=1005)
        s.sample(payload(10, 20, connection(10, 20, id='p1', source='192.168.50.72')), now=1006)
        s.sample(payload(10, 20), now=1200)
        res = s.timeline({'since': ['900'], 'until': ['1300'], 'limit': ['20']})
        kinds = [e['kind'] for e in res['entries']]
        self.assertIn('device_save', kinds)
        self.assertIn('proxy_switch', kinds)
        self.assertIn('wan_ip_change', kinds)
        self.assertIn('online', kinds)
        self.assertIn('offline', kinds)
        self.assertEqual(res['wan_ip'], '5.6.7.8')
        # 分类过滤
        wan_only = s.timeline({'since': ['900'], 'until': ['1300'], 'group': ['wan']})
        self.assertEqual(len(wan_only['entries']), 1)
        self.assertIn('1.2.3.4 → 5.6.7.8', wan_only['entries'][0]['detail'])
        # 设备过滤
        dev_only = s.timeline({'since': ['900'], 'until': ['1300'], 'device': [dev_id]})
        self.assertTrue(all(e['device'] == dev_id for e in dev_only['entries']))
        # 双源物理在线表解析与保活
        snap = (
            'ZASH_DHCP_V1\n\nZASH_LEASES\n\nZASH_WAN\n1.2.3.4\nZASH_CLIENTS\n'
            '{"24:4B:FE:D4:09:D8":{"5G":{"AA:BB:CC:DD:EE:01":{"ip":"192.168.50.72","rssi":"-45"}}}}\n'
            'ZASH_END\n'
        )
        _, meta2 = parse_snapshot_with_meta(snap)
        self.assertEqual(meta2['online_clients']['aa:bb:cc:dd:ee:01']['band'], '5G')
        self.assertEqual(meta2['online_clients']['24:4b:fe:d4:09:d8']['band'], 'AiMesh 节点')
        s.update_router_presence(meta2['online_clients'], now=1210)
        s.update_router_presence(meta2['online_clients'], now=1240)
        s.sample(payload(10, 20), now=1250)  # 虽无连接，但主路由物理在线表保活，不误报离线
        self.assertTrue(s._presence[dev_id]['online'])
        s.close()



class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(':memory:')
        self.config = dict(require_auth=True, api_token='a' * 32, source_id='test', interval=1, static_dir=self.temp.name, allowed_origins=['http://localhost:5173'])
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(self.store, self.config))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.store.db.close()
        self.temp.cleanup()

    def request(self, path, data=None, token=True, origin=None):
        headers = {'Authorization': 'Bearer ' + self.config['api_token']} if token else {}
        if origin:
            headers['Origin'] = origin
        request = Request(self.url + '/api/stats/' + path, headers=headers, data=json.dumps(data).encode() if data is not None else None, method='PUT' if data is not None else 'GET')
        return urlopen(request, timeout=3)

    def test_auth_cors_and_device_crud(self):
        for token, origin in [(False, None), (True, 'https://evil.example')]:
            with self.assertRaises(HTTPError) as error:
                self.request('status', token=token, origin=origin)
            self.assertEqual(error.exception.code, 401)
        with self.request('status', origin='http://localhost:5173') as response:
            self.assertEqual(response.headers['Access-Control-Allow-Origin'], 'http://localhost:5173')
            self.assertEqual(response.headers['X-Stats-Source-Id'], 'test')
            self.assertEqual(json.load(response)['source_id'], 'test')
        with self.request('devices', {'name': '电脑', 'ips': ['192.168.1.2']}) as response:
            self.assertTrue(json.load(response)['id'])
        with self.request('devices') as response:
            self.assertEqual(json.load(response)[0]['name'], '电脑')
        with self.assertRaises(HTTPError) as error:
            self.request('devices', {'name': 'bad', 'ips': ['invalid']})
        self.assertEqual(error.exception.code, 400)

    def test_group_totals_http_requires_auth_and_returns_chain_counters(self):
        self.store.sample(payload(0, 0), now=100)
        self.store.sample(payload(10, 20, connection(10, 20)), now=101)
        with self.request('group-totals?month=1970-01') as response:
            totals = json.load(response)
        self.assertEqual(totals['since'], 100)
        self.assertEqual({r['name']: r['download'] for r in totals['rows']}['YouTube'], 20)
        with self.assertRaises(HTTPError) as error:
            self.request('group-totals', token=False)
        self.assertEqual(error.exception.code, 401)
        error.exception.close()

    def test_lan_mode_automatically_allows_read_and_device_write(self):
        self.config['require_auth'] = False
        with self.request('status', token=False) as response:
            self.assertFalse(json.load(response)['auth_required'])
        with self.request('devices', {'name': '内网设备', 'ips': ['192.168.1.8']}, token=False) as response:
            self.assertTrue(json.load(response)['id'])
        with self.request('devices', token=False) as response:
            self.assertEqual(json.load(response)[0]['name'], '内网设备')

    def test_static_api_isolation(self):
        with self.assertRaises(HTTPError):
            urlopen(self.url + '/', timeout=3)
        with self.assertRaises(HTTPError) as error:
            self.request('missing')
        self.assertEqual(error.exception.code, 404)

    def test_real_collector_polling_and_backend_failure(self):
        # A real local HTTP Mihomo stub exercises collection separately from browser traffic.
        from http.server import BaseHTTPRequestHandler
        state = {'up': 0, 'fail': False, 'auth': ''}
        class Mock(BaseHTTPRequestHandler):
            def log_message(self, *_): pass
            def do_GET(self):
                state['auth'] = self.headers.get('Authorization')
                if state['fail']:
                    self.send_error(503)
                    return
                if self.path == '/rules':
                    data = {'rules': []}
                else:
                    state['up'] += 10
                    data = payload(state['up'], state['up'] * 2, connection(state['up'], state['up'] * 2))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(data).encode())
        import time
        mock = ThreadingHTTPServer(('127.0.0.1', 0), Mock)
        t = threading.Thread(target=mock.serve_forever, daemon=True)
        t.start()
        stop = threading.Event()
        collector = Collector(self.store, {'controller': f'http://127.0.0.1:{mock.server_port}', 'controller_secret': 'test-secret', 'interval': .2}, stop)
        collector.start()
        try:
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                with self.request('summary') as response:
                    summary = json.load(response)
                if summary['total']['upload'] >= 10: break
                time.sleep(.05)
            self.assertGreaterEqual(summary['total']['upload'], 10)
            self.assertEqual(state['auth'], 'Bearer test-secret')
            state['fail'] = True
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                with self.request('status') as response: status = json.load(response)
                if not status['healthy']: break
                time.sleep(.05)
            self.assertFalse(status['healthy'])
        finally:
            stop.set(); collector.join(3); mock.shutdown(); mock.server_close(); t.join()


if __name__ == '__main__':
    unittest.main()
