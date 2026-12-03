(ns hongchuang.askdata.semantic.ontology-graph-test
  "指标5 加分项 5-C1: 图关系挖掘结果回写为动态本体草稿 (候选推导 + 工作区去重落库)。"
  (:require
   [clojure.test :refer [deftest is testing]]
   [hongchuang.askdata.semantic.ontology :as ontology]
   [hongchuang.askdata.semantic.workspace :as workspace]))

(def neighbors-out
  {:root {:id "4:0" :label "Batch" :name "B2026-0106"}
   :nodes [{:id "4:0" :label "Batch" :name "B2026-0106"}
           {:id "4:1" :label "Product" :name "轴承座A"}
           {:id "4:2" :label "Product" :name "密封圈B"}
           {:id "4:3" :label "ProductionLine" :name "装配一线"}]
   :edges [{:id "5:0" :source "4:0" :target "4:1" :type "PRODUCED_OF"}
           {:id "5:1" :source "4:0" :target "4:2" :type "PRODUCED_OF"}
           {:id "5:2" :source "4:0" :target "4:3" :type "ON_LINE"}]})

(def discovery {:mode "neighbors" :node_id "4:0" :depth 1 :nodes 4 :edges 3})

(defn- candidates []
  (ontology/graph-candidates "kg" discovery (:nodes neighbors-out) (:edges neighbors-out)))

(deftest graph-candidates-derive-traceable-ontology
  (let [out (candidates)
        by-ref (into {} (map (juxt :ref identity)) (:entities out))
        rel-refs (set (map :ref (:entity_relationships out)))]
    (is (= #{"entity.batch" "entity.product" "entity.production_line"} (set (keys by-ref))))
    (is (= [] (:datasets (by-ref "entity.batch"))) "图来源实体不绑定关系库数据集")
    (is (= {:datasource "kg" :node_label "ProductionLine"} (get-in by-ref ["entity.production_line" :graph])))
    (is (= "graph_mining" (get-in by-ref ["entity.product" :provenance :mode])))
    (is (= 2 (get-in by-ref ["entity.product" :provenance :node_count])))
    (is (= "kg" (get-in by-ref ["entity.product" :provenance :datasource])))
    (is (= "neighbors" (get-in by-ref ["entity.product" :provenance :discovery :mode])))
    (is (= #{"ontrel.batch__product" "ontrel.batch__production_line"} rel-refs)
        "同一对实体只有一种关系类型时沿用 from__to, 有多种时用关系类型消歧")
    (let [rel (some #(when (= "ontrel.batch__product" (:ref %)) %) (:entity_relationships out))]
      (is (= "many_to_many" (:cardinality rel)) "无向邻接不能证明基数, 保守登记为多对多")
      (is (= 2 (get-in rel [:provenance :edge_count])))
      (is (= 0.72 (get-in rel [:provenance :confidence])))
      (is (= "PRODUCED_OF" (get-in rel [:provenance :rel_type]))))
    (is (= (:count out) (+ (count (:entities out)) (count (:entity_relationships out)))))))

(deftest graph-candidates-skip-labels-that-cannot-form-a-ref
  (let [out (ontology/graph-candidates "kg" discovery
                                       [{:id "4:0" :label "批次" :name "B1"}
                                        {:id "4:1" :label "Product" :name "P1"}]
                                       [{:id "5:0" :source "4:0" :target "4:1" :type "PRODUCED_OF"}])]
    (is (= ["entity.product"] (mapv :ref (:entities out))) "中文标签不能成为合规 ref, 跳过而不是改名")
    (is (empty? (:entity_relationships out)) "端点实体不成立的边不生成关系")))

(deftest graph-relationships-disambiguate-when-a-pair-has-several-types
  (let [out (ontology/graph-candidates "kg" discovery
                                       [{:id "4:0" :label "Batch" :name "B1"}
                                        {:id "4:1" :label "Product" :name "P1"}]
                                       [{:id "5:0" :source "4:0" :target "4:1" :type "PRODUCED_OF"}
                                        {:id "5:1" :source "4:0" :target "4:1" :type "PLANNED_FOR"}])
        refs (set (map :ref (:entity_relationships out)))]
    (is (= #{"ontrel.batch__produced_of__product" "ontrel.batch__planned_for__product"} refs)
        "同一对实体之间存在多种关系类型时用关系类型消歧，避免 ref 相互覆盖")))

(deftest graph-entity-passes-shape-and-publish-gates
  (let [entity (first (:entities (candidates)))
        snap {:datasets [] :dimensions [] :relationships [] :metrics [] :terms []
              :entities [entity] :entity_relationships [] :actions []}]
    (is (empty? (workspace/shape-errors "entity" entity)) "图来源实体通过 Malli 结构校验")
    (is (empty? (filter #(= "ontology.no_source" (:code %)) (workspace/local-errors snap))))
    (is (seq (filter #(= "ontology.no_source" (:code %))
                     (workspace/local-errors (assoc-in snap [:entities 0 :graph] nil))))
        "既没有数据集也没有图来源的实体, 发布前被拦住")))

(defn- fake-store [rows]
  (let [objects (atom (vec rows))
        inserted (atom [])]
    {:query-fn (fn [q args]
                 (case q
                   :list-objects @objects
                   :list-datasources []
                   :list-terms []
                   :get-object (some #(when (= (:ref %) (:ref args)) %) @objects)
                   :insert-object! (do (swap! objects conj (select-keys args [:kind :ref :label :definition]))
                                        (swap! inserted conj (:ref args))
                                        {:id (count @inserted) :revision 1})
                   :insert-object-history! nil))
     :inserted inserted}))

(deftest writeback-from-graph-creates-drafts-once
  (let [seed [{:kind "entity" :ref "entity.product" :label "产品" :status "draft" :revision 3
               :definition {:ref "entity.product" :label "产品" :datasets ["ds.product"]}}]
        store (fake-store seed)
        deps {:query-fn (:query-fn store)}
        user {:id 7}]
    (testing "首次回写: 已存在的 entity.product 跳过, 其余写入草稿"
      (let [out (ontology/writeback-from-graph! deps user "kg" (:nodes neighbors-out) (:edges neighbors-out) discovery)]
        (is (= #{"entity.batch" "entity.production_line" "ontrel.batch__product"
                 "ontrel.batch__production_line"}
               (set (map :ref (:created out)))))
        (is (= ["entity.product"] (:skipped out)) "已存在的对象只登记为跳过, 不覆盖人工编辑过的定义")
        (is (= 2 (:entities out)))
        (is (= 2 (:relationships out)))
        (is (= 4 (count @(:inserted store))))
        (is (= #{"entity" "entity_relationship"} (set (map :kind (:created out)))))
        (is (every? #(contains? % :ref) (:created out)) "返回的每项都能定位到具体本体对象")))
    (testing "再次回写: 全部跳过, 不新增也不覆盖"
      (let [before @(:inserted store)
            out (ontology/writeback-from-graph! deps user "kg" (:nodes neighbors-out) (:edges neighbors-out) discovery)]
        (is (= 0 (:count out)))
        (is (empty? (:created out)))
        (is (= 5 (count (:skipped out))))
        (is (= before @(:inserted store)))))))
