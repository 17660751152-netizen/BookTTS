# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, r"D:\BookTTS")
from cdp import CDP

c = CDP()
c.goto("https://github.com/", 4)
print("document.cookie:", c.ev("document.cookie")[:300])
r = c.send("Network.getAllCookies")
cks = r.get("cookies", [])
print("total cookies:", len(cks))
gh = [k for k in cks if "github" in k.get("domain", "")]
for k in gh:
    print(k["domain"], k["name"], "len", len(k.get("value", "")), "httpOnly", k.get("httpOnly"), "expires", k.get("expires"))
