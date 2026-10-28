(ns hongchuang.askdata.semantic.ontology-test
  (:require
   [clojure.test :refer [deftest is testing]]
   [hongchuang.askdata.semantic.ontology :as ontology]
   [hongchuang.askdata.semantic.workspace :as workspace]))

(def snapshot
  {:datasets [{:ref "ds.order" :label "订单" :datasource "erp"
               :source {:schema "public" :table "orders"} :primary_key ["id"]}
              {:ref "ds.customer" :label "客户" :datasource "crm"
               :source {:schema "public" :table "customers"} :primary_key ["id"]}]
   :dimensions [{:ref "dim.order_id" :label "订单编号" :dataset "ds.order" :expr "id"}
                {:ref "dim.customer_id" :label "客户编号" :dataset "ds.customer" :expr "id"}]
   :relationships [{:from "ds.order" :to "ds.customer" :on [["customer_id" "id"]]
                    :cardinality "many_to_one" :inferred true}]
   :metrics [] :terms [] :entities [] :entity_relationships [] :actions []})

(deftest workspace-snapshot-keeps-ontology-objects
  (let [rows [{:kind "entity" :ref "entity.order" :label "订单" :status "draft" :revision 1
               :definition {:ref "entity.order" :label "订单" :datasets ["ds.order"]}}
              {:kind "entity_relationship" :ref "ontrel.order__customer" :label "订单客户"
               :status "draft" :revision 1
               :definition {:ref "ontrel.order__customer" :label "订单客户"
                            :from "entity.order" :to "entity.customer" :cardinality "many_to_one"}}
              {:kind "action" :ref "action.query_order" :label "查询订单" :status "draft" :revision 1
               :definition {:ref "action.query_order" :label "查询订单" :entity "entity.order" :kind "query"}}]
        query-fn (fn [query _]
                   (case query
                     :list-objects rows
                     :list-datasources []
                     :list-terms []))
        out (workspace/snapshot query-fn)]
    (is (= ["entity.order"] (mapv :ref (:entities out))))
    (is (= ["ontrel.order__customer"] (mapv :ref (:entity_relationships out))))
    (is (= ["action.query_order"] (mapv :ref (:actions out))))))

(deftest suggests-traceable-cross-source-ontology
  (let [out (ontology/suggest snapshot)
        customer (some #(when (= "entity.customer" (:ref %)) %) (:entities out))
        relation (first (:entity_relationships out))]
    (is (= 3 (:count out)))
    (is (= ["dim.customer_id"] (:identity customer)))
    (is (= "crm" (get-in customer [:provenance :datasource])))
    (is (= "ontrel.order__customer" (:ref relation)))
    (is (= 0.88 (get-in relation [:provenance :confidence])))))

(deftest health-measures-coverage-and-cross-source-links
  (let [suggested (ontology/suggest snapshot)
        modeled (assoc snapshot
                       :entities (:entities suggested)
                       :entity_relationships (:entity_relationships suggested))
        out (ontology/health modeled)]
    (is (= 1.0 (get-in out [:dataset_coverage :ratio])))
    (is (= 1.0 (get-in out [:dimension_coverage :ratio])))
    (is (= ["ontrel.order__customer"] (:cross_source_relationships out)))))

(deftest evolution-is-a-reviewable-proposal
  (let [out (ontology/evolution-plan
             {:tables_added [{:table "new_asset"}]
              :tables_removed [] :columns_added [{:column "serial_no"}]
              :columns_removed [{:column "legacy_id"}] :columns_changed []}
             [{:ref "entity.asset"}])]
    (is (:requires_review out))
    (is (= "proposal" (:mode out)))
    (is (= ["entity.asset"] (:affected_refs out)))
    (is (= #{"bootstrap_entities" "extend_attributes" "deprecate_or_remap"}
           (set (map :action (:steps out)))))))
