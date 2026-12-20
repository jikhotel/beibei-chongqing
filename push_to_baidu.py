#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键推送站点全部链接到百度搜索资源平台
用法：
  1. 到 https://ziyuan.baidu.com/ 登录 → 普通收录 → API提交 → 复制 token（形如 xxxx）
  2. python3 push_to_baidu.py YOUR_TOKEN
  3. 若手动复制了完整接口地址，也支持：python3 push_to_baidu.py http://data.zz.baidu.com/urls?site=...&token=...
"""
import sys, urllib.request, urllib.parse

SITE = 'chongqingbeibei.top'
PAGES = [''] + [
    'guide-4days.html','guide-wulong.html','guide-3days.html','guide-hongyadong.html',
    'guide-hotpot.html','guide-transport.html','guide-5days.html','guide-budget.html',
    'guide-best-season.html','guide-cableway.html','guide-ciqikou.html','guide-liziba.html',
    'guide-jiefangbei.html','guide-wulong-9licheng.html','guide-nanbin.html','guide-family.html',
]
URLS = '\n'.join('https://%s/%s' % (SITE, p) for p in PAGES)

def main():
    if len(sys.argv) < 2:
        print('用法: python3 push_to_baidu.py <token 或 完整API地址>')
        print('推送 %d 条链接' % len(PAGES))
        sys.exit(1)
    arg = sys.argv[1]
    api = arg if arg.startswith('http') else 'http://data.zz.baidu.com/urls?site=%s&token=%s' % (SITE, arg)
    req = urllib.request.Request(
        api,
        data=URLS.encode('utf-8'),
        headers={'Content-Type':'text/plain','User-Agent':'curl/7.12.1'},
        method='POST')
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            print('HTTP', r.status)
            print(r.read().decode('utf-8'))
    except Exception as e:
        print('推送失败:', e)
        print('请检查 token 是否正确、站点是否已验证')

if __name__ == '__main__':
    main()
