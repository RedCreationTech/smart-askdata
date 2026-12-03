(ns hongchuang.askdata.lineage-test
  (:require [clojure.test :refer [deftest is]]
            [hongchuang.askdata.lineage :as lineage]
            [hongchuang.askdata.pipeline :as pipe]))

(deftest ambiguous-tables-and-private-documents
  (let [t {:id 1 :datasource "src" :schema_name "public" :table_name "orders"}
        same (assoc t :id 2 :schema_name "archive")
        g {:nodes [{:id "s" :type "source" :config {:datasource "src" :table "orders"}}
                   {:id "o" :type "output"}] :edges [{:source "s" :target "o"}]}
        data {:tables [same t] :pipelines [{:id 7 :code "orders" :graph g}]}
        scoped (assoc-in data [:pipelines 0 :refs] [{:datasource "src" :schema_name "archive" :table "orders"}])]
    (is (empty? (:upstream (lineage/detail data "pipeline" 7))))
    (is (= [(lineage/table-key t)]
           (mapv :id (:upstream (lineage/detail
                                 (update data :tables #(mapv (fn [r] (assoc r :default_schema "public")) %))
                                 "pipeline" 7)))))
    (is (= [(lineage/table-key same)] (mapv :id (:upstream (lineage/detail scoped "pipeline" 7)))))
    (is (= (lineage/table-key t) (lineage/table-key (assoc t :id 11))))
    (is (thrown? clojure.lang.ExceptionInfo (lineage/detail data "document" 1)))))

(deftest replay-uses-same-predicates-and-upstream-parameters
  (let [g {:nodes [{:id "s" :type "source" :config {:datasource "src" :table "orders"}}
                   {:id "q" :type "quality" :config {:condition "val IS NOT NULL"}}
                   {:id "d" :type "deduplicate" :config {:keys "batch" :order_by "seq DESC"}}
                   {:id "f" :type "filter" :config {:condition "val >= $min_val"}}
                   {:id "o" :type "output" :config {:params [{:name "min_val" :type "number"}]}}]
           :edges (mapv #(zipmap [:source :target] %) [["s" "q"] ["q" "d"] ["d" "f"] ["f" "o"]])}
        d (pipe/compile-graph g "d")]
    (is (empty? (:params d)))
    (is (re-find #"CASE WHEN row_number\(\) OVER \(PARTITION BY .+ORDER BY .+ DESC\) = 1" (:sql d)))
    (is (re-find #"WHERE val IS NOT NULL" (:sql d)))
    (is (= ["min_val"] (mapv :name (:params (pipe/compile-graph g "f")))))
    (is (thrown? clojure.lang.ExceptionInfo (pipe/compile-graph g "unknown")))))
