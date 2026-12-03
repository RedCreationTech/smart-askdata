(ns hongchuang.askdata.semantic.graph-test
  (:require
   [clojure.test :refer [deftest is testing]]
   [hongchuang.askdata.fixtures :as fx]
   [hongchuang.askdata.semantic.graph :as graph]))

(defn- snap [] (dissoc @fx/demo :security))
(defn- ids [v] (set (map :id (:nodes v))))
(defn- rels [v from] (set (for [e (:edges v) :when (= from (:source e))] [(:rel e) (:target e)])))

(deftest absent-focus-has-no-business-relationships
  (is (= {:focus "entity.unpublished" :nodes [] :edges []}
         (graph/view (graph/build (snap)) {:focus "entity.unpublished"}))))

(deftest build-covers-all-semantic-objects
  (let [s (snap)
        g (graph/build s)
        counts (frequencies (map :kind (:nodes g)))]
    (is (= (count (:metrics s)) (counts "metric")))
    (is (= (count (:dimensions s)) (counts "dimension")))
    (is (= (count (:datasets s)) (counts "dataset")))
    (is (= (count (:terms s)) (counts "term")))
    (is (empty? (:dangling g)) "Demo 模型没有悬空的边")))

(deftest overview-hides-terms-and-analysis-edges
  (let [v (graph/view (graph/build (snap)) {})]
    (is (not-any? #(= "term" (:kind %)) (:nodes v)))
    (is (not-any? :analysis (:edges v)))
    (is (contains? (rels v "dim.region") ["属于" "ds.region"]))
    (is (contains? (rels v "ds.sales_line") ["关联" "ds.sales_order"]))
    (testing "terms=true 时保留同义词节点"
      (is (some #(= "term" (:kind %)) (:nodes (graph/view (graph/build (snap)) {:terms? true})))))))

(deftest focus-on-metric
  (let [v (graph/view (graph/build (snap)) {:focus "metric.sales_revenue" :depth 1})
        out (rels v "metric.sales_revenue")]
    (is (= "metric.sales_revenue" (:focus v)))
    (is (contains? out ["计算自" "ds.sales_line"]))
    (is (contains? out ["按时间" "dim.order_date"]))
    (is (contains? out ["口径过滤" "dim.order_status"]))
    (is (contains? out ["可按…分析" "dim.region"]) "从销售明细可达大区")
    (is (not (contains? out ["可按…分析" "dim.batch_status"])) "不可达的生产维度不在其中")
    (is (contains? (rels v "term:营收") ["同义" "metric.sales_revenue"]))
    (is (contains? (rels v "metric.gross_margin") ["分母" "metric.sales_revenue"]) "反向: 谁引用了它")
    (is (contains? (rels v "term:业绩") ["歧义" "metric.sales_revenue"]))))

(deftest analysis-respects-whitelist-and-ratio-bases
  (let [g (graph/build (snap))
        dims #(set (for [e (:edges g) :when (and (:analysis e) (= % (:source e)))] (:target e)))]
    (is (= #{"dim.region" "dim.product_category"} (dims "metric.target_attainment")) "白名单优先")
    (is (contains? (dims "metric.return_rate") "dim.region"))
    (is (contains? (dims "metric.return_amount") "dim.return_reason"))
    (is (not (contains? (dims "metric.return_rate") "dim.return_reason"))
        "比率指标只保留分子分母数据集都可达的维度 (销售明细到不了退货原因)")))

(deftest cycles-and-dangling-are-safe
  (let [s (-> (snap)
              (update :metrics conj {:ref "metric.a" :label "A" :type "derived" :expr "{metric.b} + 1"}
                      {:ref "metric.b" :label "B" :type "derived" :expr "{metric.a} * 2"})
              (update :terms conj {:text "幽灵" :kind "synonym" :target "metric.ghost"}))
        g (graph/build s)
        h (graph/health g)]
    (is (= [{:source "term:幽灵" :target "metric.ghost" :rel "同义"}] (:dangling_terms h)))
    (is (some #(= "metric.a" (:id %)) (:metrics_without_synonyms h)))
    (is (contains? (ids (graph/view g {:focus "metric.a" :depth 2})) "metric.b"))))
