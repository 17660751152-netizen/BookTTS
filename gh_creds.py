# -*- coding: utf-8 -*-
import sqlite3, os, shutil, glob, json

def q(db, sql, args=()):
    try:
        c = sqlite3.connect(db)
        return c.execute(sql, args).fetchall()
    except Exception as e:
        return [("ERR", str(e))]

ud = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\User Data")
print("== Edge logins (all) ==")
tmp = r"D:\BookTTS\tmp_edge\LoginData2"
shutil.copyfile(os.path.join(ud, "Default", "Login Data"), tmp)
for url, user in q(tmp, "select origin_url, username_value from logins"):
    if any(k in url.lower() for k in ("github", "codemagic", "gitlab", "apple", "google")):
        print("  ", url, "|", user)
print("total logins:", len(q(tmp, "select origin_url from logins")))

print("== Edge cookies file mtime ==")
cf = os.path.join(ud, "Default", "Network", "Cookies")
print(" ", cf, os.path.getmtime(cf))
tmp2 = r"D:\BookTTS\tmp_edge\Cookies2"
shutil.copyfile(cf, tmp2)
rows = q(tmp2, "select host_key, name, length(value), length(encrypted_value), expires_utc from cookies where host_key like '%github%'")
for r in rows:
    print("  ", r)

# Chrome / Firefox / other browsers
for name, path in [
    ("Chrome", os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\User Data")),
    ("ChromeProfile", os.path.expandvars(r"%USERPROFILE%\AppData\Local\Google\Chrome\User Data")),
    ("Firefox", os.path.expandvars(r"%APPDATA%\Mozilla\Firefox\Profiles")),
    ("Brave", os.path.expandvars(r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\User Data")),
]:
    print(name, "exists:", os.path.exists(path))
