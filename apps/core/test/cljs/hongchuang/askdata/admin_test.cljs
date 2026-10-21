(ns hongchuang.askdata.admin-test
  "管理页的纯函数 (06 §3.9): 用户属性编辑、问数运营合并相同问题、审计动作下拉。"
  (:require
   [cljs.test :refer [deftest is testing]]
   [hongchuang.askdata.admin :as a]
   [hongchuang.askdata.views.admin :as va]))

(deftest user-attributes
  (testing "属性 ↔ 编辑行: 字符串值变成单元素数组"
    (is (= [{:key "regions" :values ["华东大区" "华南大区"]} {:key "level" :values ["2"]}]
           (a/attrs->rows {:regions ["华东大区" "华南大区"] :level 2}))))
  (testing "编辑行 → 属性: 空键丢弃, 键去空格"
    (is (= {"regions" ["华东大区"]}
           (a/rows->attrs [{:key " regions " :values ["华东大区"]} {:key "" :values ["x"]}])))))

(deftest group-problem-runs
  (let [runs [{:id "r4" :question "今年的营业额" :status "clarified" :reason "澄清: 营业额?" :created_at "2026-09-23T10:04:00Z" :display_name "李思"}
              {:id "r3" :question "今年的营业额" :status "clarified" :reason "澄清: 营业额?" :created_at "2026-09-23T10:03:00Z" :display_name "张伟"}
              {:id "r2" :question "今年的营业额" :status "clarified" :reason "澄清: 营业额?" :created_at "2026-09-23T10:02:00Z" :display_name "李思"}
              {:id "r1" :question "今年的营业额" :status "rejected" :reason "无权限" :created_at "2026-09-23T10:01:00Z" :display_name "张伟"}
              {:id "d2" :question "上月收入" :status "succeeded" :rating -1 :created_at "2026-09-23T09:00:00Z" :display_name "张伟"}
              {:id "d1" :question "上月收入" :status "succeeded" :rating -1 :created_at "2026-09-23T08:00:00Z" :display_name "张伟"}]
        g (va/group-runs runs)]
    (testing "同一问题同一结论合并, 保留最近一次, 统计次数与提问人"
      (is (= ["r4" "r1" "d2" "d1"] (map :id g)))
      (is (= {:times 3 :askers ["李思" "张伟"]} (select-keys (first g) [:times :askers]))))
    (testing "差评各自保留 (各有原因与处理状态)"
      (is (= [1 1] (map :times (filter #(= -1 (:rating %)) g)))))))

(deftest audit-action-options
  (testing "先给前缀 (x.*), 再列具体动作"
    (is (= ["policy.*" "user.*" "ask" "login" "policy.row.save" "policy.metric_grant.add" "user.create"]
           (map :label (va/action-options ["ask" "login" "policy.row.save" "policy.metric_grant.add" "user.create"])))))
  (testing "动作本身与前缀同名时只出现一次 (前缀同时匹配它)"
    (is (= ["sql" "ask" "sql.execute"] (map :value (va/action-options ["ask" "sql" "sql.execute"]))))))
