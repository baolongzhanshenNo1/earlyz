"""对比原文档与产物的节/页眉绑定结构。"""
import sys
import zipfile
from lxml import etree

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
R = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'

def dump(path, label):
    with zipfile.ZipFile(path) as z:
        doc = etree.fromstring(z.read('word/document.xml'))
        rels = etree.fromstring(z.read('word/_rels/document.xml.rels'))
        relmap = {r.get('Id'): r.get('Target') for r in rels}
        hdrs = {}
        for n in z.namelist():
            if n.startswith('word/header') and n.endswith('.xml'):
                h = etree.fromstring(z.read(n))
                hdrs[n] = ''.join(t.text or '' for t in h.iter(W + 't'))
        body = doc.find(W + 'body')
        print('=== %s ===' % label)
        cur = []
        si = 0
        for b in body:
            sp = None
            if b.tag == W + 'p':
                ppr = b.find(W + 'pPr')
                if ppr is not None:
                    sp = ppr.find(W + 'sectPr')
            elif b.tag == W + 'sectPr':
                sp = b
            if sp is not None:
                first_txt = ''
                for c in cur:
                    t = ''.join(x.text or '' for x in c.iter(W + 't')).strip()
                    if t:
                        first_txt = t[:14]
                        break
                refs = []
                for hr in sp.findall(W + 'headerReference'):
                    rid = hr.get(R + 'id')
                    tgt = relmap.get(rid, '?')
                    full = 'word/' + tgt if tgt and not tgt.startswith('word/') else tgt
                    refs.append('%s=%s(%r)' % (hr.get(W + 'type'), full, hdrs.get(full, '?')))
                titlepg = sp.find(W + 'titlePg') is not None
                print('s%d 首段[%r] titlePg=%s refs=%s' % (si, first_txt, titlepg, refs))
                si += 1
                cur = []
            else:
                cur.append(b)

if __name__ == '__main__':
    dump(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else 'doc')
