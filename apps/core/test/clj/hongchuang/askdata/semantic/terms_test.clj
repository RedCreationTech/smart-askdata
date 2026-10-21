(ns hongchuang.askdata.semantic.terms-test
  "同义词管理: 校验与 CSV (纯函数) + 增改/审核/导入/反馈建议 (askdata_test 库)。"
  (:require
   [clojure.string :as str]
   [clojure.test :refer [deftest is testing use-fixtures]]
   [hongchuang.askdata.ask :as ask]
   [hongchuang.askdata.fixtures :as fx]
   [hongchuang.askdata.seed :as seed]
   [hongchuang.askdata.semantic.terms :as terms]
   [hongchuang.askdata.semantic.workspace :as ws]
   [hongchuang.askdata.test-utils :refer [system-state system-fixture]]
   [next.jdbc :as jdbc]
   [next.jdbc.result-set :as rs]))

(use-fixtures :once (system-fixture))

(def objects
  {"metric.sales_revenue" {:ref "metric.sales_revenue" :label "销售收入" ::ws/kind "metric"}
   "metric.sales_target" {:ref "metric.sales_target" :label "销售目标" ::ws/kind "metric"}
   "metric.gross_profit" {:ref "metric.gross_profit" :label "毛利" ::ws/kind "metric"}
   "dim.region" {:ref "dim.region" :label "大区" ::ws/kind "dimension"}
   "dim.product_category" {:ref "dim.product_category" :label "产品线" ::ws/kind "dimension"}})

(defn- err [f] (try (f) nil (catch clojure.lang.ExceptionInfo e (ex-message e))))

(deftest check-term-rules
  (testing "同义词: 目标可以写 ref 或名称, 类型可以写中文"
    (is (= {:text "营业额" :kind "synonym" :target "metric.sales_revenue"}
           (terms/check-term objects {:text " 营业额 " :kind "synonym" :target "metric.sales_revenue"})))
    (is (= "metric.sales_revenue" (:target (terms/check-term objects {:text "营收" :kind "同义词" :target "销售收入"})))))
  (testing "值别名与歧义词的目标形状"
    (is (= {:dim "dim.product_category" :values ["感冒类"]}
           (:target (terms/check-term objects {:text "感冒药" :kind "值别名" :target {:dim "产品线" :values ["感冒类" " " "感冒类"]}}))))
    (is (= ["metric.sales_revenue" "metric.sales_target"]
           (:target (terms/check-term objects {:text "业绩" :kind "ambiguous" :target ["销售收入" "metric.sales_target"]})))))
  (testing "拒绝的情况"
    (is (re-find #"找不到目标" (err #(terms/check-term objects {:text "x" :kind "synonym" :target "metric.nope"}))))
    (is (re-find #"两个指标" (err #(terms/check-term objects {:text "x" :kind "ambiguous" :target ["销售收入"]}))))
    (is (re-find #"至少对应一个取值" (err #(terms/check-term objects {:text "x" :kind "value_alias" :target {:dim "dim.region" :values []}}))))
    (is (re-find #"无需添加" (err #(terms/check-term objects {:text "毛利" :kind "synonym" :target "metric.gross_profit"}))))
    (is (re-find #"已是 metric.gross_profit 的名称" (err #(terms/check-term objects {:text "毛利" :kind "synonym" :target "metric.sales_revenue"}))))
    (is (re-find #"类型" (err #(terms/check-term objects {:text "x" :kind "别的" :target "metric.sales_revenue"}))))
    (is (re-find #"不能为空" (err #(terms/check-term objects {:text " " :kind "synonym" :target "metric.sales_revenue"}))))))

(deftest csv-parsing
  (is (= [["词条" "类型" "目标"] ["营业额" "同义词" "metric.sales_revenue"] ["a,b" "值别名" "dim.region=华东\"大区\"|华北"]]
         (terms/parse-csv "﻿词条,类型,目标\r\n营业额,同义词,metric.sales_revenue\n\"a,b\",值别名,\"dim.region=华东\"\"大区\"\"|华北\"\n\n")))
  (is (= [["x" ""]] (terms/parse-csv "x,"))))

(defn- test-db? []
  (= "askdata_test" (:db (jdbc/execute-one! (:db.sql/connection (system-state)) ["SELECT current_database() AS db"]
                                            {:builder-fn rs/as-unqualified-maps}))))

(deftest manage-terms
  (if-not (test-db?)
    (println "跳过 terms-test/manage-terms: 当前不是 askdata_test 库")
    (let [query-fn (:db.sql/query-fn (system-state))
          _ (seed/seed-demo! query-fn (str fx/repo-root "/demo/semantic_model.json"))
          u (ask/load-user query-fn (:id (query-fn :get-user-by-username {:tenant_id 1 :username "lisi"})))
          text (str "测试说法" (mod (System/currentTimeMillis) 100000))
          find-term (fn [t] (some #(when (= t (:text %)) %) (terms/list-all query-fn)))
          cleanup! #(jdbc/execute! (:db.sql/connection (system-state))
                                   ["DELETE FROM askdata.sm_term WHERE tenant_id = 1 AND text LIKE ?" (str text "%")])]
      (try
        (testing "新建 → 生效, 进入工作区快照"
          (terms/create! query-fn u {:text text :kind "synonym" :target "销售收入"})
          (is (= {:status "approved" :target "metric.sales_revenue" :target_text "销售收入" :broken []}
                 (select-keys (find-term text) [:status :target :target_text :broken])))
          (is (some #(= text (:text %)) (:terms (ws/snapshot query-fn)))))
        (testing "修改目标"
          (terms/update! query-fn u (:id (find-term text)) {:text text :kind "synonym" :target "metric.sales_qty"})
          (is (= "metric.sales_qty" (:target (find-term text)))))
        (testing "问数反馈: 回应澄清时生成待审核建议, 不进快照; 采纳后生效"
          (let [raw {:intent "clarify" :clarify {:reason "missing_metric"}
                     :evidence [{:span (str text "B") :target "metric.order_count" :via "vector" :score 0.8}]}]
            (is (some? (terms/suggest-from-choice! query-fn u raw {:metrics [{:ref "metric.order_count"}]})))
            (is (nil? (terms/suggest-from-choice! query-fn u raw {:metrics [{:ref "metric.order_count"}]})) "不重复生成")
            (is (nil? (terms/suggest-from-choice! query-fn u (assoc-in raw [:clarify :reason] "ambiguous_term")
                                                  {:metrics [{:ref "metric.order_count"}]})) "歧义澄清不生成")
            (let [s (find-term (str text "B"))]
              (is (= ["draft" "feedback"] [(:status s) (:source s)]))
              (is (not-any? #(= (str text "B") (:text %)) (:terms (ws/snapshot query-fn))))
              (terms/review! query-fn u [(:id s)] "approved")
              (is (= "approved" (:status (find-term (str text "B"))))))))
        (testing "CSV 导入: 预检不写入, 错误逐行返回; 导出可再导入"
          (let [csv (str "词条,类型,目标\n" text "C,同义词,毛利\n" text "D,值别名,dim.region=华东大区|华北大区\n"
                         text "E,歧义词,销售收入|销售目标\n" text "F,同义词,不存在的指标\n")
                dry (terms/import! query-fn u {:csv csv :dry_run true})]
            (is (= [4 3 0] ((juxt :rows :valid :imported) dry)))
            (is (= [5] (map :line (:errors dry))))
            (is (nil? (find-term (str text "C"))))
            (is (= 3 (:imported (terms/import! query-fn u {:csv csv}))))
            (is (= {:dim "dim.region" :values ["华东大区" "华北大区"]} (:target (find-term (str text "D")))))
            (is (= "import" (:source (find-term (str text "E")))))
            (is (str/includes? (terms/export-csv query-fn) (str text "D,值别名,dim.region=华东大区|华北大区,生效")))))
        (testing "拒绝的词条不进快照"
          (terms/review! query-fn u [(:id (find-term (str text "C")))] "rejected")
          (is (not-any? #(= (str text "C") (:text %)) (:terms (ws/snapshot query-fn)))))
        (finally (cleanup!))))))
