"""在现场赛独立 Neo4j 实例准备 30 个质检批次、3 个站点和 30 条检查关系。"""
import os
import subprocess
import time
from pathlib import Path
from neo4j import GraphDatabase
from neo4j.exceptions import ServiceUnavailable
from bench import client


def prepare(base):
    password = os.environ["FIELD_NEO_PASSWORD"]
    subprocess.run(["docker", "compose", "-f", str(Path(__file__).with_name("graph.yml")),
                    "up", "-d", "neo"], check=True)
    with GraphDatabase.driver("bolt://127.0.0.1:57689", auth=("neo4j", password)) as db:
        for i in range(90):
            try:
                db.verify_connectivity()
                break
            except (ServiceUnavailable, OSError):
                if i == 89:
                    raise
                time.sleep(1)
        with db.session(database="neo4j") as s:
            s.run("""UNWIND range(1, 30) AS id
                MERGE (b:InspectionBatch {id:id}) SET b.name='质检批次 '+toString(id)
                MERGE (w:Workstation {id:id%3}) SET w.name='检查站 '+toString(id%3)
                MERGE (b)-[:INSPECTED_AT]->(w)""").consume()
    call = client(base)
    src = next(d for d in call("GET", "/datasources")["items"] if d["code"] == "kg")
    call("PATCH", f"/datasources/{src['id']}", {"conn": {"host": "127.0.0.1", "port": 57689,
         "database": "neo4j", "user": "neo4j"}, "password": password})
    graph = call("POST", "/graphmine/overview", {"datasource": "kg"})["overview"]
    if (graph["nodes"], graph["relationships"]) != (33, 30):
        raise ValueError("图谱节点数或关系数与质检样本不符")
    print("33 nodes / 30 relationships")
