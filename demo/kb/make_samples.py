"""生成知识库 Demo 资料 (示例药业, 内容虚构): 四种格式各一份, 与 Demo 语义模型的指标口径一致。

    python3 demo/kb/make_samples.py          # 写到 demo/kb/ 下

也被测试与端到端脚本调用 (samples() 返回 {文件名: bytes}), 不依赖写出的文件。
需要: python-docx, openpyxl, python-pptx, reportlab (PDF 用内置的宋体 STSong-Light)。
"""
from __future__ import annotations

import io
import os

DOCX = "销售指标口径手册.docx"
PDF = "差旅费用管理制度.pdf"
XLSX = "客户分级与折扣规则.xlsx"
PPTX = "2026年销售政策培训.pptx"


def manual_docx() -> bytes:
    from docx import Document

    d = Document()
    d.add_heading("示例药业 销售指标口径手册 (2026 版)", level=0)
    d.add_heading("一、总则", level=1)
    d.add_paragraph("本手册统一销售、财务与商务部门的指标口径。未特别说明时, 金额均为不含税金额, 统计日期为下单日期, "
                    "大区按客户归属划分。口径如有调整, 以财务部发布的最新版本为准。")
    d.add_heading("二、销售类指标", level=1)
    d.add_heading("2.1 销售收入", level=2)
    d.add_paragraph("销售收入指已完成订单的不含税销售金额, 不扣减退货, 按下单日期统计。"
                    "业务部门也常说“营业收入”或“开票收入”, 均指同一口径。")
    d.add_heading("2.2 单均金额", level=2)
    d.add_paragraph("单均金额 = 销售收入 ÷ 订单数, 反映每笔订单的平均规模, 也叫“平均订单金额”。")
    d.add_heading("2.3 毛利与毛利率", level=2)
    d.add_paragraph("毛利 = 销售收入 − 标准成本 × 销售数量; 毛利率 = 毛利 ÷ 销售收入。"
                    "标准成本每年 1 月由财务部更新, 年中不调整, 因此毛利不含销售费用与管理费用。")
    d.add_heading("三、回款类指标", level=1)
    d.add_heading("3.1 回款率", level=2)
    d.add_paragraph("回款率 = 当期实际回款金额 ÷ 当期应收账款金额 × 100%, 按月统计, 以财务确认到账日期为准。"
                    "回款率低于 85% 的大区需在次月 10 日前提交回款改进计划。")
    d.add_heading("3.2 应收账款周转天数", level=2)
    d.add_paragraph("应收账款周转天数 = 期末应收账款余额 ÷ 当期销售收入 × 当期天数, 简称 DSO, 按月统计。"
                    "天数越少, 说明回款越快。")
    d.add_heading("四、指标对照表", level=1)
    t = d.add_table(rows=1, cols=3)
    for i, h in enumerate(["指标", "口径", "负责部门"]):
        t.rows[0].cells[i].text = h
    for row in [("销售收入", "已完成订单的不含税金额", "财务部"), ("退货率", "退货金额 ÷ 同期销售收入", "商务部"),
                ("回款率", "实际回款金额 ÷ 应收账款金额", "财务部")]:
        cells = t.add_row().cells
        for i, v in enumerate(row):
            cells[i].text = v
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def policy_pdf() -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen import canvas

    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    pages = [
        ["第一章 总则",
         "第一条 为规范员工出差与费用报销, 控制差旅成本, 制定本制度。",
         "第二条 本制度适用于示例药业全体员工, 包括各大区销售代表与商务人员。",
         "第二章 住宿标准",
         "第三条 一线城市 (北京、上海、广州、深圳) 住宿费每人每晚不超过 600 元;",
         "省会城市不超过 450 元; 其他城市不超过 350 元。超出部分由个人承担。",
         "第四条 两人同性别出差原则上合住一间, 按单人标准的 1.5 倍报销。"],
        ["第三章 交通标准",
         "第五条 出差优先乘坐高铁二等座; 单程 6 小时以上可乘坐飞机经济舱。",
         "第六条 市内交通凭票据实报销, 每天不超过 100 元。",
         "第四章 报销流程",
         "第七条 出差结束后 15 个工作日内在费控系统提交报销, 附发票与行程单。",
         "第八条 报销由直属经理审批; 单次金额超过 5000 元的需大区总监审批。"],
        ["第五章 餐补与其他",
         "第九条 出差期间每人每天餐补 100 元, 按实际出差天数发放, 无需发票。",
         "第十条 本制度由财务部负责解释, 自 2026 年 1 月 1 日起施行。"],
    ]
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    for n, lines in enumerate(pages, start=1):
        c.setFont("STSong-Light", 9)
        c.drawString(60, 810, "示例药业 内部制度 差旅费用管理制度")
        c.setFont("STSong-Light", 11)
        y = 770
        for line in lines:
            if line.startswith("第") and "章" in line[:4]:
                c.setFont("STSong-Light", 13)
                y -= 6
                c.drawString(60, y, line)
                c.setFont("STSong-Light", 11)
                y -= 24
            else:
                c.drawString(60, y, line)
                y -= 20
        c.setFont("STSong-Light", 9)
        c.drawString(290, 40, f"- {n} -")
        c.showPage()
    c.save()
    return buf.getvalue()


def rules_xlsx() -> bytes:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "客户分级"
    ws.append(["客户等级", "年采购额 (万元)", "折扣上限", "账期 (天)", "说明"])
    ws.append(["A 级", "500 及以上", "8%", 90, "战略客户, 折扣超过 5% 需大区总监审批"])
    ws.append(["B 级", "100–500", "5%", 60, "重点客户, 由大区经理审批"])
    ws.append(["C 级", "100 以下", "2%", 30, "一般客户, 不单独审批"])
    ws2 = wb.create_sheet("特殊客户")
    ws2.append(["客户类型", "规则"])
    ws2.append(["等级医院", "账期按招标合同执行, 不参与客户分级折扣"])
    ws2.append(["连锁药店", "年度返利按季度结算, 返利比例不超过 3%"])
    ws2.append(["单体药店", "现款现货, 不给账期"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def training_pptx() -> bytes:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[0])
    s.shapes.title.text = "2026 年销售政策培训"
    s.placeholders[1].text = "商务部 · 2026 年 1 月"
    for title, bullets, notes in [
        ("年度目标", ["全年销售收入目标 12 亿元, 同比增长 15%", "心脑血管类销售收入占比不低于 35%"], None),
        ("新品上市激励", ["新品上市前 6 个月的销售收入按 1.5 倍计入销售代表业绩", "激励按季度核算, 次季度首月发放"], None),
        ("销售代表考核口径", ["考核以目标达成率为主 (权重 70%), 回款率为辅 (权重 30%)", "回款率低于 85% 时当季奖金减半"],
         "目标达成率 = 销售收入 ÷ 销售目标, 口径与问数系统一致"),
    ]:
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = title
        tf = s.placeholders[1].text_frame
        tf.text = bullets[0]
        for b in bullets[1:]:
            tf.add_paragraph().text = b
        if notes:
            s.notes_slide.notes_text_frame.text = notes
    s = prs.slides.add_slide(prs.slide_layouts[5])
    s.shapes.title.text = "季度奖金系数"
    tbl = s.shapes.add_table(3, 2, Inches(1), Inches(2), Inches(6), Inches(1.5)).table
    for r, (a, b) in enumerate([("目标达成率", "奖金系数"), ("100% 及以上", "1.2"), ("80%–100%", "1.0")]):
        tbl.cell(r, 0).text, tbl.cell(r, 1).text = a, b
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def samples() -> dict[str, bytes]:
    return {DOCX: manual_docx(), PDF: policy_pdf(), XLSX: rules_xlsx(), PPTX: training_pptx()}


if __name__ == "__main__":
    out = os.path.dirname(os.path.abspath(__file__))
    for name, data in samples().items():
        with open(os.path.join(out, name), "wb") as f:
            f.write(data)
        print(f"{name}: {len(data)} 字节")
