(ns hongchuang.askdata.semantic.workspace-test
  (:require
   [clojure.test :refer [deftest is testing]]
   [hongchuang.askdata.fixtures :as fx]
   [hongchuang.askdata.semantic.workspace :as ws]))

(defn- snap [] (dissoc @fx/demo :security))

(defn- update-metric [s ref f & args]
  (update s :metrics (fn [ms] (mapv #(if (= ref (:ref %)) (apply f % args) %) ms))))

(deftest demo-snapshot-has-no-local-errors
  (is (= [] (ws/local-errors (snap)))))

(deftest reference-errors
  (testing "口径过滤、时间维度、比率分子分母引用不存在的对象"
    (let [s (-> (snap)
                (update-metric "metric.sales_revenue" assoc :filters [{:ref "dim.nope" :op "in" :values ["x"]}])
                (update-metric "metric.sales_qty" assoc :time_dimension "dim.region")
                (update-metric "metric.return_rate" assoc :numerator "metric.nope"))
          errs (group-by :ref (ws/local-errors s))]
      (is (= "model.unknown_ref" (:code (first (errs "metric.sales_revenue")))))
      (is (re-find #"不是时间维度" (:message (first (errs "metric.sales_qty")))))
      (is (= "model.unknown_ref" (:code (first (errs "metric.return_rate"))))))))

(deftest cycle-detected
  (let [s (update-metric (snap) "metric.sales_revenue" assoc :type "ratio"
                         :numerator "metric.gross_margin" :denominator "metric.sales_qty")]
    (is (some #(= "model.cycle" (:code %)) (ws/local-errors s)))))

(deftest cross-datasource-relationship
  (let [s (update (snap) :relationships conj {:from "ds.deviation" :to "ds.customer" :on [["batch_no" "customer_id"]]
                                              :cardinality "many_to_one"})]
    (is (= [{:ref "rel.deviation__customer" :code "model.cross_datasource"
             :message "关系跨数据源 (mes → erp), 无法在一条 SQL 里关联"}]
           (ws/local-errors s)))))

(deftest term-target-checked
  (let [s (update (snap) :terms conj {:text "幽灵" :kind "synonym" :target "metric.ghost"})]
    (is (some #(= "term:幽灵" (:ref %)) (ws/local-errors s)))))

(deftest diff-reports-added-changed-removed
  (let [old (snap)
        new (-> old
                (update-metric "metric.sales_qty" assoc :definition_text "改过的口径")
                (update :metrics conj {:ref "metric.x" :label "新指标" :type "simple"})
                (update :metrics (fn [ms] (vec (remove #(= "metric.order_count" (:ref %)) ms))))
                (update :terms conj {:text "营业额" :kind "synonym" :target "metric.sales_revenue"}))
        d (ws/diff old new)]
    (is (= #{"metric.x" "term:营业额"} (set (map :ref (:added d)))))
    (is (= ["metric.sales_qty"] (map :ref (:changed d))))
    (is (= ["metric.order_count"] (map :ref (:removed d))))
    (is (= {:added [] :removed [] :changed []} (ws/diff old old)))))

(deftest relationships-compared-by-endpoints
  (testing "关系在工作区里带 ref, 发布快照里可能没有; 比较时按 from/to 对齐"
    (let [old (snap)
          new (update old :relationships (fn [rs] (mapv #(assoc % :ref (ws/rel-ref %)) rs)))]
      (is (empty? (:changed (ws/diff old new)))))))

(deftest shape-validation
  (is (empty? (ws/shape-errors "metric" {:ref "metric.a" :label "A" :type "simple"
                                         :measure {:dataset "ds.x" :agg "sum" :expr "amt"}})))
  (is (= "object.ref" (:code (first (ws/shape-errors "metric" {:ref "dim.a" :label "A" :type "simple"})))))
  (is (= "object.schema" (:code (first (ws/shape-errors "metric" {:ref "metric.a" :label "A" :type "magic"}))))))

(deftest executable-ontology-action-shape
  (is (empty? (ws/shape-errors "action" {:ref "action.query_order" :label "查询订单"
                                          :entity "entity.order" :kind "query"
                                          :pipeline_id 12 :params {:region "华东"}}))))

(deftest used-by-finds-dependents
  (let [u (ws/used-by (snap) "metric.sales_revenue")]
    (is (= #{"metric.avg_order_value" "metric.gross_margin" "metric.return_rate" "metric.target_attainment"}
           (set (map :ref (:metrics u)))))
    (is (some #{"营收"} (:terms u)))))

(deftest field-level-diff
  (testing "嵌套 map 逐层展开, 数组整体比较, 新增/删除的键也列出"
    (is (= [{:path "filters" :before [{:ref "dim.a"}] :after []}
            {:path "label" :before "旧" :after "新"}
            {:path "measure.expr" :before "amount" :after "amount - tax"}
            {:path "owner" :before nil :after "lisi"}]
           (ws/field-diff {:label "旧" :measure {:agg "sum" :expr "amount"} :filters [{:ref "dim.a"}]}
                          {:label "新" :measure {:agg "sum" :expr "amount - tax"} :filters [] :owner "lisi"}))))
  (testing "版本对比: 修改的对象带字段差异, 新增/删除的带定义"
    (let [old (snap)
          new (-> old
                  (update-metric "metric.sales_qty" assoc :definition_text "改过的口径")
                  (update :metrics conj {:ref "metric.x" :label "新指标" :type "simple"})
                  (update :metrics (fn [ms] (vec (remove #(= "metric.order_count" (:ref %)) ms)))))
          {:keys [added removed changed]} (ws/diff-detail old new)]
      (is (= [{:path "definition_text" :after "改过的口径"}]
             (map #(select-keys % [:path :after]) (:fields (first (filter #(= "metric.sales_qty" (:ref %)) changed))))))
      (is (= "新指标" (get-in (first added) [:definition :label])))
      (is (= "metric.order_count" (get-in (first removed) [:definition :ref]))))))
