# -*- coding: utf-8 -*-
import sys, re
sys.path.insert(0, r"D:\BookTTS")
from cdp import CDP

c = CDP()
c.goto("https://github.com/", 5)
print("url:", c.ev("location.href"))
print("title:", c.ev("document.title"))
print("notif redirect:", c.ev("fetch('/notifications',{redirect:'follow'}).then(r=>r.url)"))
print("user meta:", c.ev("(document.querySelector('meta[name=octolytics-dimension-user_login]')||{}).content || (document.querySelector('meta[name=user-login]')||{}).content || 'none'"))
html = c.ev("fetch('/').then(r=>r.text())") or ""
m = re.findall(r'octolytics-dimension-user_login" content="([^"]+)"', html)
print("login from html:", m[:3])
for pat in [r'"currentUser":"([^"]+)"', r'"login":"([^"]+)"']:
    mm = re.findall(pat, html)
    print(pat, mm[:3])
print("html len", len(html))
print("snippet has sign in:", "Sign in" in html, "/login" in html[:20000])
