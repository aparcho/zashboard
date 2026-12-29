"""通过专用受限 SSH 通道读取主路由 DHCP；不修改路由器配置。"""
import html
import ipaddress
import json
import os
import pwd
import re
import subprocess
from urllib.parse import unquote

MAC = re.compile(r'^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$', re.I)


def valid_record(address, mac, name):
    try:
        address = str(ipaddress.ip_address(address))
    except ValueError:
        return None
    name = str(name).strip().rstrip('.')
    if not MAC.fullmatch(mac) or not name or name in ('*','unknown') or len(name)>100 or any(ord(c)<32 for c in name):
        return None
    return {'ip':address,'mac':mac.lower(),'name':name,'source':'主路由 DHCP'}


def _normalize_band(band_key):
    b_upper = str(band_key).upper()
    if b_upper.startswith('WIRED'):
        return '有线'
    if b_upper.startswith('6G'):
        return '6G'
    if b_upper.startswith('5G'):
        return '5G'
    if b_upper.startswith('2G'):
        return '2.4G'
    return str(band_key)


def _parse_topology_tree(raw_json):
    """解析华硕 AiMesh /tmp/clientlist.json，保留 AP 归属树并去除有线桥接重复项。"""
    empty = {'aps': [], 'clients': {}}
    if not raw_json.strip():
        return empty
    try:
        tree = json.loads(raw_json)
    except ValueError:
        return empty
    if not isinstance(tree, dict):
        return empty

    ap_macs = [str(k).lower() for k in tree.keys() if MAC.fullmatch(str(k))]
    ap_set = set(ap_macs)
    ap_prefixes = {m[:14] for m in ap_set}
    ap_info = {m: {'mac': m, 'ip': '', 'uplink': '', 'parent_mac': ''} for m in ap_macs}

    # 第一遍：识别各 AP 的 IP 与回程方式
    for ap_mac_raw, bands in tree.items():
        if not MAC.fullmatch(str(ap_mac_raw)) or not isinstance(bands, dict):
            continue
        parent_mac = str(ap_mac_raw).lower()
        for band_key, clients in bands.items():
            if not isinstance(clients, dict):
                continue
            band = _normalize_band(band_key)
            for mac_raw, info in clients.items():
                if not MAC.fullmatch(str(mac_raw)):
                    continue
                mac = str(mac_raw).lower()
                info = info if isinstance(info, dict) else {}
                cand_ip = str(info.get('ip') or '').strip()
                try:
                    cand_ip = str(ipaddress.ip_address(cand_ip)) if cand_ip and cand_ip != '0.0.0.0' else ''
                except ValueError:
                    cand_ip = ''
                if mac in ap_set and mac != parent_mac:
                    if cand_ip and not ap_info[mac]['ip']:
                        ap_info[mac]['ip'] = cand_ip
                    ap_info[mac]['parent_mac'] = parent_mac
                    ap_info[mac]['uplink'] = '有线回程' if band == '有线' else f'{band} 无线回程'
                elif not cand_ip and mac[:14] in ap_prefixes:
                    # AiMesh 无线回程射频口（如 60:cf:84:00:9f:9c 对应 60:cf:84:00:9f:98）
                    for target_ap in ap_macs:
                        if target_ap != parent_mac and target_ap[:14] == mac[:14] and not ap_info[target_ap]['uplink']:
                            ap_info[target_ap]['parent_mac'] = parent_mac
                            ap_info[target_ap]['uplink'] = f'{band} 无线回程'

    # 判定主路由：优先选作为其他 AP 上游父节点且自身无 parent_mac 的节点，其次无 parent_mac 的首个 AP
    parent_set = {info['parent_mac'] for info in ap_info.values() if info['parent_mac']}
    primary_mac = (
        next((m for m in ap_macs if m in parent_set and not ap_info[m]['parent_mac']), '')
        or next((m for m in ap_macs if not ap_info[m]['parent_mac']), '')
        or (ap_macs[0] if ap_macs else '')
    )
    aps = []
    for m in ap_macs:
        is_primary = (m == primary_mac)
        aps.append({
            'mac': m,
            'ip': ap_info[m]['ip'],
            'is_primary': is_primary,
            'uplink': 'WAN' if is_primary else (ap_info[m]['uplink'] or '有线回程'),
        })

    # 第二遍：提取终端归属（无线优先于有线；卫星 AP 有线优先于主路由有线）
    clients_map = {}
    for ap_mac_raw, bands in tree.items():
        if not MAC.fullmatch(str(ap_mac_raw)) or not isinstance(bands, dict):
            continue
        ap_mac = str(ap_mac_raw).lower()
        is_primary = (ap_mac == primary_mac)
        for band_key, clients in bands.items():
            if not isinstance(clients, dict):
                continue
            band = _normalize_band(band_key)
            for mac_raw, info in clients.items():
                if not MAC.fullmatch(str(mac_raw)):
                    continue
                mac = str(mac_raw).lower()
                if mac in ap_set:
                    continue
                info = info if isinstance(info, dict) else {}
                cand_ip = str(info.get('ip') or '').strip()
                try:
                    cand_ip = str(ipaddress.ip_address(cand_ip)) if cand_ip and cand_ip != '0.0.0.0' else ''
                except ValueError:
                    cand_ip = ''
                if not cand_ip and mac[:14] in ap_prefixes:
                    continue
                rssi = str(info.get('rssi') or '').strip()
                # 优先级：无线(3) > 卫星AP有线(2) > 主路由有线(1)
                prio = 3 if band != '有线' else (1 if is_primary else 2)
                prev = clients_map.get(mac)
                if not prev or prio > prev['_prio']:
                    clients_map[mac] = {
                        'mac': mac,
                        'ip': cand_ip or (prev['ip'] if prev else ''),
                        'ap_mac': ap_mac,
                        'band': band,
                        'rssi': rssi,
                        '_prio': prio,
                    }
                elif not prev['ip'] and cand_ip:
                    prev['ip'] = cand_ip

    for item in clients_map.values():
        item.pop('_prio', None)
    return {'aps': aps, 'clients': clients_map}


def _parse_online_clients(raw_json):
    """解析华硕 AiMesh /tmp/clientlist.json，提取全屋实时在线物理客户端。"""
    online = {}
    if not raw_json.strip():
        return online
    try:
        tree = json.loads(raw_json)
    except ValueError:
        return online
    if not isinstance(tree, dict):
        return online
    for ap_mac_raw, bands in tree.items():
        if MAC.fullmatch(str(ap_mac_raw)):
            ap_mac = str(ap_mac_raw).lower()
            if ap_mac not in online:
                online[ap_mac] = {'ip': '', 'band': 'AiMesh 节点', 'rssi': ''}
        if not isinstance(bands, dict):
            continue
        for band_key, clients in bands.items():
            if not isinstance(clients, dict):
                continue
            band = _normalize_band(band_key)
            for mac_raw, info in clients.items():
                if not MAC.fullmatch(str(mac_raw)):
                    continue
                mac = str(mac_raw).lower()
                info = info if isinstance(info, dict) else {}
                cand_ip = str(info.get('ip') or '').strip()
                try:
                    cand_ip = str(ipaddress.ip_address(cand_ip)) if cand_ip else ''
                except ValueError:
                    cand_ip = ''
                rssi = str(info.get('rssi') or '').strip()
                prev = online.get(mac)
                # 若同一 MAC 同时出现在无线与有线表（如主路由回程），优先保留无线频段与有效 IP
                if not prev or (prev['band'] == '有线' and band != '有线'):
                    online[mac] = {'ip': cand_ip or (prev['ip'] if prev else ''), 'band': band, 'rssi': rssi}
                elif not prev['ip'] and cand_ip:
                    prev['ip'] = cand_ip
    return online


def parse_snapshot_with_meta(raw):
    if len(raw)>1024*1024 or not raw.startswith('ZASH_DHCP_V1\n') or not raw.rstrip().endswith('ZASH_END'):
        raise ValueError('主路由 DHCP 响应不完整')
    static, marker, rest = raw[len('ZASH_DHCP_V1\n'):].partition('\nZASH_LEASES\n')
    if not marker:
        raise ValueError('主路由 DHCP 响应缺少租约段')
    rest = rest.rsplit('ZASH_END',1)[0]
    rest, custom_marker, custom_section = rest.partition('\nZASH_CUSTOM\n')
    custom_names = {}
    if custom_marker:
        for entry in html.unescape(unquote(unquote(custom_section))).split('<'):
            fields = entry.split('>')
            if len(fields) >= 2 and MAC.fullmatch(fields[1].strip()):
                cname = fields[0].strip().rstrip('.')
                if cname and cname not in ('*', 'unknown') and len(cname) <= 100 and not any(ord(c) < 32 for c in cname):
                    custom_names[fields[1].strip().lower()] = cname
    rest, clients_marker, clients_section = rest.partition('\nZASH_CLIENTS\n')
    online_clients = _parse_online_clients(clients_section) if clients_marker else {}
    topology = _parse_topology_tree(clients_section) if clients_marker else {'aps': [], 'clients': {}}
    leases, wan_marker, wan_section = rest.partition('\nZASH_WAN\n')
    wan_ip = ''
    if wan_marker:
        for line in wan_section.splitlines():
            cand = line.strip()
            if not cand:
                continue
            try:
                addr = ipaddress.ip_address(cand)
                if not addr.is_unspecified and not addr.is_loopback:
                    wan_ip = str(addr)
                    break
            except ValueError:
                continue
    rows = {}
    for line in leases.splitlines():
        fields=line.split()
        if len(fields)>=4:
            record=valid_record(fields[2],fields[1],fields[3])
            if record:rows[record['ip']]=record
    # 路由器客户端自定义昵称（custom_clientlist）优先于设备默认租约名（如中文名“青米智能插座”）
    if custom_names:
        for ip_key, rec in rows.items():
            cname = custom_names.get(rec['mac'])
            if cname:
                rec['name'] = cname
        # 若某 MAC 仅出现在在线拓扑里而未在租约中（如仅静态 IP 的设备），也补齐名称
        for mac_l, info in (topology.get('clients') or {}).items():
            if mac_l in custom_names and info.get('ip') and info['ip'] not in rows:
                record = valid_record(info['ip'], mac_l, custom_names[mac_l])
                if record:
                    rows[record['ip']] = record
    # 显式静态名称优先于设备上报的租约名称；空静态名称不覆盖有效租约。
    for entry in html.unescape(unquote(unquote(static))).split('<'):
        fields=entry.split('>')
        if len(fields)>=4:
            record=valid_record(fields[1],fields[0],fields[3])
            if record:rows[record['ip']]=record
    return list(rows.values()), {'wan_ip': wan_ip, 'online_clients': online_clients, 'topology': topology}


def parse_snapshot(raw):
    records, _ = parse_snapshot_with_meta(raw)
    return records


def fetch_router_snapshot(config):
    host=str(config['host']);user=str(config['user']);port=int(config.get('port',22))
    if not re.fullmatch(r'[A-Za-z0-9_.:-]+',host) or not re.fullmatch(r'[A-Za-z0-9_.-]+',user) or not 1<=port<=65535:
        raise ValueError('主路由 SSH 配置无效')
    args=['ssh','-T','-o','BatchMode=yes','-p',str(port),'-i',str(config['identity_file']),user+'@'+host]
    # procd 默认 HOME=/，Dropbear 会因此读错 known_hosts；固定为运行账户的真实主目录。
    env={**os.environ,'HOME':pwd.getpwuid(os.geteuid()).pw_dir}
    result=subprocess.run(args,check=True,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=8,text=True,env=env)
    return parse_snapshot_with_meta(result.stdout.replace('\r\n','\n'))


def fetch_router_dhcp(config):
    records, _ = fetch_router_snapshot(config)
    return records
