(ns hongchuang.askdata.model.form-test
  (:require
   [cljs.test :refer [deftest is testing]]
   [hongchuang.askdata.model.form :as form]))

(def revenue
  {:ref "metric.sales_revenue" :label "销售收入" :type "simple"
   :measure {:dataset "ds.sales_line" :agg "sum" :expr "amount_excl_tax"}
   :filters [{:ref "dim.order_status" :op "in" :values ["completed"]}]
   :time_dimension "dim.order_date" :additivity "additive"
   :format {:unit "元" :scale "auto" :decimals 2} :owner "财务部" :tags ["销售"]
   :definition_text "已完成订单的不含税销售金额"})

(def refs ["metric.sales_revenue" "metric.return_amount" "metric.order_count"])

(deftest definition-roundtrip
  (testing "已有定义原样往返, 编辑器不会制造无意义的变更"
    (is (= revenue (form/->definition revenue)))
    (is (not (form/dirty? revenue revenue))))
  (testing "表单中的字符串形式被规范化"
    (let [d (form/->definition (assoc revenue :tags "销售, 财务口径，核心" :owner "  " :definition_text ""
                                      :format {:unit "元" :decimals "1" :scale ""}
                                      :filters [{:ref "dim.region" :op "in" :values "华东大区, 华南大区"}
                                                {:ref "" :op "in" :values []}
                                                {:ref "dim.order_status" :op "not_null" :values ["x"]}]))]
      (is (= ["销售" "财务口径" "核心"] (:tags d)))
      (is (not (contains? d :owner)))
      (is (not (contains? d :definition_text)))
      (is (= {:unit "元" :decimals 1} (:format d)))
      (is (= [{:ref "dim.region" :op "in" :values ["华东大区" "华南大区"]}
              {:ref "dim.order_status" :op "not_null"}]
             (:filters d))))))

(deftest type-switch-keeps-common-fields
  (let [r (form/switch-type revenue "ratio")
        d (form/->definition r)]
    (is (= "ratio" (:type d)))
    (is (= "销售收入" (:label d)))
    (is (= "non_additive" (:additivity d)) "比率默认不可加")
    (is (not (contains? d :measure)))
    (is (not (contains? d :filters)))
    (testing "切回原子指标时恢复默认度量字段"
      (let [back (form/switch-type r "simple")]
        (is (= {:dataset "" :agg "sum" :expr ""} (:measure back)))))
    (testing "派生指标只保留表达式"
      (is (= #{:ref :label :type :expr :additivity :format :owner :tags :definition_text}
             (set (keys (form/->definition (assoc (form/switch-type revenue "derived") :expr "{metric.sales_revenue}")))))))))

(deftest local-validation
  (is (empty? (form/local-errors revenue refs)))
  (is (contains? (form/local-errors (assoc revenue :ref "metric.Sales") refs) :ref))
  (is (contains? (form/local-errors (assoc revenue :ref "dim.sales") refs) :ref))
  (is (contains? (form/local-errors (assoc revenue :label " ") refs) :label))
  (is (contains? (form/local-errors (assoc-in revenue [:measure :dataset] "") refs) :dataset))
  (is (contains? (form/local-errors (assoc-in revenue [:filters 0 :values] []) refs) :filters))
  (let [net {:ref "metric.net_revenue" :label "净收入" :type "derived" :expr "{metric.sales_revenue} - {metric.return_amount}"}]
    (is (empty? (form/local-errors net refs)))
    (is (re-find #"metric.ghost" (:expr (form/local-errors (assoc net :expr "{metric.ghost} * 2") refs))))
    (is (= "不能引用自身" (:expr (form/local-errors (assoc net :expr "{metric.net_revenue} + 1") refs))))
    (is (contains? (form/local-errors (assoc net :expr "1 + 2") refs) :expr))
    (is (contains? (form/local-errors (assoc net :expr "{metric.sales_revenue}; select 1") refs) :expr)))
  (let [ratio {:ref "metric.aov" :label "单均" :type "ratio" :numerator "metric.sales_revenue" :denominator ""}]
    (is (contains? (form/local-errors ratio refs) :denominator))
    (is (= "不能引用自身" (:numerator (form/local-errors (assoc ratio :denominator "metric.aov") refs))))))

(deftest derived-refs-are-distinct
  (is (= ["metric.a" "metric.b"] (form/derived-refs "({metric.a} - {metric.b}) / {metric.a}"))))

(deftest list-grouping-and-search
  (let [items [{:ref "metric.b" :label "毛利" :tags ["财务口径"]}
               {:ref "metric.a" :label "销售收入" :tags ["销售"]}
               {:ref "metric.c" :label "订单数" :tags ["销售"]}
               {:ref "metric.d" :label "未分类"}]
        g (form/grouped items)]
    (is (= ["销售" "财务口径" "其他"] (map first g)) "大组在前, 其他 最后")
    (is (= ["订单数" "销售收入"] (map :label (second (first g)))))
    (is (form/matches? "营收" (second items) ["营收" "销售额"]) "同义词可搜索")
    (is (form/matches? "SALES" {:ref "metric.sales_qty" :label "销售数量"} nil))
    (is (not (form/matches? "毛利" (second items) nil)))))

(deftest preview-dimension-candidates
  (let [meta {:dimensions [{:ref "dim.region" :dataset "ds.region"} {:ref "dim.line" :dataset "ds.line"}
                           {:ref "dim.order_date" :dataset "ds.sales_order"}]
              :reachable {:ds.sales_line ["ds.sales_line" "ds.sales_order" "ds.region"]}}]
    (is (= ["dim.region" "dim.order_date"] (map :ref (form/preview-dimensions revenue meta))))
    (is (= ["dim.region"] (map :ref (form/preview-dimensions (assoc revenue :allowed_dimensions ["dim.region"]) meta))))
    (is (= 3 (count (form/preview-dimensions {:type "derived"} meta))))))

(deftest preview-result-gets-metric-format
  (let [r (form/with-formats {:columns [{:ref "dim.region" :name "region"} {:ref "metric.x" :name "x"}]} {:ref "metric.x" :format {:unit "%"}})]
    (is (nil? (:format (first (:columns r)))))
    (is (= {:unit "%"} (:format (second (:columns r)))))))

(deftest release-summary
  (is (= "新增 2 · 修改 1" (form/release-diff-summary {:added [1 2] :changed [3] :removed []})))
  (is (= "" (form/release-diff-summary {}))))
