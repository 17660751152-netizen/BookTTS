# -*- coding: utf-8 -*-
"""生成一个最小但合规的中文 EPUB3 测试书，用于验证解析与 bookpack 生成。"""
import zipfile, os

OUT = r"D:\BookTTS\test_book.epub"

container = '''<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>'''

opf = '''<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
 <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
  <dc:identifier id="uid">urn:uuid:booktts-test-0001</dc:identifier>
  <dc:title>雨夜听书测试</dc:title>
  <dc:creator>BookTTS</dc:creator>
  <dc:language>zh-CN</dc:language>
 </metadata>
 <manifest>
  <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
  <item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
  <item id="c2" href="ch2.xhtml" media-type="application/xhtml+xml"/>
 </manifest>
 <spine toc="ncx">
  <itemref idref="c1"/>
  <itemref idref="c2"/>
 </spine>
</package>'''

ncx = '''<?xml version="1.0" encoding="UTF-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
 <head/><docTitle><text>雨夜听书测试</text></docTitle>
 <navMap>
  <navPoint id="n1" playOrder="1"><navLabel><text>第一章 夜雨</text></navLabel><content src="ch1.xhtml"/></navPoint>
  <navPoint id="n2" playOrder="2"><navLabel><text>第二章 清晨</text></navLabel><content src="ch2.xhtml"/></navPoint>
 </navMap>
</ncx>'''

ch1 = '''<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>第一章 夜雨</title></head><body>
<h1>第一章 夜雨</h1>
<p>深夜的雨落在窗台上，滴答滴答，像是有人在轻轻数着时间。</p>
<p>林晚合上手里的书，把台灯拧暗了一点，屋子里只剩下雨声和纸张翻动的声音。</p>
<p>“如果声音能像人一样温柔，夜里就不会那么漫长了。”她这样想着，慢慢闭上了眼睛。</p>
</body></html>'''

ch2 = '''<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>第二章 清晨</title></head><body>
<h1>第二章 清晨</h1>
<p>雨停的时候天刚亮，空气里有一种洗过的干净味道。院子里有两只麻雀在屋檐下跳来跳去。</p>
<p>林晚推开窗，深吸了一口气，新的一天开始了。</p>
</body></html>'''

with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
    z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
    z.writestr("META-INF/container.xml", container)
    z.writestr("OEBPS/content.opf", opf)
    z.writestr("OEBPS/toc.ncx", ncx)
    z.writestr("OEBPS/ch1.xhtml", ch1)
    z.writestr("OEBPS/ch2.xhtml", ch2)
print("wrote", OUT, os.path.getsize(OUT))
