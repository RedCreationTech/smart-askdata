(ns hongchuang.askdata.datasets-test
  "数据集关系图的纯函数 (06 §3.3): 结构检查、着色、外键猜测。"
  (:require
   [cljs.test :refer [deftest is testing]]
   [hongchuang.askdata.datasets :as d]))

(defn- ds [ref label src & {:keys [pk status table] :or {pk ["id"] status "ready"}}]
  {:ref ref :label label :status status :metric_count 1
   :definition {:ref ref :datasource src :primary_key pk :source {:kind "table" :table (or table (d/short-name ref))}}})

(defn- rel [from to on & {:keys [status] :or {status "ready"}}]
  (let [r {:from from :to to :on on :cardinality "many_to_one"}]
    {:ref (d/rel-ref r) :status status :definition r}))

(def data
  {:datasets [(ds "ds.order" "订单" "erp") (ds "ds.customer" "客户" "erp" :pk ["customer_id"])
              (ds "ds.batch" "批次" "mes" :pk []) (ds "ds.old" "旧表" "erp" :status "deprecated")]
   :dimensions [{:ref "dim.a" :status "ready" :definition {:dataset "ds.order"}}
                {:ref "dim.b" :status "deprecated" :definition {:dataset "ds.order"}}]
   :relationships [(rel "ds.order" "ds.customer" [["customer_id" "customer_id"]])
                   (rel "ds.batch" "ds.customer" [["customer_id" "customer_id"]])
                   (rel "ds.order" "ds.old" [["old_id" "id"]])
                   (rel "ds.customer" "ds.order" [["x" "code"]])]})

(deftest structure-checks
  (let [{:keys [issues nodes edges colors]} (d/graph-model data {})
        by-ref (group-by :ref issues)]
    (testing "跨数据源、连着已废弃数据集 → 错误; 关联字段不是主键、缺主键 → 提醒; 错误排在前面"
      (is (= :error (:level (first (by-ref "rel.batch__customer")))))
      (is (re-find #"跨数据源 \(mes → erp\)" (:message (first (by-ref "rel.batch__customer")))))
      (is (re-find #"已废弃的数据集 “旧表”" (:message (first (by-ref "rel.order__old")))))
      (is (re-find #"不是 “订单” 的主键" (:message (first (by-ref "rel.customer__order")))))
      (is (= :warning (:level (first (by-ref "ds.batch")))))
      (is (nil? (by-ref "rel.order__customer")))
      (is (= [:error :error :warning :warning] (map :level issues))))
    (testing "默认隐藏已废弃的数据集及连着它的关系; 节点带问题级别与维度数"
      (is (= #{"ds.order" "ds.customer" "ds.batch"} (set (map :id nodes))))
      (is (= 3 (count edges)))
      (is (= {:dims 1 :level nil :isolated false} (select-keys (first nodes) [:dims :level :isolated])))
      (is (= :warning (:level (some #(when (= "ds.batch" (:id %)) %) nodes)))))
    (testing "数据源着色: 有在用数据集的先分配, 开关已废弃时颜色不变"
      (is (= "#1F4FD8" (colors "erp")))
      (is (= colors (:colors (d/graph-model data {:show-deprecated? true})))))
    (testing "发布校验的错误挂到对应的关系 / 数据集 (维度的错误挂到它的数据集)"
      (let [{:keys [issues]} (d/graph-model data {:validation {:errors [{:ref "dim.a" :message "EXPLAIN 失败"}
                                                                         {:ref "metric.x" :message "编译失败"}]}})]
        (is (some #(= {:level :error :kind :dataset :ref "ds.order" :message "dim.a: EXPLAIN 失败"} %) issues))
        (is (some #(= :other (:kind %)) issues))))))

(deftest guess-foreign-key
  (let [customer (ds "ds.customer" "客户" "erp" :pk ["customer_id"] :table "customers")
        region (ds "ds.region" "大区" "erp" :pk ["id"] :table "regions")]
    (testing "目标主键同名优先 (不是 id 时)"
      (is (= "customer_id" (d/guess-fk ["id" "customer_id"] customer))))
    (testing "主键叫 id: <单数表名>_id → <表>_id → <ref 名>_id"
      (is (= "region_id" (d/guess-fk ["id" "regions_id" "region_id"] region)))
      (is (= "regions_id" (d/guess-fk ["id" "regions_id"] region))))
    (testing "表结构没扫描过 (不知道字段): 取第一个候选; 知道字段但都不匹配: nil"
      (is (= "region_id" (d/guess-fk nil region)))
      (is (nil? (d/guess-fk ["foo"] region))))))
