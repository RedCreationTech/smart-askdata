(ns hongchuang.askdata.datasource-test
  "数据源登记 / 测试 / 扫描结果存储 (真实元数据库 + 桩 AI Plane)。"
  (:require
   [clojure.test :refer [deftest is testing use-fixtures]]
   [hongchuang.askdata.ai.client :as ai]
   [hongchuang.askdata.ask :as ask]
   [hongchuang.askdata.datasource :as ds]
   [hongchuang.askdata.secrets :as secrets]
   [hongchuang.askdata.test-utils :refer [system-state system-fixture]]
   [next.jdbc :as jdbc]
   [next.jdbc.result-set :as rs]))

(defn- only-on-test-db [f]
  (let [db (:db (jdbc/execute-one! (:db.sql/connection (system-state)) ["SELECT current_database() AS db"]
                                   {:builder-fn rs/as-unqualified-maps}))]
    (if (= "askdata_test" db) (f) (println "跳过 datasource-test: 当前连接的是" db))))

(use-fixtures :once (fn [f] ((system-fixture) #(only-on-test-db f))))

(def scan
  {:tables [{:schema "public" :name "orders" :type "table" :comment "订单" :row_estimate 10
             :columns [{:name "order_id" :ordinal 1 :data_type "bigint" :nullable false :is_pk true}
                       {:name "customer_id" :ordinal 2 :data_type "bigint" :nullable false :is_pk false
                        :fk_ref "public.customers.customer_id" :profile {:fk_source "inferred" :samples ["1"]}}]}
            {:schema "public" :name "customers" :type "table" :comment nil :row_estimate 3
             :columns [{:name "customer_id" :ordinal 1 :data_type "bigint" :nullable false :is_pk true}]}]
   :duration_ms 5})

(defrecord StubAI [calls]
  ai/AIPlane
  (datasource-test! [_ req] (swap! calls conj [:test req]) {:ok true :readonly true :version "16" :latency_ms 1})
  (introspect! [_ req] (swap! calls conj [:introspect req]) scan)
  (sample! [_ req] (swap! calls conj [:sample req]) {:columns ["a"] :rows [[1]] :sql "SELECT"})
  (reload-datasources! [_] (swap! calls conj [:reload]) {}))

(defn- deps []
  (let [sys (system-state)]
    {:query-fn (:db.sql/query-fn sys) :secrets (:askdata/secrets sys) :ai (->StubAI (atom []))}))

(defn- admin [query-fn] (ask/load-user query-fn (:id (query-fn :get-user-by-username {:tenant_id 1 :username "admin"}))))

(deftest register-test-and-scan
  (let [{:keys [query-fn secrets ai] :as d} (deps)
        u (admin query-fn)
        code (str "t" (System/currentTimeMillis))
        created (ds/create! d u {:code code :name "测试库" :type "postgresql"
                                 :conn {:host "db" :database "x" :user "ro" :password "不应进 conn"} :password "pw"})]
    (testing "登记: 密码加密保存, 视图里没有密码, 管理员与建模师获得授权"
      (is (= "draft" (:status created)))
      (is (:has_password created))
      (is (nil? (get-in created [:conn :password])))
      (is (= 5432 (get-in created [:conn :port])))
      (let [blob (:secret_ciphertext (jdbc/execute-one! (:db.sql/connection (system-state))
                                                        ["SELECT secret_ciphertext FROM askdata.datasource WHERE code = ?" code]
                                                        {:builder-fn rs/as-unqualified-maps}))]
        (is (= "pw" (secrets/decrypt (:key secrets) blob (secrets/aad 1 code)))))
      (is (= #{"admin" "modeler"}
             (set (map :code (jdbc/execute! (:db.sql/connection (system-state))
                                            ["SELECT r.code FROM askdata.datasource_grant g JOIN askdata.role r ON r.id = g.role_id
                                              JOIN askdata.datasource d ON d.id = g.datasource_id WHERE d.code = ?" code]
                                            {:builder-fn rs/as-unqualified-maps})))))
      (is (some #{[:reload]} @(:calls ai))))
    (testing "校验: 编码格式、重复编码、缺少连接信息"
      (is (thrown-with-msg? clojure.lang.ExceptionInfo #"编码" (ds/create! d u {:code "Bad-Code" :name "x" :type "postgresql" :conn {}})))
      (is (= 409 (:status (ex-data (try (ds/create! d u {:code code :name "x" :type "postgresql" :conn {:host "h" :database "d" :user "u"}})
                                        (catch clojure.lang.ExceptionInfo e e))))))
      (is (re-find #"database" (ex-message (try (ds/create! d u {:code (str code "b") :name "x" :type "mysql" :conn {:host "h" :user "u"}})
                                                (catch clojure.lang.ExceptionInfo e e))))))
    (testing "修改: 密码留空不变, 编码不可改"
      (let [before (:secret_ciphertext (jdbc/execute-one! (:db.sql/connection (system-state))
                                                          ["SELECT secret_ciphertext FROM askdata.datasource WHERE code = ?" code]
                                                          {:builder-fn rs/as-unqualified-maps}))
            upd (ds/update! d u (:id created) {:name "测试库2" :conn {:port 6543} :password ""})
            after (:secret_ciphertext (jdbc/execute-one! (:db.sql/connection (system-state))
                                                         ["SELECT secret_ciphertext FROM askdata.datasource WHERE code = ?" code]
                                                         {:builder-fn rs/as-unqualified-maps}))]
        (is (= "测试库2" (:name upd)))
        (is (= 6543 (get-in upd [:conn :port])))
        (is (= "db" (get-in upd [:conn :host])))
        (is (= (seq before) (seq after)))))
    (testing "测试已保存的数据源: 按编码交给 AI Plane, 结果记入状态"
      (ds/test! d u (:id created))
      (is (some #{[:test {:code code}]} @(:calls ai)))
      (let [row (ds/get-one d (:id created))]
        (is (= "active" (:status row)))
        (is (:readonly_verified row))))
    (testing "扫描: 保存表与字段, 重复扫描替换旧结果; 首次扫描没有变化对比, 再次扫描结构相同则没有变化"
      (let [first-scan (ds/introspect! d u (:id created))]
        (is (= {:tables 2 :columns 3} (select-keys (:summary first-scan) [:tables :columns])))
        (is (nil? (:changes first-scan))))
      (is (= 0 (get-in (ds/introspect! d u (:id created)) [:summary :changes])))
      (let [tables (ds/tables d (:id created) nil)
            orders (ds/table-detail d (:id (first (filter #(= "orders" (:table_name %)) tables))))]
        (is (= ["customers" "orders"] (map :table_name tables)))
        (is (= 2 (:table_count (ds/get-one d (:id created)))))
        (is (= "public.customers.customer_id" (:fk_ref (second (:columns orders)))))
        (is (= "inferred" (get-in (second (:columns orders)) [:profile :fk_source])))
        (is (= [["orders"] ["o"]] [(map :table_name (ds/tables d (:id created) "ord")) ["o"]]))
        (ds/sample d (:id orders) 500)
        (is (= 100 (:limit (second (last @(:calls ai))))) "样例行数上限 100")))
    (testing "后台扫描: 记扫描记录; wait 时同步完成; 同一数据源同时只能有一个扫描"
      (let [s (ds/start-scan! d u (:id created) true)]
        (is (= "succeeded" (:status s)))
        (is (= 2 (get-in s [:summary :tables]))))
      (jdbc/execute! (:db.sql/connection (system-state))
                     ["INSERT INTO askdata.schema_scan (datasource_id, status) VALUES (?, 'running')" (:id created)])
      (is (= 409 (:status (ex-data (try (ds/start-scan! d u (:id created) true) (catch clojure.lang.ExceptionInfo e e))))))
      (is (= "running" (:status (first (ds/scans d (:id created) 5)))))
      (jdbc/execute! (:db.sql/connection (system-state))
                     ["UPDATE askdata.schema_scan SET status = 'failed' WHERE datasource_id = ? AND status = 'running'" (:id created)]))
    (testing "定时重新扫描: 对扫描过、可用的数据源发起后台扫描 (发起人为系统)"
      (is (some #{code} (ds/rescan-all! d)))
      (loop [n 0]
        (when (and (< n 50) (= "running" (:status (first (ds/scans d (:id created) 1)))))
          (Thread/sleep 100) (recur (inc n))))
      (let [latest (first (ds/scans d (:id created) 1))]
        (is (= "succeeded" (:status latest)))
        (is (nil? (:started_by latest)))))
    (testing "删除: 仍被数据集使用时拒绝; 否则连同扫描结果与授权一起删除"
      (let [e (try (ds/delete! d u (:id created) ["ds.orders"]) (catch clojure.lang.ExceptionInfo e e))]
        (is (= 409 (:status (ex-data e))))
        (is (re-find #"ds.orders" (ex-message e))))
      (is (= code (:code (ds/delete! d u (:id created) []))))
      (is (= 404 (:status (ex-data (try (ds/get-one d (:id created)) (catch clojure.lang.ExceptionInfo e e))))))
      (is (zero? (:n (jdbc/execute-one! (:db.sql/connection (system-state))
                                        ["SELECT count(*) AS n FROM askdata.schema_table WHERE datasource_id = ?" (:id created)]
                                        {:builder-fn rs/as-unqualified-maps})))))))


;; ---------------------------------------------------------------- 表结构变化 (纯函数)
(def old-schema [{:schema "public" :table "visit" :columns [{:name "visit_id" :data_type "integer" :is_pk true}
                                                          {:name "channel" :data_type "varchar(10)"}
                                                          {:name "note" :data_type "text"}]}
                 {:schema "public" :table "rep" :columns [{:name "rep_id" :data_type "integer" :is_pk true}]}])

(def new-schema [{:schema "public" :table "visit" :columns [{:name "visit_id" :data_type "integer" :is_pk true}
                                                          {:name "channel" :data_type "VARCHAR(40)"}
                                                          {:name "minutes" :data_type "integer"}]}
                 {:schema "public" :table "product" :columns [{:name "product_id" :data_type "integer" :is_pk true}]}])

(deftest schema-changes-and-impacts
  (let [c (ds/schema-changes old-schema new-schema)]
    (testing "新增/删除的表与字段、类型变化 (大小写不敏感); 首次扫描 (没有旧结构) 为 nil"
      (is (= [{:schema "public" :table "product"}] (:tables_added c)))
      (is (= [{:schema "public" :table "rep"}] (:tables_removed c)))
      (is (= ["minutes"] (map :column (:columns_added c))))
      (is (= ["note"] (map :column (:columns_removed c))))
      (is (= [["channel" "varchar(10)" "VARCHAR(40)"]] (map (juxt :column :before :after) (:columns_changed c))))
      (is (= 5 (ds/change-count c)))
      (is (nil? (ds/schema-changes [] new-schema)))
      (is (= 0 (ds/change-count (ds/schema-changes old-schema old-schema)))))
    (testing "受影响的语义对象: 只看这个数据源的; 数据集/维度/关系/指标各有原因"
      (let [obj (fn [kind ref d] {:kind kind :ref ref :label ref :definition d})
            objects [(obj "dataset" "ds.visit" {:datasource "crm" :source {:schema "public" :table "visit"}})
                     (obj "dataset" "ds.rep" {:datasource "crm" :source {:schema "public" :table "rep"}})
                     (obj "dataset" "ds.other" {:datasource "erp" :source {:schema "public" :table "rep"}})
                     (obj "dimension" "dim.note" {:dataset "ds.visit" :expr "note"})
                     (obj "dimension" "dim.channel" {:dataset "ds.visit" :expr "channel"})
                     (obj "dimension" "dim.visit_id" {:dataset "ds.visit" :expr "visit_id"})
                     (obj "relationship" "rel.visit__rep" {:from "ds.visit" :to "ds.rep" :on [["rep_id" "rep_id"]]})
                     (obj "metric" "metric.notes" {:measure {:dataset "ds.visit" :expr "count(distinct note)"}})
                     (obj "metric" "metric.visits" {:measure {:dataset "ds.visit" :expr "count(*)"}})]
            by (into {} (map (juxt :ref :reason)) (ds/schema-impacts "crm" c objects))]
        (is (= {"ds.rep" "表已删除"
                "dim.note" "字段 note 已删除"
                "dim.channel" "字段类型变化: varchar(10) → VARCHAR(40)"
                "rel.visit__rep" "关联的表已删除"
                "metric.notes" "度量表达式用到的字段 note 已删除"}
               by))
        (is (nil? (ds/schema-impacts "crm" nil objects)))))))
