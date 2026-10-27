#!/usr/bin/env python3
"""生成 Demo 质量追溯知识图谱 (智治引擎 M5)。

连接: NEO4J_URI (默认 bolt://127.0.0.1:57687), NEO4J_USER (neo4j), NEO4J_PASSWORD (askdata-local)。
幂等: 先删除 demo=true 的节点与关系, 再重建。所有节点带 demo=true 标记。
"""
from __future__ import annotations

import datetime as dt
import os
import random

from neo4j import GraphDatabase

URI = os.environ.get("NEO4J_URI", "bolt://127.0.0.1:57687")
USER = os.environ.get("NEO4J_USER", "neo4j")
PASSWORD = os.environ.get("NEO4J_PASSWORD", "askdata-local")

rng = random.Random(20261027)
BASE_DATE = dt.date(2026, 7, 1)

EQUIPMENTS = [
    ("EQ01", "相控阵雷达", "JY-R200", "整机"),
    ("EQ02", "短波通信电台", "JY-C880", "整机"),
    ("EQ03", "火控计算机", "JY-F310", "整机"),
    ("EQ04", "惯性导航组件", "JY-N520", "部件"),
    ("EQ05", "军用电源模块", "JY-P100", "部件"),
]
COMPONENTS = [
    "天线阵面", "收发组件", "信号处理板", "电源板", "结构件", "连接器", "散热组件", "控制芯片",
    "射频前端", "本振模块", "滤波组件", "功放模块", "背板", "机箱", "显示组件", "按键面板",
    "陀螺仪", "加速度计", "导航计算机", "减振器", "变压器", "整流模块", "储能电容", "防护外壳",
]
SUPPLIERS = [
    ("SU01", "北方精密制造", "一级", "北京"),
    ("SU02", "华东电子科技", "一级", "南京"),
    ("SU03", "长风机械", "二级", "西安"),
    ("SU04", "银河半导体", "一级", "成都"),
    ("SU05", "恒信线缆", "二级", "苏州"),
    ("SU06", "蓝天热控", "二级", "合肥"),
    ("SU07", "中科材料", "一级", "沈阳"),
    ("SU08", "金城结构件", "三级", "洛阳"),
]
PROCESSES = [
    ("贴片焊接", 30, 245, 0.6), ("波峰焊", 35, 250, 0.5), ("三防涂覆", 40, 60, 0.2),
    ("高低温老化", 480, 85, 0.1), ("振动筛选", 120, 25, 0.3), ("气密性检测", 20, 25, 0.4),
    ("电性能测试", 45, 25, 0.2), ("终检包装", 15, 25, 0.1),
]
DEVICES = [
    ("DV01", "高速贴片机 SMT-8", "正常"), ("DV02", "回流焊炉 RF-6", "正常"),
    ("DV03", "波峰焊机 WS-3", "维护中"), ("DV04", "老化箱 AG-12", "正常"),
    ("DV05", "振动台 VT-5", "正常"), ("DV06", "气密检测仪 AT-2", "正常"),
    ("DV07", "频谱分析仪 SA-9", "正常"), ("DV08", "示波器 OS-4", "正常"),
    ("DV09", "三防涂覆线 CT-1", "正常"), ("DV10", "X 光检测仪 XR-2", "正常"),
    ("DV11", "恒温恒湿箱 HC-7", "正常"), ("DV12", "自动光学检测 AOI-3", "维护中"),
]
WORKERS = ["张建国", "李海峰", "王卫东", "刘志强", "陈晓明", "赵立军", "周文斌", "吴俊杰",
           "徐国庆", "孙德胜", "马晓东", "朱建华", "胡跃进", "郭春生", "何建平"]
DEFECTS = [
    ("虚焊", "致命", "焊点润湿不良, 存在间歇性断路风险"),
    ("元器件失效", "致命", "上电测试无输出, 疑似来料批次问题"),
    ("密封不良", "严重", "气密性检测泄漏率超标"),
    ("参数漂移", "严重", "老化后频率偏移超出允差"),
    ("外观划伤", "一般", "结构件表面涂层划伤"),
    ("装配错位", "严重", "连接器插针未完全到位"),
    ("线束破损", "一般", "线束外皮磨损露出屏蔽层"),
    ("涂层脱落", "轻微", "三防漆局部起泡脱落"),
]


def main():
    driver = GraphDatabase.driver(URI, auth=(USER, PASSWORD))
    try:
        driver.verify_connectivity()
        with driver.session() as s:
            s.run("MATCH (n) WHERE n.demo = true DETACH DELETE n").consume()

            s.run("UNWIND $rows AS r CREATE (:Equipment {demo: true, code: r[0], name: r[1], model: r[2], category: r[3]})",
                  rows=EQUIPMENTS).consume()

            comps = []
            for i, cname in enumerate(COMPONENTS, start=1):
                eq = EQUIPMENTS[(i - 1) % len(EQUIPMENTS)]
                comps.append((f"CP{i:02d}", cname, f"CP-{i:03d}", eq[0], SUPPLIERS[(i - 1) % len(SUPPLIERS)][0]))
            s.run("UNWIND $rows AS r CREATE (:Component {demo: true, code: r[0], name: r[1], part_no: r[2],"
                  " equipment_code: r[3], supplier_code: r[4]})", rows=comps).consume()

            s.run("UNWIND $rows AS r CREATE (:Supplier {demo: true, code: r[0], name: r[1], level: r[2], region: r[3]})",
                  rows=SUPPLIERS).consume()

            batches = []
            for i in range(1, 61):
                comp = comps[(i - 1) % len(comps)]
                made = BASE_DATE + dt.timedelta(days=i // 2)
                batches.append((f"B{i:03d}", f"LOT-2026-{i:03d}", made.isoformat(),
                                rng.choice([20, 30, 50, 80, 100]), rng.choice(["合格", "合格", "合格", "返修"]),
                                comp[0], EQUIPMENTS[(i - 1) % len(EQUIPMENTS)][0]))
            s.run(
                "UNWIND $rows AS r CREATE (:Batch {demo: true, code: r[0], batch_no: r[1], produced_at: r[2],"
                " qty: r[3], status: r[4], component_code: r[5], equipment_code: r[6]})",
                rows=batches).consume()

            procs = []
            for bi, b in enumerate(batches, start=1):
                for step, (pname, duration, temp, pressure) in enumerate(PROCESSES, start=1):
                    code = f"P{bi:03d}-{step}"
                    procs.append((code, pname, step, duration, round(temp + rng.uniform(-3, 3), 1),
                                  round(pressure + rng.uniform(-0.05, 0.05), 2), b[0],
                                  DEVICES[(bi + step) % len(DEVICES)][0],
                                  f"WK{((bi + step) % len(WORKERS)) + 1:02d}"))
            s.run(
                "UNWIND $rows AS r CREATE (:Process {demo: true, code: r[0], name: r[1], seq: r[2],"
                " duration_min: r[3], temperature: r[4], pressure: r[5], batch_code: r[6],"
                " device_code: r[7], worker_code: r[8]})",
                rows=procs).consume()

            s.run("UNWIND $rows AS r CREATE (:Device {demo: true, code: r[0], name: r[1], status: r[2]})",
                  rows=DEVICES).consume()
            s.run("UNWIND $rows AS r CREATE (:Worker {demo: true, code: r[0], name: r[1], team: r[2]})",
                  rows=[(f"WK{i:02d}", n, ["总装一车间", "总装二车间", "电装车间", "调试车间"][i % 4])
                        for i, n in enumerate(WORKERS, start=1)]).consume()

            defects = []
            for i in range(1, 26):
                b = batches[(i * 7) % len(batches)]
                dtype, severity, desc = DEFECTS[(i - 1) % len(DEFECTS)]
                proc_idx = ((i * 7) % len(batches)) * len(PROCESSES) + (i % len(PROCESSES))
                defects.append((f"DF{i:02d}", f"DEF-2026-{i:03d}", dtype, severity, desc,
                                b[0], procs[proc_idx][0], DEVICES[(i * 3) % len(DEVICES)][0]))
            s.run(
                "UNWIND $rows AS r CREATE (:Defect {demo: true, code: r[0], event_no: r[1], name: r[2],"
                " severity: r[3], description: r[4], batch_code: r[5], process_code: r[6], device_code: r[7]})",
                rows=defects).consume()

            s.run("MATCH (e:Equipment {demo: true}) MATCH (c:Component {demo: true}) "
                  "WHERE c.equipment_code = e.code CREATE (e)-[:HAS_COMPONENT]->(c)").consume()
            s.run("MATCH (c:Component {demo: true}) MATCH (s:Supplier {demo: true}) "
                  "WHERE s.code = c.supplier_code CREATE (c)-[:SUPPLIED_BY]->(s)").consume()
            s.run("MATCH (b:Batch {demo: true}) MATCH (c:Component {demo: true}) "
                  "WHERE c.code = b.component_code CREATE (b)-[:MAKES]->(c)").consume()
            s.run("MATCH (b:Batch {demo: true}) MATCH (e:Equipment {demo: true}) "
                  "WHERE e.code = b.equipment_code CREATE (b)-[:ASSEMBLED_INTO]->(e)").consume()
            s.run("MATCH (p:Process {demo: true}) MATCH (b:Batch {demo: true}) "
                  "WHERE b.code = p.batch_code CREATE (b)-[:UNDERGOES]->(p)").consume()
            s.run("MATCH (p:Process {demo: true}) MATCH (d:Device {demo: true}) "
                  "WHERE d.code = p.device_code CREATE (p)-[:USES_DEVICE]->(d)").consume()
            s.run("MATCH (f:Defect {demo: true}) MATCH (b:Batch {demo: true}) "
                  "WHERE b.code = f.batch_code CREATE (b)-[:HAS_DEFECT]->(f)").consume()
            s.run("MATCH (f:Defect {demo: true}) MATCH (p:Process {demo: true}) "
                  "WHERE p.code = f.process_code CREATE (f)-[:TRACED_TO]->(p)").consume()
            s.run("MATCH (f:Defect {demo: true}) MATCH (d:Device {demo: true}) "
                  "WHERE d.code = f.device_code CREATE (f)-[:RELATED_DEVICE]->(d)").consume()
            s.run("MATCH (p:Process {demo: true}) MATCH (w:Worker {demo: true}) "
                  "WHERE w.code = p.worker_code CREATE (p)-[:OPERATED_BY]->(w)").consume()

            counts = s.run("MATCH (n) WHERE n.demo = true WITH count(n) AS nodes "
                           "MATCH ()-[r]->() WHERE r.demo IS NULL AND startNode(r).demo = true "
                           "RETURN nodes, count(r) AS rels").single()
        print(f"Demo 图数据已写入 {URI}: {counts['nodes']} 节点, {counts['rels']} 关系")
    finally:
        driver.close()


if __name__ == "__main__":
    main()
