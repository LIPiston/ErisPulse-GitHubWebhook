import hashlib
import hmac
import html
import re
import uuid
from datetime import datetime


def generate_uuid_short(length=4):
    return uuid.uuid4().hex[:length]


def secret_hint(secret):
    """生成仅用于展示的 secret 掩码，绝不返回明文。

    短 secret（<5 字符）无法只保留少量首尾，统一返回全量掩码，
    避免暴露全部或大部分明文；较长 secret 仅保留首尾各 2 字符。
    """
    if not secret:
        return None
    if len(secret) < 5:
        return "••••"
    return f"{secret[:2]}…{secret[-2:]}"


def verify_signature(payload, signature, secret):
    if not signature or not secret:
        return False
    
    if not signature.startswith('sha256='):
        return False
    
    hash_algorithm, github_signature = signature.split('=', 1)
    mac = hmac.new(secret.encode('utf-8'), msg=payload, digestmod=hashlib.sha256)
    expected_signature = mac.hexdigest()
    
    return hmac.compare_digest(expected_signature, github_signature)


def format_timestamp(timestamp):
    if isinstance(timestamp, (int, float)):
        dt = datetime.fromtimestamp(timestamp)
    else:
        dt = datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
    return dt.strftime('%Y-%m-%d %H:%M:%S')


def is_bot_user(event_data):
    """GitHub App / 机器人账号（github-actions[bot] 等）识别。"""
    sender = event_data.get('sender', {}) or {}
    login = sender.get('login') or ''
    return login.endswith('[bot]') or sender.get('type') == 'Bot'


def _inline_md_to_html(text):
    if not text:
        return ""
    text = re.sub(r'`([^`]+)`', r'<code style="background: rgba(0,0,0,0.06); padding: 1px 4px; border-radius: 3px; font-size: 12px;">\1</code>', text)
    text = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', text)
    text = re.sub(r'(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)', r'<em>\1</em>', text)
    text = re.sub(r'~~(.+?)~~', r'<del>\1</del>', text)
    text = re.sub(r'\[([^\]]+)\]\(([^)]+)\)', r'<a href="\2" style="color: #1565c0; text-decoration: none;">\1</a>', text)
    return text


def markdown_to_html(md_text):
    if not md_text:
        return ""
    md_text = html.escape(md_text)
    lines = md_text.split('\n')
    html_parts = []
    in_list = False
    in_code_block = False

    for line in lines:
        stripped = line.strip()

        if stripped.startswith('```'):
            if in_code_block:
                html_parts.append('</code></pre>')
                in_code_block = False
            else:
                if in_list:
                    html_parts.append('</ul>')
                    in_list = False
                lang = stripped[3:].strip()
                if lang:
                    html_parts.append(f'<pre><code class="{lang}">')
                else:
                    html_parts.append('<pre><code>')
                in_code_block = True
            continue

        if in_code_block:
            html_parts.append(_inline_md_to_html(line))
            continue

        if re.match(r'^---+\s*$', stripped):
            if in_list:
                html_parts.append('</ul>')
                in_list = False
            html_parts.append('<hr style="border: none; border-top: 1px solid #e0e0e0; margin: 8px 0;">')
            continue

        header_match = re.match(r'^(#{1,6})\s+(.+)$', stripped)
        if header_match:
            if in_list:
                html_parts.append('</ul>')
                in_list = False
            level = len(header_match.group(1))
            sizes = {1: '18px', 2: '16px', 3: '14px', 4: '13px', 5: '13px', 6: '12px'}
            size = sizes.get(level, '13px')
            content = _inline_md_to_html(header_match.group(2))
            html_parts.append(f'<div style="font-size: {size}; font-weight: bold; margin: 8px 0 4px;">{content}</div>')
            continue

        if stripped.startswith('&gt;') or stripped.startswith('>'):
            if in_list:
                html_parts.append('</ul>')
                in_list = False
            quote_content = re.sub(r'^(?:&gt;|>)\s*', '', stripped)
            html_parts.append(f'<div style="border-left: 3px solid #1565c0; padding: 4px 8px; margin: 4px 0; color: #555; font-size: 13px;">{_inline_md_to_html(quote_content)}</div>')
            continue

        list_match = re.match(r'^(\s*)-\s+(.*)$', line)
        if list_match:
            indent = len(list_match.group(1))
            content = _inline_md_to_html(list_match.group(2))
            if not in_list:
                html_parts.append('<ul style="margin: 4px 0; padding-left: 20px;">')
                in_list = True
            margin = f"margin-left: {indent * 8}px; " if indent > 0 else ""
            html_parts.append(f'<li style="{margin}font-size: 13px; margin-bottom: 2px;">{content}</li>')
            continue

        if in_list:
            html_parts.append('</ul>')
            in_list = False

        if not stripped:
            html_parts.append('<div style="height: 6px;"></div>')
            continue

        html_parts.append(f'<div style="font-size: 13px; line-height: 1.6;">{_inline_md_to_html(stripped)}</div>')

    if in_list:
        html_parts.append('</ul>')
    if in_code_block:
        html_parts.append('</code></pre>')

    return '\n'.join(html_parts)