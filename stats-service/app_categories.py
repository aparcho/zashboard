"""基于域名后缀的轻量应用分类（零正则、纯标准库）。"""
import ipaddress

APP_CATEGORIES = (
    {'id': 'ai', 'label': 'AI / LLM', 'color': '#8b5cf6'},
    {'id': 'streaming', 'label': '视频与流媒体', 'color': '#ef4444'},
    {'id': 'dev', 'label': '开发与代码', 'color': '#334155'},
    {'id': 'apple', 'label': 'Apple / iCloud', 'color': '#64748b'},
    {'id': 'social', 'label': '社交与通讯', 'color': '#10b981'},
    {'id': 'cloud', 'label': '云服务与办公', 'color': '#3b82f6'},
    {'id': 'smart', 'label': '智能家居 / IoT', 'color': '#f97316'},
    {'id': 'gaming', 'label': '游戏与下载', 'color': '#ec4899'},
    {'id': 'homelab', 'label': '自建与内网', 'color': '#0ea5e9'},
    {'id': 'other', 'label': '其他流量', 'color': '#94a3b8'},
)

APP_CATEGORY_MAP = {c['id']: c for c in APP_CATEGORIES}

# 精确或后缀匹配表：查询时逐级剥离最左域名标签，越具体的子域名越优先。
DOMAIN_CATEGORY_MAP = {
    # AI / LLM
    'openai.com': 'ai',
    'chatgpt.com': 'ai',
    'oaiusercontent.com': 'ai',
    'oaistatic.com': 'ai',
    'anthropic.com': 'ai',
    'claude.ai': 'ai',
    'claude.com': 'ai',
    'cursor.sh': 'ai',
    'cursor.com': 'ai',
    'perplexity.ai': 'ai',
    'perplexity.com': 'ai',
    'deepseek.com': 'ai',
    'mistral.ai': 'ai',
    'huggingface.co': 'ai',
    'poe.com': 'ai',
    'cohere.com': 'ai',
    'doubao.com': 'ai',
    'gemini.google.com': 'ai',
    'generativelanguage.googleapis.com': 'ai',
    'cloudcode-pa.googleapis.com': 'ai',
    'aiplatform.googleapis.com': 'ai',
    'aistudio.google.com': 'ai',
    'x.ai': 'ai',
    'grok.com': 'ai',
    'copilot.github.com': 'ai',
    'api.githubcopilot.com': 'ai',
    # 视频与流媒体
    'youtube.com': 'streaming',
    'googlevideo.com': 'streaming',
    'ytimg.com': 'streaming',
    'youtu.be': 'streaming',
    'ggpht.com': 'streaming',
    'bilibili.com': 'streaming',
    'bilivideo.com': 'streaming',
    'bilivideo.cn': 'streaming',
    'hdslb.com': 'streaming',
    'biliapi.net': 'streaming',
    'acgvideo.com': 'streaming',
    'douyin.com': 'streaming',
    'douyinvod.com': 'streaming',
    'douyinpic.com': 'streaming',
    'douyincdn.com': 'streaming',
    'tiktok.com': 'streaming',
    'tiktokv.com': 'streaming',
    'tiktokcdn.com': 'streaming',
    'netflix.com': 'streaming',
    'nflxvideo.net': 'streaming',
    'nflxso.net': 'streaming',
    'twitch.tv': 'streaming',
    'ttvnw.net': 'streaming',
    'spotify.com': 'streaming',
    'scdn.co': 'streaming',
    'iqiyi.com': 'streaming',
    'youku.com': 'streaming',
    'v.qq.com': 'streaming',
    'disneyplus.com': 'streaming',
    'bamgrid.com': 'streaming',
    'hbo.com': 'streaming',
    'max.com': 'streaming',
    'emby.media': 'streaming',
    'plex.tv': 'streaming',
    # 开发与代码
    'github.com': 'dev',
    'githubusercontent.com': 'dev',
    'githubassets.com': 'dev',
    'ghcr.io': 'dev',
    'gitlab.com': 'dev',
    'npmjs.org': 'dev',
    'npmjs.com': 'dev',
    'pypi.org': 'dev',
    'pythonhosted.org': 'dev',
    'docker.io': 'dev',
    'docker.com': 'dev',
    'crates.io': 'dev',
    'golang.org': 'dev',
    'go.dev': 'dev',
    'brew.sh': 'dev',
    'debian.org': 'dev',
    'ubuntu.com': 'dev',
    'archlinux.org': 'dev',
    'openwrt.org': 'dev',
    'stackoverflow.com': 'dev',
    'visualstudio.com': 'dev',
    'vscode.dev': 'dev',
    'jetbrains.com': 'dev',
    'vercel.com': 'dev',
    'cloudflare.com': 'dev',
    'jsdelivr.net': 'dev',
    'unpkg.com': 'dev',
    # Apple / iCloud
    'apple.com': 'apple',
    'icloud.com': 'apple',
    'icloud-content.com': 'apple',
    'mzstatic.com': 'apple',
    'cdn-apple.com': 'apple',
    'aaplimg.com': 'apple',
    'me.com': 'apple',
    # 社交与通讯
    'telegram.org': 'social',
    't.me': 'social',
    'tdesktop.com': 'social',
    'telesco.pe': 'social',
    'twitter.com': 'social',
    'x.com': 'social',
    'twimg.com': 'social',
    'discord.com': 'social',
    'discordapp.com': 'social',
    'discordapp.net': 'social',
    'instagram.com': 'social',
    'cdninstagram.com': 'social',
    'facebook.com': 'social',
    'fbcdn.net': 'social',
    'whatsapp.com': 'social',
    'whatsapp.net': 'social',
    'reddit.com': 'social',
    'redd.it': 'social',
    'redditmedia.com': 'social',
    'weixin.qq.com': 'social',
    'wechat.com': 'social',
    'wx.qq.com': 'social',
    'xiaohongshu.com': 'social',
    'xhscdn.com': 'social',
    'weibo.com': 'social',
    'zhihu.com': 'social',
    'line.me': 'social',
    # 云服务与办公
    'google.com': 'cloud',
    'googleapis.com': 'cloud',
    'googleusercontent.com': 'cloud',
    'gstatic.com': 'cloud',
    'microsoft.com': 'cloud',
    'office.com': 'cloud',
    'office365.com': 'cloud',
    'live.com': 'cloud',
    'onedrive.com': 'cloud',
    'sharepoint.com': 'cloud',
    'windows.net': 'cloud',
    'windowsupdate.com': 'cloud',
    'amazonaws.com': 'cloud',
    'dropbox.com': 'cloud',
    'notion.so': 'cloud',
    'zoom.us': 'cloud',
    'feishu.cn': 'cloud',
    'larksuite.com': 'cloud',
    'dingtalk.com': 'cloud',
    'aliyuncs.com': 'cloud',
    'qcloud.com': 'cloud',
    'baidu.com': 'cloud',
    'pan.baidu.com': 'cloud',
    '115.com': 'cloud',
    '115cdn.net': 'cloud',
    # 智能家居 / IoT
    'mi.com': 'smart',
    'miui.com': 'smart',
    'xiaomi.com': 'smart',
    'xiaomi.net': 'smart',
    'io.mi.com': 'smart',
    'aqara.com': 'smart',
    'tuya.com': 'smart',
    'tuyacn.com': 'smart',
    'home-assistant.io': 'smart',
    'ui.com': 'smart',
    'ubnt.com': 'smart',
    'synology.com': 'smart',
    'quickconnect.to': 'smart',
    # 游戏与下载
    'steampowered.com': 'gaming',
    'steamcontent.com': 'gaming',
    'steamstatic.com': 'gaming',
    'steamcommunity.com': 'gaming',
    'epicgames.com': 'gaming',
    'playstation.net': 'gaming',
    'playstation.com': 'gaming',
    'xboxlive.com': 'gaming',
    'nintendo.net': 'gaming',
    'nintendo.com': 'gaming',
    'riotgames.com': 'gaming',
    'blizzard.com': 'gaming',
    'battle.net': 'gaming',
    'mihoyo.com': 'gaming',
    'hoyoverse.com': 'gaming',
    # 自建与内网
    'tailscale.com': 'homelab',
    'ts.net': 'homelab',
    'local': 'homelab',
    'lan': 'homelab',
    'internal': 'homelab',
    'home.arpa': 'homelab',
}


def classify_host(host, custom_rules=None):
    """返回应用分类 ID（永远在 APP_CATEGORY_MAP 中）。"""
    h = str(host or '').strip().lower().rstrip('.')
    if not h or h == '(其他长尾目标)':
        return 'other'
    # 私有/回环/CGNAT IP 归入自建与内网
    try:
        addr = ipaddress.ip_address(h.split('%')[0])
        if addr.is_private or addr.is_loopback or addr.is_link_local:
            return 'homelab'
        return 'other'
    except ValueError:
        pass
    parts = h.split('.')
    if custom_rules:
        for i in range(len(parts)):
            suffix = '.'.join(parts[i:])
            cat = custom_rules.get(suffix)
            if cat in APP_CATEGORY_MAP:
                return cat
    for i in range(len(parts)):
        suffix = '.'.join(parts[i:])
        cat = DOMAIN_CATEGORY_MAP.get(suffix)
        if cat:
            return cat
    return 'other'
