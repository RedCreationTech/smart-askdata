(ns hongchuang.askdata.pipeline-test
  (:require
   [clojure.test :refer [deftest is testing]]
   [hongchuang.askdata.pipeline :as pipeline]))

(defn- graph [middle]
  {:nodes (into [{:id "s" :type "source" :config {:datasource "erp" :schema_name "public" :table "orders"}}]
                (concat middle [{:id "o" :type "output" :config {:params []}}]))
   :edges (vec (map-indexed (fn [i [a b]] {:id (str "e" i) :source a :target b})
                            (partition 2 1 (concat ["s"] (map :id middle) ["o"]))))})

(deftest compiles-quality-derive-and-deduplicate-nodes
  (let [g (graph [{:id "q" :type "quality" :config {:condition "id IS NOT NULL AND amount >= 0"}}
                  {:id "d" :type "derive" :config {:expressions "price * quantity AS total_amount"}}
                  {:id "u" :type "deduplicate" :config {:keys "id" :order_by "updated_at DESC"}}])
        out (pipeline/compile-graph g)]
    (is (= ["erp"] (:sources out)))
    (is (re-find #"WHERE id IS NOT NULL AND amount >= 0" (:sql out)))
    (is (re-find #"price \* quantity AS \"total_amount\"" (:sql out)))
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
