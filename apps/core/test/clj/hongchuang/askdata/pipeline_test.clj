(ns hongchuang.askdata.pipeline-test
  (:require
   [clojure.test :refer [deftest is testing]]
   [hongchuang.askdata.pipeline :as pipeline]
   [hongchuang.askdata.web.controllers.pipeline :as controller]))

(defn- graph [middle]
  {:nodes (into [{:id "s" :type "source" :config {:datasource "erp" :schema_name "public" :table "orders"}}]
                (concat middle [{:id "o" :type "output" :config {:params []}}]))
   :edges (vec (map-indexed (fn [i [a b]] {:id (str "e" i) :source a :target b})
                            (partition 2 1 (concat ["s"] (map :id middle) ["o"]))))})

(deftest public-api-pagination-controls-are-not-business-params
  (let [opts (#'controller/call-options
              {:path-params {:slug "orders"}
               :headers {"authorization" "Bearer test-token"}
               :query-params {"region" "east" "limit" "10" "offset" "20"
                              "sort_by" "order_id" "sort_order" "desc"}})]
    (is (= {"region" "east"} (:params opts)))
    (is (= 10 (:limit opts)))
    (is (= "20" (:offset opts)))
    (is (= "order_id" (:sort_by opts)))
    (is (= "desc" (:sort_order opts)))))

(deftest published-threshold-applies-after-governance
  (let [g (update (graph [{:id "d" :type "deduplicate" :config {:keys "id" :order_by "rev DESC"}}])
                  :nodes (fn [ns] (mapv #(if (= "output" (:type %))
                                         (assoc % :config {:condition "mm >= $min_mm"
                                                           :params [{:name "min_mm" :type "number" :default 0}]}) %) ns)))
        sql (:sql (pipeline/compile-graph g))]
    (is (= {:type "number" :default 0.0} (#'pipeline/param-schema {:type "number" :default "0"})))
    (is (= {:type "number"} (#'pipeline/param-schema {:type "number" :default "bad"})))
    (is (< (.indexOf sql "QUALIFY") (.indexOf sql "WHERE mm >= $min_mm")))
    (is (thrown? clojure.lang.ExceptionInfo (#'pipeline/coerce-value "integer" 1.5)))
    (is (thrown? clojure.lang.ExceptionInfo (#'pipeline/coerce-value "number" "NaN")))))

(deftest public-api-reads-decoded-post-body
  (let [opts (#'controller/call-options
              {:path-params {:slug "orders"} :request-method :post
               :parameters {:body {:params {:min_id 500} :limit 3 :offset 6
                                   :sort_by "line_id" :sort_order "asc"}}})]
    (is (= {:min_id 500} (:params opts)))
    (is (= 3 (:limit opts)))
    (is (= 6 (:offset opts)))
    (is (= "line_id" (:sort_by opts)))
    (is (= "post" (:method opts)))))

(deftest compiles-quality-derive-and-deduplicate-nodes
  (let [g (graph [{:id "q" :type "quality" :config {:condition "id IS NOT NULL AND amount >= 0"}}
                  {:id "d" :type "derive" :config {:expressions "price * quantity AS total_amount\nCAST(price AS DECIMAL(12,2)) AS unit_price\n'flag AS checked' AS flag as text"}}
                  {:id "u" :type "deduplicate" :config {:keys "id" :order_by "updated_at DESC"}}])
        out (pipeline/compile-graph g)]
    (is (= ["erp"] (:sources out)))
    (is (re-find #"WHERE id IS NOT NULL AND amount >= 0" (:sql out)))
    (is (re-find #"price \* quantity AS \"total_amount\"" (:sql out)))
    (is (clojure.string/includes? (:sql out) "'flag AS checked' AS \"flag as text\""))
    (is (clojure.string/includes? (:sql out) "CAST(price AS DECIMAL(12,2)) AS \"unit_price\""))
    (is (re-find #"row_number\(\) OVER \(PARTITION BY \"id\" ORDER BY \"updated_at\" DESC\) = 1"
                 (:sql out)))))

(deftest derive-rejects-statements-and-comments
  (testing "表达式只能是当前行的计算，不能嵌入子查询或第二条语句"
    (is (thrown? clojure.lang.ExceptionInfo
                 (pipeline/compile-graph
                  (graph [{:id "d" :type "derive"
                           :config {:expressions "amount; DROP TABLE x AS hacked"}}]))))))

(deftest compiles-saved-logical-view-as-publishable-input
  (let [g {:nodes [{:id "v" :type "logical_view"
                    :config {:sql "SELECT * FROM erp.public.orders WHERE region = $region"
                             :sources ["erp" "qms"]}}
                   {:id "o" :type "output"
                    :config {:params [{:name "region" :type "string"}]}}]
           :edges [{:id "e" :source "v" :target "o"}]}
        out (pipeline/compile-graph g)]
    (is (= ["erp" "qms"] (:sources out)))
    (is (= ["region"] (mapv :name (:params out))))
    (is (re-find #"SELECT \* FROM erp.public.orders WHERE region = \$region" (:sql out)))))
