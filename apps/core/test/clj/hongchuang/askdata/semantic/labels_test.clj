(ns hongchuang.askdata.semantic.labels-test
  "中文名称建议: 挑出英文名称的数据集/维度 → 桩 AI Plane 给建议 → 批量写回工作区 (askdata_test 库)。"
  (:require
   [clojure.test :refer [deftest is testing use-fixtures]]
   [hongchuang.askdata.ai.client :as ai]
   [hongchuang.askdata.ask :as ask]
   [hongchuang.askdata.fixtures :as fx]
   [hongchuang.askdata.seed :as seed]
   [hongchuang.askdata.semantic.labels :as labels]
   [hongchuang.askdata.semantic.workspace :as ws]
   [hongchuang.askdata.test-utils :refer [system-state system-fixture]]
   [next.jdbc :as jdbc]
   [next.jdbc.result-set :as rs]))

(use-fixtures :once (system-fixture))

(deftest needs-label
  (is (labels/needs-label? "customer_type"))
  (is (labels/needs-label? nil))
  (is (not (labels/needs-label? "客户类型")))
  (is (not (labels/needs-label? "SKU 编号"))))

(defrecord StubAI [seen names]
  ai/AIPlane
  (labels! [_ req]
    (reset! seen req)
    {:model "stub" :labels (for [{:keys [ref name]} (:items req)] {:ref ref :label (get names name)})}))

(defn- conn [] (:db.sql/connection (system-state)))
(defn- test-db? []
  (= "askdata_test" (:db (jdbc/execute-one! (conn) ["SELECT current_database() AS db"] {:builder-fn rs/as-unqualified-maps}))))

(defn- cleanup! []
  (jdbc/execute! (conn) ["DELETE FROM askdata.sm_object_history WHERE object_id IN
                           (SELECT id FROM askdata.sm_object WHERE ref IN ('ds.t_lbl_visit', 'dim.t_lbl_channel', 'dim.t_lbl_note'))"])
  (jdbc/execute! (conn) ["DELETE FROM askdata.sm_object WHERE ref IN ('ds.t_lbl_visit', 'dim.t_lbl_channel', 'dim.t_lbl_note')"]))

(deftest suggest-and-apply
  (if-not (test-db?)
    (println "跳过 labels-test: 当前不是 askdata_test 库")
    (let [query-fn (:db.sql/query-fn (system-state))
          _ (seed/seed-demo! query-fn (str fx/repo-root "/demo/semantic_model.json"))
          user (ask/load-user query-fn (:id (query-fn :get-user-by-username {:tenant_id 1 :username "lisi"})))
          seen (atom nil)
          deps {:query-fn query-fn :ai (->StubAI seen {"t_lbl_visit" "拜访记录" "channel" "拜访渠道"})}]
      (cleanup!)
      (try
        (ws/create-object! query-fn (:id user) "dataset"
                           {:ref "ds.t_lbl_visit" :label "t_lbl_visit" :datasource "erp"
                            :source {:kind "table" :schema "public" :table "t_lbl_visit"} :primary_key ["id"]})
        (ws/create-object! query-fn (:id user) "dimension"
                           {:ref "dim.t_lbl_channel" :label "channel" :dataset "ds.t_lbl_visit" :expr "channel" :type "categorical"})
        (ws/create-object! query-fn (:id user) "dimension"
                           {:ref "dim.t_lbl_note" :label "note" :dataset "ds.t_lbl_visit" :expr "note" :type "categorical"})
        (testing "只挑英文名称的数据集/维度 (Demo 的中文名称不在其中), 维度带所在表"
          (let [{:keys [model items]} (labels/suggest! deps {})]
            (is (= "stub" model))
            (is (every? (set (map :ref items)) ["ds.t_lbl_visit" "dim.t_lbl_channel" "dim.t_lbl_note"]))
            (is (every? #(labels/needs-label? (:current %)) items))
            (is (= {:kind "dimension" :current "channel" :name "channel" :table "t_lbl_visit" :table_label "t_lbl_visit"
                    :suggested "拜访渠道"}
                   (select-keys (some #(when (= "dim.t_lbl_channel" (:ref %)) %) items)
                                [:kind :current :name :table :table_label :suggested])))
            (is (nil? (:suggested (some #(when (= "dim.t_lbl_note" (:ref %)) %) items))) "模型看不出含义时没有建议")
            (is (not-any? :current (:items @seen)) "发给模型的只有上下文, 不含当前名称")))
        (testing "refs 限定范围"
          (is (= ["dim.t_lbl_note"] (map :ref (:items (labels/suggest! deps {:refs ["dim.t_lbl_note" "metric.sales_revenue"]}))))))
        (testing "采纳: 写回草稿并留历史; 空名称跳过; 名称没变的不写"
          (is (= {:updated 2 :refs ["ds.t_lbl_visit" "dim.t_lbl_channel"]}
                 (labels/apply! deps user {:items [{:ref "ds.t_lbl_visit" :label " 拜访记录 "} {:ref "dim.t_lbl_channel" :label "拜访渠道"}
                                                   {:ref "dim.t_lbl_note" :label " "} {:ref "dim.nope" :label "不存在"}]})))
          (is (= "拜访记录" (:label (query-fn :get-object {:tenant_id 1 :ref "ds.t_lbl_visit"}))))
          (is (= "拜访渠道" (:label (ws/->data (:definition (query-fn :get-object {:tenant_id 1 :ref "dim.t_lbl_channel"}))))))
          (is (= {:updated 0 :refs []} (labels/apply! deps user {:items [{:ref "ds.t_lbl_visit" :label "拜访记录"}]})))
          (is (= #{"dim.t_lbl_note"} (set (filter #{"ds.t_lbl_visit" "dim.t_lbl_channel" "dim.t_lbl_note"}
                                                  (map :ref (:items (labels/suggest! deps {}))))))))
        (testing "校验: 全是空名称 / 名称太长 → 422"
          (is (= 422 (:status (try (labels/apply! deps user {:items [{:ref "dim.t_lbl_note" :label ""}]}) nil
                                   (catch clojure.lang.ExceptionInfo e (ex-data e))))))
          (is (= "labels.too_long" (:code (try (labels/apply! deps user {:items [{:ref "dim.t_lbl_note" :label (apply str (repeat 41 "长"))}]}) nil
                                               (catch clojure.lang.ExceptionInfo e (ex-data e)))))))
        (finally (cleanup!))))))
