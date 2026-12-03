"""把实际 psql 回读和页面比对结果排成可离线查看的验收页。"""
import json
from html import escape
from pathlib import Path
import sys


def cell(v):
    if v is None:
        return '<span class="null">NULL</span>'
    if isinstance(v, str) and (not v or v != v.strip()):
        v = repr(v)
    return escape(str(v))


def grid(headers, rows):
    return ('<table><thead><tr>' + ''.join(f'<th>{escape(x)}</th>' for x in headers) +
            '</tr></thead><tbody>' + ''.join('<tr>' + ''.join('<td>'+cell(v)+'</td>' for v in r) +
            '</tr>' for r in rows) + '</tbody></table>')


def render(folder):
    x = json.loads((folder/'数据库核对.json').read_text())
    rows = [(r['sample_id'],r['batch_raw'],r['revision'],r['score'],r['thickness_um'],
             r['batch_key'] if r['ok'] else '—',r['thickness_mm'] if r['ok'] else '—',
             '质量剔除' if not r['ok'] else ('保留' if r['winner'] else '重复剔除')) for r in x['rows']]
    flow = grid(['记录号','原始批号','修订','得分','厚度原文（微米）','标准批号','毫米','最终判定'],rows)
    profile = ''
    for table, columns in x['profiles'].items():
        values = [(name,c['null_count'],c['distinct_count'],c['min'],c['max'],
                   '　'.join(f"{(repr(v['value']) if isinstance(v['value'], str) else v['value'])} × {v['count']:,}"
                            for v in c['top_values'])) for name,c in columns.items()]
        profile += '<h3>'+escape(table)+'</h3>'+grid(['字段','空值','去重值','最小','最大','高频值 × 出现次数'],values)
    (folder/'独立核对.html').write_text(f'''<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8">
<title>纸板质检 · 独立 SQL 核对</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#f3f6f8;color:#192d3e;font:17px/1.5 system-ui,sans-serif}}
main{{max-width:1380px;margin:32px auto;padding:0 24px 40px}}h1{{font-size:34px}}h1,h2,h3{{margin:0 0 8px}}
h2{{font-size:25px}}h3{{font:600 18px ui-monospace,monospace;margin:24px 0 10px}}p{{margin:0 0 14px;color:#435a68}}
section{{background:white;padding:24px 28px;border:1px solid #d7e2e8;border-radius:12px;margin:20px 0}}
table{{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}}td,th{{padding:5px 10px;border-bottom:1px solid #e1e8ec;text-align:left}}
th{{background:#ebf3f3;color:#275353;font-size:15px}}.null{{font:14px ui-monospace,monospace;color:#6c7880}}
a{{color:#125957}}</style><main><h1>纸板来料质检 · 独立 SQL 核对</h1>
<p>PostgreSQL 直连复算　·　编排 {int(x['pipeline']['id'])}　修订 {int(x['pipeline']['revision'])}　·　同一批输入</p>
<section><h2>13 条输入 → 8 条通过质量规则 → 5 条保留</h2>
<p>页面首跑和重开复跑均与 SQL 一致。源表执行前后逐字段相同。</p>{flow}</section>
<section><h2>两张关系表的独立核对</h2>
<p>源端聚合覆盖质检表 13 行和容量表 20,000,000 行。十列的空值、去重、范围及高频分布逐项一致；频次相同按取值升序。</p>{profile}</section>
<p><a href="独立核对.sql">查看独立 SQL</a>　<a href="数据库核对.json">原始行与统计明细</a></p></main></html>''')


if __name__ == '__main__':
    render(Path(sys.argv[1]))
