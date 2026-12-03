(ns hongchuang.askdata.semantic.ontology
  "动态业务本体：由语义数据集生成可编辑草稿，并提供覆盖率、血缘与结构变更演进建议。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.semantic.workspace :as ws]))

(defn- short-name [ref]
  (last (str/split (str ref) #"\." 2)))

(defn- entity-ref [dataset-ref]
  (str "entity." (short-name dataset-ref)))

(defn- relationship-ref [from to]
  (str "ontrel." (short-name from) "__" (short-name to)))

(defn suggest
  "从当前工作区的 dataset/dimension/relationship 推导本体候选。结果带物理血缘、规则和置信度；
  已存在的本体对象不会重复建议。"
  [snap]
  (let [dims-by-dataset (group-by :dataset (:dimensions snap))
        existing-entities (set (map :ref (:entities snap)))
        existing-relations (set (map :ref (:entity_relationships snap)))
        entities
        (for [dataset (:datasets snap)
              :let [ref (entity-ref (:ref dataset))
                    dims (get dims-by-dataset (:ref dataset) [])
                    primary-key (set (:primary_key dataset))
                    identity (vec (for [d dims :when (primary-key (:expr d))] (:ref d)))]
              :when (not (existing-entities ref))]
          {:ref ref
           :label (:label dataset)
           :datasets [(:ref dataset)]
           :identity identity
           :attributes (vec (map :ref dims))
           :description (str "由数据集“" (:label dataset) "”生成的业务实体")
           :provenance {:mode "schema_inference"
                        :datasource (:datasource dataset)
                        :schema (get-in dataset [:source :schema])
                        :table (get-in dataset [:source :table])
                        :rule "dataset+primary_key+dimensions"
                        :confidence (if (seq identity) 0.96 0.78)}})
        all-entity-refs (into existing-entities (map :ref entities))
        relationships
        (for [relationship (:relationships snap)
              :let [from (entity-ref (:from relationship))
                    to (entity-ref (:to relationship))
                    ref (relationship-ref from to)]
              :when (and (all-entity-refs from) (all-entity-refs to)
                         (not (existing-relations ref)))]
          {:ref ref
           :label (or (:label relationship)
                      (str (short-name from) " → " (short-name to)))
           :from from
           :to to
           :cardinality (or (:cardinality relationship) "many_to_one")
           :via (ws/rel-ref relationship)
           :provenance {:mode (if (:inferred relationship) "foreign_key_inference" "semantic_relation")
                        :join_on (:on relationship)
                        :confidence (if (:inferred relationship) 0.88 1.0)}})]
    {:entities (vec entities)
     :entity_relationships (vec relationships)
     :actions []
     :count (+ (count entities) (count relationships))}))

(defn health
  "本体完整度与跨源关联概览，用于验收动态本体不是一张静态展示图。"
  [snap]
  (let [covered-datasets (set (mapcat :datasets (:entities snap)))
        covered-dimensions (set (mapcat #(concat (:identity %) (:attributes %)) (:entities snap)))
        datasets (set (map :ref (:datasets snap)))
        dimensions (set (map :ref (:dimensions snap)))
        by-dataset (into {} (map (juxt :ref identity)) (:datasets snap))
        entity-by-ref (into {} (map (juxt :ref identity)) (:entities snap))
        source-of (fn [entity-ref]
                    (set (keep #(get-in by-dataset [% :datasource])
                               (:datasets (entity-by-ref entity-ref)))))
        cross-source (vec (for [r (:entity_relationships snap)
                                :let [a (source-of (:from r)) b (source-of (:to r))]
                                :when (and (seq a) (seq b) (not= a b))]
                            (:ref r)))]
    {:entities (count (:entities snap))
     :relationships (count (:entity_relationships snap))
     :actions (count (:actions snap))
     :dataset_coverage {:covered (count covered-datasets)
                        :total (count datasets)
                        :ratio (if (seq datasets) (/ (double (count covered-datasets)) (count datasets)) 1.0)
                        :missing (vec (sort (remove covered-datasets datasets)))}
     :dimension_coverage {:covered (count covered-dimensions)
                          :total (count dimensions)
                          :ratio (if (seq dimensions) (/ (double (count covered-dimensions)) (count dimensions)) 1.0)
                          :missing (vec (sort (remove covered-dimensions dimensions)))}
     :cross_source_relationships cross-source}))

(defn evolution-plan
  "把数据源扫描变化转换成可审批的本体演进建议，不直接修改已发布版本。"
  [changes impacts]
  (let [affected (set (map :ref impacts))]
    {:mode "proposal"
     :requires_review (boolean (or (seq affected)
                                   (seq (:tables_removed changes))
                                   (seq (:columns_removed changes))
                                   (seq (:columns_changed changes))))
     :affected_refs (vec (sort affected))
     :steps (vec (concat
                  (when (seq (:tables_added changes))
                    [{:action "bootstrap_entities" :count (count (:tables_added changes))
                      :message "为新增表生成实体候选"}])
                  (when (seq (:columns_added changes))
                    [{:action "extend_attributes" :count (count (:columns_added changes))
                      :message "把新增字段加入实体属性候选"}])
                  (when (or (seq (:tables_removed changes)) (seq (:columns_removed changes)))
                    [{:action "deprecate_or_remap" :count (+ (count (:tables_removed changes))
                                                             (count (:columns_removed changes)))
                      :message "下线或重映射受影响的实体、属性和关系"}])
                  (when (seq (:columns_changed changes))
                    [{:action "review_type_change" :count (count (:columns_changed changes))
                      :message "复核字段类型变化对身份键和动作的影响"}])))}))

(defn- slug
  "Neo4j 标签/关系类型 → 本体 ref 后缀：PascalCase 拆词转 snake_case，只保留 ASCII。
  中文标签或以数字开头都无法成为合规 ref，返回 nil 由调用方跳过（不静默改名）。"
  [s]
  (when-let [raw (some-> s str not-empty)]
    (let [cleaned (-> (str/join "_" (str/split raw #"(?<=[a-z0-9])(?=[A-Z])"))
                      str/lower-case
                      (str/replace #"[^a-z0-9_]+" "_")
                      (str/replace #"_+" "_")
                      (str/replace #"^_+|_+$" ""))]
      (when (re-matches #"[a-z][a-z0-9_]{0,40}" cleaned) cleaned))))

(defn- truncate [s n]
  (let [s (str s)]
    (if (> (count s) n) (subs s 0 n) s)))

(defn graph-candidates
  "图关系挖掘结果 → 本体候选（指标5 加分项 5-C1）。
  节点标签成为实体，关系类型成为实体关系；物理来源记在 :graph（数据源编码 + 标签），
  provenance 记录发现方式、样本与置信度。基数一律登记为 many_to_many：
  一次邻接展开不足以证明唯一性，宁可低报也不伪装成已验证的约束。"
  [datasource discovery nodes edges]
  (let [nodes (filterv (comp some? :id) (or nodes []))
        label-of (into {} (map (juxt :id :label)) nodes)
        base-prov {:mode "graph_mining" :datasource (str datasource) :discovery discovery}
        entities (for [[label members] (group-by :label nodes)
                       :let [suffix (slug label)]
                       :when suffix]
                   {:ref (str "entity." suffix)
                    :label (truncate label 60)
                    :datasets []
                    :graph {:datasource (str datasource) :node_label (truncate label 120)}
                    :description (truncate (str "图挖掘发现的实体：Neo4j 标签 " label
                                                "（本次结果 " (count members) " 个节点）") 300)
                    :provenance (assoc base-prov
                                       :rule "node_label"
                                       :node_count (count members)
                                       :samples (vec (take 3 (distinct (map :name members))))
                                       :confidence 0.80)})
        entity-refs (set (map :ref entities))
        triples (group-by (fn [e] [(label-of (:source e)) (:type e) (label-of (:target e))])
                          (filterv (comp some? :type) (or edges [])))
        pair-counts (->> (keys triples)
                         (map (fn [[from-label _ to-label]] [from-label to-label]))
                         frequencies)
        relationships (for [[[from-label rel-type to-label] es] triples
                           :let [fs (slug from-label)
                                 ts (slug to-label)
                                 rs (slug rel-type)
                                 multi? (> (pair-counts [from-label to-label] 0) 1)
                                 ref (when (and fs ts rs)
                                       (str "ontrel." fs "__" (when multi? (str rs "__")) ts))]
                           :when (and ref (entity-refs (str "entity." fs)) (entity-refs (str "entity." ts)))]
                       {:ref ref
                        :label (truncate (str from-label " " rel-type " " to-label) 60)
                        :from (str "entity." fs)
                        :to (str "entity." ts)
                        :cardinality "many_to_many"
                        :via nil
                        :provenance (assoc base-prov
                                           :rule "relationship_type"
                                           :rel_type (truncate rel-type 120)
                                           :edge_count (count es)
                                           :samples (vec (take 3 (distinct (map :id es))))
                                           :confidence 0.72)})]
    {:entities (vec entities)
     :entity_relationships (vec relationships)
     :count (+ (count entities) (count relationships))}))

(defn writeback-from-graph!
  "把一次图挖掘的结果登记为本体草稿：已存在的对象跳过（重复点击幂等），
  不覆盖人工编辑过的定义；仍要走校验、发布、回滚才影响问数与图谱。"
  [{:keys [query-fn]} user datasource nodes edges discovery]
  (let [snap (ws/snapshot query-fn)
        existing (into (set (map :ref (:entities snap))) (map :ref (:entity_relationships snap)))
        cands (graph-candidates datasource discovery nodes edges)
        all (concat (map #(assoc % :kind "entity") (:entities cands))
                    (map #(assoc % :kind "entity_relationship") (:entity_relationships cands)))
        grouped (group-by #(if (existing (:ref %)) :existing :fresh) all)
        created (keep (fn [c]
                        (try
                          (-> (ws/create-object! query-fn (:id user) (:kind c) (dissoc c :kind))
                              (assoc :kind (:kind c) :ref (:ref c) :label (:label c)))
                          (catch Exception e
                            (when-not (= "object.conflict" (:code (ex-data e))) (throw e))
                            {:kind (:kind c) :ref (:ref c) :label (:label c) :conflict true})))
                      (:fresh grouped))
        skipped (mapv :ref (:existing grouped))
        conflicts (mapv :ref (filter :conflict created))
        written (remove :conflict created)]
    {:created (vec (map #(dissoc % :conflict) written))
     :skipped (vec (concat skipped conflicts))
     :count (count written)
     :entities (count (filter #(= "entity" (:kind %)) written))
     :relationships (count (filter #(= "entity_relationship" (:kind %)) written))
     :candidates (count all)}))

(defn bootstrap!
  "生成缺失本体对象并写入工作区草稿，仍需走校验、发布、回滚流程。"
  [{:keys [query-fn]} user]
  (let [snap (ws/snapshot query-fn)
        candidates (suggest snap)
        create! (fn [kind definition]
                  (ws/create-object! query-fn (:id user) kind definition))
        created (vec (concat
                      (for [e (:entities candidates)]
                        (assoc (create! "entity" e) :kind "entity" :label (:label e)))
                      (for [r (:entity_relationships candidates)]
                        (assoc (create! "entity_relationship" r)
                               :kind "entity_relationship" :label (:label r)))))]
    {:created created :count (count created)}))
