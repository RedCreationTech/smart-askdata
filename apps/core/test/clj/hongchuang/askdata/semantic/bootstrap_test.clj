(ns hongchuang.askdata.semantic.bootstrap-test
  "从 Schema 生成语义草稿: 纯规则 (plan-drafts) + 写入工作区 (真实元数据库 + 桩 AI Plane)。"
  (:require
   [clojure.test :refer [deftest is testing use-fixtures]]
   [hongchuang.askdata.ai.client :as ai]
   [hongchuang.askdata.ask :as ask]
   [hongchuang.askdata.datasource :as ds]
   [hongchuang.askdata.semantic.bootstrap :as bs]
   [hongchuang.askdata.semantic.workspace :as ws]
   [hongchuang.askdata.test-utils :refer [system-state system-fixture]]
   [next.jdbc :as jdbc]
   [next.jdbc.result-set :as rs]))

(use-fixtures :once (system-fixture))

;; ---------------------------------------------------------------- 纯规则
(def tables
  [{:id 1 :schema_name "public" :table_name "orders" :comment "订单"}
   {:id 2 :schema_name "public" :table_name "customers" :comment nil}
   {:id 3 :schema_name "public" :table_name "regions" :comment "大区"}])

(def columns
  {1 [{:column_name "order_id" :ordinal 1 :data_type "bigint" :is_pk true}
      {:column_name "customer_id" :ordinal 2 :data_type "bigint" :fk_ref "public.customers.customer_id"
       :profile {:fk_source "inferred"}}
      {:column_name "order_date" :ordinal 3 :data_type "date" :comment "下单日期"}
      {:column_name "status" :ordinal 4 :data_type "character varying(20)" :profile {:distinct_in_sample 4}}
      {:column_name "amount" :ordinal 5 :data_type "numeric(12,2)" :comment "金额"}
      {:column_name "note" :ordinal 6 :data_type "text" :profile {:distinct_in_sample 950}}
      {:column_name "region_id" :ordinal 7 :data_type "int" :fk_ref "public.regions.region_id"}]
   2 [{:column_name "customer_id" :ordinal 1 :data_type "bigint" :is_pk true}
      {:column_name "customer_name" :ordinal 2 :data_type "varchar(100)" :comment "客户名称"}
      {:column_name "is_vip" :ordinal 3 :data_type "boolean"}
      {:column_name "status" :ordinal 4 :data_type "varchar(10)"}]
   3 [{:column_name "region_id" :ordinal 1 :data_type "int" :is_pk true}
      {:column_name "region_name" :ordinal 2 :data_type "varchar(20)"}]})

(deftest column-rules
  (is (= "time" (bs/column-kind {:data_type "timestamp without time zone"})))
  (is (= "time" (bs/column-kind {:data_type "datetime"})))
  (is (= "boolean" (bs/column-kind {:data_type "tinyint(1)"})))
  (is (= "categorical" (bs/column-kind {:data_type "character varying(20)"})))
  (is (nil? (bs/column-kind {:data_type "varchar(20)" :fk_ref "s.t.c"})) "外键列不生成维度")
  (is (nil? (bs/column-kind {:data_type "numeric"})) "数值列是度量")
  (is (bs/measure-column? {:data_type "decimal(10,2)"}))
  (is (bs/measure-column? {:data_type "int(11)"}))
  (is (not (bs/measure-column? {:data_type "bigint" :is_pk true})))
  (is (not (bs/measure-column? {:data_type "bigint" :fk_ref "s.t.c"}))))

(deftest plan-for-new-tables
  (let [{:keys [datasets dimensions relationships measures skipped]}
        (bs/plan-drafts {:code "erp"} (take 2 tables) columns #{} {})
        by-ref (into {} (map (juxt :ref identity)) (concat datasets dimensions))]
    (testing "数据集: 表注释作标签, 主键、默认时间维度、明细字段"
      (is (= ["ds.orders" "ds.customers"] (map :ref datasets)))
      (is (= {:ref "ds.orders" :label "订单" :datasource "erp" :source {:kind "table" :schema "public" :table "orders"}
              :primary_key ["order_id"] :default_time_dimension "dim.order_date"
              :detail_fields ["dim.order_date" "dim.status" "dim.note"]}
             (by-ref "ds.orders")))
      (is (= "customers" (:label (by-ref "ds.customers"))) "没有注释时用表名"))
    (testing "维度: 类型、时间粒度、值索引; 同名列冲突时加表名前缀"
      (is (= ["dim.order_date" "dim.status" "dim.note" "dim.customer_name" "dim.is_vip" "dim.customers_status"]
             (map :ref dimensions)))
      (is (= ["day" "week" "month" "quarter" "year"] (:time_grains (by-ref "dim.order_date"))))
      (is (= "下单日期" (:label (by-ref "dim.order_date"))))
      (is (:value_index (by-ref "dim.status")))
      (is (not (:value_index (by-ref "dim.note"))) "去重数过大不建值索引")
      (is (= "boolean" (:type (by-ref "dim.is_vip")))))
    (testing "关系: 只连同批选中或已建模的表, 标记按命名推断的外键"
      (is (= [{:from "ds.orders" :to "ds.customers" :on [["customer_id" "customer_id"]] :cardinality "many_to_one" :inferred true}]
             relationships)))
    (testing "度量候选"
      (is (= [{:dataset "ds.orders" :column "amount" :label "金额"}] measures)))
    (is (empty? skipped))))

(deftest plan-reuses-retired-refs
  (let [{:keys [datasets dimensions]}
        (bs/plan-drafts {:code "erp"} (take 1 tables) columns #{"ds.orders" "ds.erp_orders" "dim.status" "dim.order_date"} {}
                        {:datasets {["public" "orders"] "ds.erp_orders"} :dimensions {["ds.erp_orders" "status"] "dim.status"}})]
    (is (= ["ds.erp_orders"] (map :ref datasets)) "以前废弃的数据集 ref 沿用")
    (is (= ["dim.orders_order_date" "dim.status" "dim.note"] (map :ref dimensions)) "同一列的维度沿用原 ref, 其余照常占用")))

(deftest plan-respects-existing-model
  (let [{:keys [datasets dimensions relationships skipped measures]}
        (bs/plan-drafts {:code "erp"} tables columns
                        #{"ds.orders" "dim.status" "dim.customers_status" "dim.region_name"}
                        {["public" "regions"] "ds.region"})]
    (testing "ref 被占用时改用数据源前缀或表名前缀"
      (is (= ["ds.erp_orders" "ds.customers"] (map :ref datasets)))
      (is (some #{"dim.orders_status"} (map :ref dimensions)))
      (is (some #{"dim.erp_status"} (map :ref dimensions))))
    (testing "已建模的表复用原数据集, 不重复生成, 关系仍然连过去"
      (is (= [{:ref "ds.region" :reason "该表已建模"}] skipped))
      (is (not-any? #(= "ds.region" (:dataset %)) dimensions))
      (is (not-any? #(= "ds.region" (:dataset %)) measures))
      (is (some #(= {:from "ds.erp_orders" :to "ds.region" :on [["region_id" "region_id"]]} (select-keys % [:from :to :on]))
                relationships)))))

;; ---------------------------------------------------------------- 写入工作区
(defrecord StubAI [scan]
  ai/AIPlane
  (datasource-test! [_ _] {:ok true :readonly true})
  (introspect! [_ _] scan)
  (sample! [_ _] {:columns [] :rows []})
  (reload-datasources! [_] {}))

(def scan
  {:tables [{:schema "bs" :name "bs_orders" :type "table" :comment "订单"
             :columns [{:name "order_id" :ordinal 1 :data_type "bigint" :is_pk true}
                       {:name "bs_customer_id" :ordinal 2 :data_type "bigint" :fk_ref "bs.bs_customers.bs_customer_id"}
                       {:name "bs_order_day" :ordinal 3 :data_type "date"}
                       {:name "bs_qty" :ordinal 4 :data_type "integer"}]}
            {:schema "bs" :name "bs_customers" :type "table"
             :columns [{:name "bs_customer_id" :ordinal 1 :data_type "bigint" :is_pk true}
                       {:name "bs_tier" :ordinal 2 :data_type "varchar(8)" :profile {:distinct_in_sample 3}}]}]
   :duration_ms 1})

(defn- test-db? []
  (= "askdata_test" (:db (jdbc/execute-one! (:db.sql/connection (system-state)) ["SELECT current_database() AS db"]
                                            {:builder-fn rs/as-unqualified-maps}))))

(deftest bootstrap-writes-drafts
  (if-not (test-db?)
    (println "跳过 bootstrap-writes-drafts: 当前不是 askdata_test 库")
    (let [sys (system-state)
          query-fn (:db.sql/query-fn sys)
          d {:query-fn query-fn :secrets (:askdata/secrets sys) :ai (->StubAI scan)}
          u (ask/load-user query-fn (:id (query-fn :get-user-by-username {:tenant_id 1 :username "admin"})))
          code (str "bs" (System/currentTimeMillis))
          src (ds/create! d u {:code code :name "草稿测试" :type "postgresql" :conn {:host "h" :database "d" :user "u"}})
          _ (ds/introspect! d u (:id src))
          ids (map :id (ds/tables d (:id src) nil))
          r (bs/bootstrap! d u {:datasource_id (:id src) :table_ids (vec ids)})
          refs (map :ref (:created r))]
      (try
        (testing "生成的对象是草稿, 定义可读回"
          (is (= #{"ds.bs_orders" "ds.bs_customers" "dim.bs_order_day" "dim.bs_tier" "rel.bs_orders__bs_customers"} (set refs)))
          (is (= ["dataset" "dataset" "dimension" "dimension" "relationship"] (map :kind (:created r))))
          (let [row (query-fn :get-object {:tenant_id 1 :ref "ds.bs_orders"})]
            (is (= "draft" (:status row)))
            (is (= code (:datasource (ws/->data (:definition row))))))
          (is (= [{:dataset "ds.bs_orders" :column "bs_qty" :label "bs_qty"}] (:measures r))))
        (testing "再次生成: 已建模的表跳过, 不产生重复对象"
          (let [again (bs/bootstrap! d u {:datasource_id (:id src) :table_ids (vec ids)})]
            (is (empty? (:created again)))
            (is (= #{"ds.bs_orders" "ds.bs_customers"} (set (map :ref (:skipped again)))))))
        (testing "废弃后重新生成: 沿用原来的 ref, 恢复为草稿"
          (doseq [ref refs
                  :let [row (query-fn :get-object {:tenant_id 1 :ref ref})]]
            (ws/deprecate! query-fn (:id u) ref (:revision row)))
          (let [again (bs/bootstrap! d u {:datasource_id (:id src) :table_ids (vec ids)})]
            (is (= (set refs) (set (map :ref (:created again)))))
            (is (= "draft" (:status (query-fn :get-object {:tenant_id 1 :ref "ds.bs_orders"}))))))
        (testing "没有选表时报错"
          (is (= 422 (:status (ex-data (try (bs/bootstrap! d u {:datasource_id (:id src) :table_ids []})
                                            (catch clojure.lang.ExceptionInfo e e)))))))
        (finally
          (jdbc/execute! (:db.sql/connection sys) ["DELETE FROM sm_object WHERE tenant_id = 1 AND ref = ANY(?)"
                                                   (into-array String refs)]))))))
