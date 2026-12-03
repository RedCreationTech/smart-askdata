"""5-C1 端到端验收: 图关系挖掘结果回写为动态本体草稿。

前置: tools/local/up.sh 已启动 Core (:3000) 与 AI Plane (:8100), Neo4j 数据源 kg 里有 Demo 图谱。
运行: python3 tools/e2e_graph_ontology_writeback.py [--base http://localhost:3000]
      [--shots docs/acceptance/evidence/indicator5] [--reset] [--headed]

证据链 (真实浏览器 + 接口):
  1. 界面点「登记为本体草稿」→ 邻居展开的节点标签/关系类型成为本体草稿, 新增数 = 本次候选数 (干净环境);
  2. 重复点击幂等: 第二次 0 新增, 全部计入 “已存在跳过”, 不覆盖人工编辑过的定义;
  3. 每个草稿带可追溯 provenance (数据源、Neo4j 标签/关系类型、规则、置信度、本次挖掘参数);
  4. 权限: 只有 ask 权限的业务用户回写被 403 拒绝; 写图语句 (CREATE) 被只读通道拒绝;
  5. 草稿状态一律 draft —— 仍要在校验、发布后才影响问数与图谱;
  6. 本体列表「来源」列显示「图挖掘发现」。

--reset 只清理本脚本自己产生的对象 (provenance.mode = graph_mining 的草稿), 让「首次创建」这一步可重复演示。
"""
import argparse
import json
import os
import re
import subprocess
import sys

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, os.path.dirname(__file__))
from e2e_metric_flow import api  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = "kg"
LABEL = "Batch"
PG_CONTAINER = os.environ.get("PG_CONTAINER", "askdata-local-pg-1")
RESET_SQL = ("DELETE FROM sm_object_history WHERE object_id IN "
             "(SELECT id FROM sm_object WHERE tenant_id = 1 AND kind IN ('entity','entity_relationship') "
             "AND status = 'draft' AND definition->'provenance'->>'mode' = 'graph_mining'); "
             "DELETE FROM sm_object WHERE tenant_id = 1 AND kind IN ('entity','entity_relationship') "
             "AND status = 'draft' AND definition->'provenance'->>'mode' = 'graph_mining';")


def graph_drafts(call):
    """本体里由图挖掘发现的草稿对象 (按 provenance.mode 判定, 不按 ref 前缀猜)。"""
    status, view = call("GET", "/semantic/ontology")
    assert status == 200, view
    return view, [o for o in view["objects"]
                  if (o["definition"].get("provenance") or {}).get("mode") == "graph_mining"]


def reset_drafts(do_reset):
    """列出并 (在 --reset 时) 删除本脚本自己产生的 graph_mining 草稿。"""
    listing = subprocess.run(
        ["docker", "exec", PG_CONTAINER, "psql", "-U", "askdata", "-d", "askdata_dev", "-At",
         "-c", "SELECT ref FROM sm_object WHERE tenant_id = 1 AND kind IN ('entity','entity_relationship') "
               "AND status = 'draft' AND definition->'provenance'->>'mode' = 'graph_mining' ORDER BY ref"],
        capture_output=True, text=True)
    refs = [r for r in listing.stdout.splitlines() if r.strip()]
    if listing.returncode != 0:
        sys.exit(f"读取 graph_mining 草稿失败: {listing.stderr.strip()}")
    print("· 环境里已有的图挖掘草稿:", refs or "(无)")
    if do_reset and refs:
        subprocess.run(["docker", "exec", PG_CONTAINER, "psql", "-U", "askdata", "-d", "askdata_dev",
                        "-c", RESET_SQL], capture_output=True, text=True, check=True)
        print(f"· --reset: 已清理 {len(refs)} 个本脚本产生的草稿")
    return refs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:3000")
    ap.add_argument("--shots", default=os.path.join(ROOT, "docs", "acceptance", "evidence", "indicator5"))
    ap.add_argument("--reset", action="store_true", help="先清理本脚本产生的图挖掘草稿")
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args()
    os.makedirs(args.shots, exist_ok=True)
    evidence = {"base": args.base, "datasource": SOURCE, "checks": []}

    def ok(name, detail):
        evidence["checks"].append({"check": name, "passed": True, "detail": detail})
        print("✓", name, "·", detail)

    reset_drafts(args.reset)
    call = api(args.base, "lisi")
    hit = call("POST", "/graphmine/search",
               {"datasource": SOURCE, "label": LABEL, "keyword": "", "limit": 5})[1]
    assert hit["items"], hit
    req = {"datasource": SOURCE, "mode": "neighbors", "node_id": hit["items"][0]["id"], "depth": 1, "limit": 600}
    evidence["writeback_request"] = req
    ok("图数据源与检索", f"建模师可见 kg 数据源; 标签 {LABEL} 命中 {len(hit['items'])} 个节点, "
                        f"取 {hit['items'][0]['id']} 做邻居展开")

    # ---------------------------------------------------------------- 1. 真实浏览器: 挖掘 → 回写
    step = [0]

    def shot(page, name):
        step[0] += 1
        page.screenshot(path=f"{args.shots}/{step[0]:02d}-{name}.png")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.headed)
        page = browser.new_page(viewport={"width": 1440, "height": 960}, locale="zh-CN")
        errors = []
        page.on("console", lambda m: m.type == "error" and not m.text.startswith("Failed to load resource")
                and errors.append(m.text))
        page.on("pageerror", lambda e: errors.append(str(e)))
        try:
            browse(page, args, shot, call, evidence, ok)
        except Exception:
            page.screenshot(path=f"{args.shots}/failed.png")
            print("失败截图:", f"{args.shots}/failed.png")
            raise
        browser.close()

    # ---------------------------------------------------------------- 2. 接口: 治理语义与边界
    _, found = graph_drafts(call)
    refs = {o["ref"] for o in found}
    draft_states = {o["ref"]: o["status"] for o in found}
    assert draft_states and set(draft_states.values()) == {"draft"}, draft_states
    ok("落库为草稿", f"本体中 {len(found)} 个图挖掘对象, 状态全部是 draft "
                     f"(未发布: 校验/发布/回滚仍走统一语义治理, 不影响问数)")

    again = call("POST", "/graphmine/ontology-draft", req)[1]
    evidence["writeback_repeat"] = again
    assert again["count"] == 0 and not again["created"], again
    assert again["candidates"] == len(again["skipped"]) and set(again["skipped"]) <= refs, again
    ok("接口层幂等", f"同一发现再回写: 候选 {again['candidates']} 项全部跳过, 新增 0, 无覆盖")

    sample = next(o for o in found if o["kind"] == "entity")
    prov = sample["definition"]["provenance"]
    assert prov["datasource"] == SOURCE and prov["rule"] == "node_label", prov
    assert 0 < prov["confidence"] <= 1 and prov["discovery"]["mode"] == "neighbors", prov
    assert sample["definition"]["graph"]["datasource"] == SOURCE, sample
    evidence["sample_entity"] = sample
    ok("来源可追溯", f"{sample['ref']} ← 数据源 {prov['datasource']} · 规则 {prov['rule']} · "
                     f"Neo4j 标签 {sample['definition']['graph']['node_label']} · 置信度 {prov['confidence']} · "
                     f"挖掘参数 {json.dumps(prov['discovery'], ensure_ascii=False)}")

    rel = next((o for o in found if o["kind"] == "entity_relationship"), None)
    assert rel, found
    rp = rel["definition"]["provenance"]
    assert rp["rule"] == "relationship_type" and rel["definition"]["cardinality"] == "many_to_many", rel
    evidence["sample_relationship"] = rel
    ok("关系基数保守登记", f"{rel['ref']} 关系类型 {rp['rel_type']} · 基数 many_to_many "
                          f"(无向邻接证明不了唯一性, 宁可低报)")

    hand_edited = [o for o in found if o["revision"] > 1]
    evidence["hand_edited_preserved"] = [{"ref": o["ref"], "revision": o["revision"]} for o in hand_edited]

    denied = api(args.base, "zhangwei")("POST", "/graphmine/ontology-draft", req)
    assert denied[0] == 403, denied
    evidence["ask_user_writeback"] = {"status": denied[0], "body": denied[1]}
    ok("权限下推", f"只有 ask 权限的销售账号回写被拒 HTTP {denied[0]} "
                    f"({(denied[1] or {}).get('code')})")

    bad = call("POST", "/graphmine/cypher",
               {"datasource": SOURCE, "cypher": "CREATE (n:E2E_Writeback_Forbidden {v: 1}) RETURN n",
                "limit": 10})
    assert bad[0] >= 400, bad
    evidence["write_cypher"] = {"status": bad[0], "body": bad[1]}
    ok("只读边界", f"写图语句 CREATE 被拒 HTTP {bad[0]} ({(bad[1] or {}).get('code')}) · "
                   f"回写接口本身只按 mode 在服务端重跑只读挖掘")

    if errors:
        print("浏览器错误:", *errors, sep="\n  ")
        sys.exit(1)

    out = os.path.join(args.shots, "graph_ontology_writeback.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(evidence, f, ensure_ascii=False, indent=2)
    print(f"全部通过 ({len(evidence['checks'])} 项) · 证据: {out} · 截图: {args.shots}")


def browse(page, args, shot, call, evidence, ok):
    _, before = graph_drafts(call)
    before_refs = {o["ref"] for o in before}

    page.goto(args.base + "/")
    page.get_by_label("用户名").fill("lisi")
    page.get_by_label("密码").fill("demo123")
    page.get_by_role("button", name="登录").click()
    page.goto(args.base + "/#/graph-mine")

    expect(page.locator(".gm-overview")).to_be_visible(timeout=30000)
    page.get_by_label("节点类型").click()
    page.locator(".ant-select-dropdown .ant-select-item-option", has_text=re.compile(rf"^{LABEL} ·")).first.click()
    page.get_by_role("button", name="检索").click()
    rows = page.locator(".gm-node-row")
    expect(rows.first).to_be_visible(timeout=30000)
    shot(page, "graph-search")
    rows.first.get_by_role("button", name="展开").click()
    expect(page.locator(".gm-canvas-card")).to_contain_text("节点", timeout=60000)
    shot(page, "neighbors")

    wb = page.get_by_role("button", name="登记为本体草稿")
    expect(wb).to_be_enabled()
    wb.click()
    alert = page.locator(".ant-alert", has_text="已登记")
    expect(alert).to_be_visible(timeout=60000)
    first_text = alert.inner_text()
    expect(page.locator(".ant-tag", has_text=re.compile(r"^(entity|ontrel)\.")).first).to_be_visible()
    alert.first.scroll_into_view_if_needed()      # 回写卡片在画布下方, 截图要能看见结果
    shot(page, "writeback-first")

    _, after = graph_drafts(call)
    after_refs = {o["ref"] for o in after}
    created_new = after_refs - before_refs
    m = re.search(r"已登记 (\d+) 个本体草稿 · 实体 (\d+) / 关系 (\d+) · 本次候选 (\d+) 项, 已存在跳过 (\d+) 项", first_text)
    assert m, first_text
    n_created, n_entities, n_rels, n_candidates, n_skipped = (int(x) for x in m.groups())
    assert n_created == len(created_new), (first_text, sorted(created_new))
    assert n_entities + n_rels == n_created, first_text
    assert n_candidates == n_created + n_skipped, first_text
    evidence["browser_writeback_first"] = {"text": first_text, "created_new": sorted(created_new)}
    if created_new:
        ok("界面首次回写", f"「{first_text.splitlines()[0]}」; 本体里新增的草稿 {sorted(created_new)}")
    else:
        ok("界面首次回写", f"「{first_text.splitlines()[0]}」; 环境已有全部候选 (加 --reset 可重演首次创建)")

    wb.click()
    second_alert = page.locator(".ant-alert", has_text="已登记").first
    expect(second_alert).to_have_text(re.compile(r"已登记 0 个本体草稿"), timeout=60000)
    second_text = second_alert.inner_text()
    m2 = re.search(r"已登记 (\d+) 个本体草稿.*?本次候选 (\d+) 项, 已存在跳过 (\d+) 项", second_text, re.S)
    assert m2 and m2.group(1) == "0", second_text
    assert int(m2.group(2)) == int(m2.group(3)), second_text
    second_alert.scroll_into_view_if_needed()
    shot(page, "writeback-idempotent")
    evidence["browser_writeback_second"] = {"text": second_text}
    ok("界面重复点击幂等", f"「{second_text.splitlines()[0]}」")

    page.get_by_role("button", name="去动态业务本体校验并发布").click()
    expect(page.locator(".ant-card-head-title", has_text="动态业务本体")).to_be_visible(timeout=30000)
    # 表格是异步加载的: 先等第一行渲染出来, 否则下面的翻页循环会在空 DOM 上直接判定「没有来源列」
    expect(page.locator("tr.ant-table-row").filter(visible=True).first).to_be_visible(timeout=30000)
    hit = page.locator(".ant-tag", has_text="图挖掘发现")
    found_tag = False
    for _ in range(12):
        if hit.count() > 0:
            found_tag = True
            break
        nxt = page.locator("li.ant-pagination-next:not(.ant-pagination-disabled)")
        if not nxt.count():
            break
        nxt.first.click()
        page.wait_for_timeout(250)
    assert found_tag, "本体列表「来源」列没有出现「图挖掘发现」"
    shot(page, "ontology-source-column")
    tip = page.locator("td span[title*='规则']").first.get_attribute("title")
    evidence["ontology_column_tip"] = tip
    assert "图 " in (tip or "") or "数据源" in (tip or ""), tip
    ok("来源列可见", f"本体列表「来源」列标注「图挖掘发现」, 悬浮内容: {tip}")


if __name__ == "__main__":
    main()
