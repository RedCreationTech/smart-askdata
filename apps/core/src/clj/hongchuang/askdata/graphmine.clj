(ns hongchuang.askdata.graphmine
  "图关系挖掘 (智治引擎 M5, 指标5)。

  按当前用户的数据源授权选择 Neo4j 数据源, 提供图概览、实体检索、邻居展开、
  最短路径、社区发现与只读 Cypher; 实际图算法在 AI Plane 执行。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.ai.client :as ai]
   [hongchuang.askdata.ask :as ask]
   [hongchuang.askdata.semantic.workspace :as ws]
   [hongchuang.askdata.semantic.ontology :as ont]
   [jsonista.core :as json]))

(def tenant-id 1)

(defn- fail [status code message]
  (throw (ex-info message {:status status :code code})))

(defn- ->json [x] (json/write-value-as-string x))

(defn- clamp [x lo hi default]
  (let [n (try (long (or x default)) (catch Exception _ default))]
    (max lo (min hi n))))

(defn- audit! [query-fn user action code detail]
  (query-fn :audit! {:tenant_id tenant-id :actor_id (:id user) :action action :object_type "datasource"
                     :object_id (str code) :detail (->json detail) :trace_id nil}))

(defn- allowed-sources [query-fn user]
  (let [grants (:datasource-grants (ask/load-policies query-fn tenant-id))]
    (set (mapcat #(get grants %) (:roles user)))))

(defn- datasource-index [query-fn]
  (into {} (map (juxt :code identity)) (query-fn :list-datasource-cards {:tenant_id tenant-id})))

(defn- conn-map [d]
  (try (json/read-value (:conn d) json/keyword-keys-object-mapper)
       (catch Exception _ {})))

(defn- check-source! [query-fn user code]
  (when (str/blank? (str code))
    (fail 422 "graph.datasource_required" "请选择 Neo4j 数据源"))
  (let [d (get (datasource-index query-fn) code)]
    (when-not d (fail 422 "graph.datasource_unknown" (str "数据源不存在: " code)))
    (when (= "disabled" (:status d)) (fail 422 "graph.datasource_disabled" (str "数据源已停用: " code)))
    (when-not (= "neo4j" (:type d))
      (fail 422 "graph.not_neo4j" (str "数据源 " code " 不是 Neo4j 图数据库")))
    (when-not (contains? (allowed-sources query-fn user) code)
      (fail 403 "graph.datasource_forbidden" (str "没有数据源 " code " 的访问权限")))
    code))

(defn list-datasources [{:keys [query-fn]} user]
  (let [allowed (allowed-sources query-fn user)]
    (->> (query-fn :list-datasource-cards {:tenant_id tenant-id})
         (filter #(and (= "neo4j" (:type %)) (= "active" (:status %)) (contains? allowed (:code %))))
         (map (fn [d]
                (let [c (conn-map d)]
                  {:code (:code d) :name (:name d)
                   :uri (or (:uri c) (str "bolt://" (:host c "localhost") ":" (:port c 7687)))
                   :last_checked_at (:last_checked_at d)})))
         vec)))

(defn overview [{:keys [query-fn ai]} user {:keys [datasource]}]
  (check-source! query-fn user datasource)
  {:datasource datasource :overview (ai/graph-overview! ai {:datasource datasource})})

(defn search [{:keys [query-fn ai]} user {:keys [datasource label keyword limit]}]
  (check-source! query-fn user datasource)
  (let [out (ai/graph-search! ai {:datasource datasource :label (or label "") :keyword (or keyword "")
                                  :limit (clamp limit 1 200 20)})]
    (audit! query-fn user "graph.search" datasource {:label label :keyword keyword :count (count (:items out))})
    out))

(defn neighbors [{:keys [query-fn ai]} user {:keys [datasource node_id depth limit rel_type]}]
  (when (str/blank? (str node_id)) (fail 422 "graph.node_required" "请选择要展开的节点"))
  (check-source! query-fn user datasource)
  (let [out (ai/graph-neighbors! ai {:datasource datasource :node_id node_id :rel_type (or rel_type "")
                                     :depth (clamp depth 1 3 1) :limit (clamp limit 1 2000 300)})]
    (audit! query-fn user "graph.neighbors" datasource
            {:node_id node_id :depth depth :nodes (count (:nodes out)) :edges (count (:edges out))})
    out))

(defn shortest-path [{:keys [query-fn ai]} user {:keys [datasource from_id to_id max_depth]}]
  (when (or (str/blank? (str from_id)) (str/blank? (str to_id)))
    (fail 422 "graph.path_endpoints_required" "请选择起点和终点"))
  (when (= from_id to_id) (fail 422 "graph.path_same_node" "起点和终点不能是同一个节点"))
  (check-source! query-fn user datasource)
  (let [out (ai/graph-path! ai {:datasource datasource :from_id from_id :to_id to_id
                                :max_depth (clamp max_depth 1 10 10)})]
    (audit! query-fn user "graph.shortest_path" datasource
            {:from_id from_id :to_id to_id :found (:found out) :length (:length out)})
    out))

(defn all-paths [{:keys [query-fn ai]} user {:keys [datasource from_id to_id max_depth max_paths]}]
  "全部简单路径枚举: 深度与条数都有上限, 触顶时由后端标记 truncated, 前端如实披露。"
  (when (or (str/blank? (str from_id)) (str/blank? (str to_id)))
    (fail 422 "graph.path_endpoints_required" "请选择起点和终点"))
  (when (= from_id to_id) (fail 422 "graph.path_same_node" "起点和终点不能是同一个节点"))
  (check-source! query-fn user datasource)
  (let [out (ai/graph-all-paths! ai {:datasource datasource :from_id from_id :to_id to_id
                                     :max_depth (clamp max_depth 1 8 6)
                                     :max_paths (clamp max_paths 1 200 20)})]
    (audit! query-fn user "graph.all_paths" datasource
            {:from_id from_id :to_id to_id :path_count (:path_count out) :truncated (:truncated out)})
    out))

(defn patterns [{:keys [query-fn ai]} user {:keys [datasource limit]}]
  "关系模式发现 (源标签-关系类型-目标标签), 是 5-C1 回写本体的原始素材。"
  (check-source! query-fn user datasource)
  (let [out (ai/graph-patterns! ai {:datasource datasource :limit (clamp limit 1 1000 200)})]
    (audit! query-fn user "graph.patterns" datasource
            {:pattern_count (:pattern_count out) :graph_relationships (:graph_relationships out)})
    out))

(defn communities [{:keys [query-fn ai]} user {:keys [datasource label limit min_size]}]  (check-source! query-fn user datasource)
  (let [out (ai/graph-communities! ai {:datasource datasource :label (or label "")
                                       :limit (clamp limit 10 2000 600) :min_size (clamp min_size 1 100 2)})]
    (audit! query-fn user "graph.communities" datasource
            {:label label :communities (count (:communities out)) :modularity (:modularity out)
             :elapsed_ms (:elapsed_ms out)})
    out))

(defn writeback-ontology!
  "挖掘 → 治理联动 (指标5 加分项 5-C1): 用同一组参数在服务端重新取图, 把节点标签与关系类型
  登记为本体草稿。不接受前端传来的节点/边, 避免把伪造的来源写进治理模型; 已存在的对象跳过,
  重复点击幂等, 也不覆盖人工编辑过的定义。"
  [{:keys [query-fn ai] :as deps} user
   {:keys [datasource mode node_id depth limit from_id to_id max_depth label min_size rel_type] :as _req}]
  (check-source! query-fn user datasource)
  (let [mode (keyword (or mode "neighbors"))
        graph (case mode
                :neighbors (do (when (str/blank? (str node_id)) (fail 422 "graph.node_required" "请选择要展开的节点"))
                               (ai/graph-neighbors! ai {:datasource datasource :node_id (str node_id)
                                                        :depth (clamp depth 1 3 1) :rel_type (or rel_type "")
                                                        :limit (clamp limit 1 2000 600)}))
                :shortest_path (do (when (or (str/blank? (str from_id)) (str/blank? (str to_id)))
                                     (fail 422 "graph.path_endpoints_required" "请选择起点和终点"))
                                   (ai/graph-path! ai {:datasource datasource :from_id (str from_id)
                                                       :to_id (str to_id) :max_depth (clamp max_depth 1 10 10)}))
                :communities (ai/graph-communities! ai {:datasource datasource :label (or label "")
                                                        :limit (clamp limit 10 2000 600)
                                                        :min_size (clamp min_size 1 100 2)})
                (fail 422 "graph.writeback_mode" "回写只支持 neighbors / shortest_path / communities"))
        discovery (cond-> {:mode (name mode) :nodes (count (:nodes graph)) :edges (count (:edges graph))}
                    (= :neighbors mode) (assoc :node_id (str node_id) :depth (clamp depth 1 3 1))
                    (= :shortest_path mode) (assoc :from_id (str from_id) :to_id (str to_id)
                                                   :max_depth (clamp max_depth 1 10 10))
                    (= :communities mode) (assoc :label (or (some-> label str not-empty) "全部节点")
                                                 :min_size (clamp min_size 1 100 2)))
        out (ont/writeback-from-graph! deps user datasource (:nodes graph) (:edges graph) discovery)]
    (audit! query-fn user "graph.writeback_ontology" datasource
            (assoc (select-keys out [:count :entities :relationships :candidates])
                   :mode (name mode) :skipped (count (:skipped out))))
    (assoc out :datasource datasource :mode (name mode))))

(defn run-cypher [{:keys [query-fn ai]} user {:keys [datasource cypher params limit]}]
  (when (str/blank? (str cypher)) (fail 422 "graph.cypher_empty" "请输入 Cypher"))
  (check-source! query-fn user datasource)
  (let [out (ai/graph-cypher! ai {:datasource datasource :cypher cypher :params (or params {})
                                  :limit (clamp limit 1 1000 200)})]
    (audit! query-fn user "graph.cypher" datasource
            {:cypher (subs (str cypher) 0 (min 500 (count (str cypher))))
             :row_count (:row_count out) :elapsed_ms (:elapsed_ms out)})
    out))


(def ^:private max-writeback-patterns 60)

(defn- slug [x]
  (-> (str/lower-case (str x))
      (str/replace #"[^a-z0-9]+" "_")
      (str/replace #"^_+" "")
      (str/replace #"_+$" "")))

(defn- slug? [s] (boolean (re-matches #"[a-z][a-z0-9_]*" (str s))))

(defn- cut [s n] (let [t (str s)] (subs t 0 (min n (count t)))))

(defn- ws-index [snap]
  {:ds (set (map :ref (:datasets snap)))
   :dim (set (map :ref (:dimensions snap)))
   :entity (set (map :ref (:entities snap)))
   :ontrel (set (map :ref (:entity_relationships snap)))
   :ds-by-ref (into {} (map (juxt :ref identity)) (:datasets snap))
   :ds-by-table (into {} (keep (fn [d] (let [t (slug (get-in d [:source :table]))]
                                         (when (seq t) [t (:ref d)]))) (:datasets snap)))
   :dims-by-ds (group-by :dataset (:dimensions snap))})

(defn- make-item [kind obj] {:kind kind :ref (:ref obj) :obj obj})

(defn- skip-item [kind ref reason message] {:kind kind :ref ref :reason reason :message message})

(defn- validated
  "结构不合法的对象不进创建清单, 而是带原因如实退回。"
  [items]
  (mapv (fn [{:keys [kind obj] :as it}]
          (if (nil? obj)
            it
            (if-let [e (first (ws/shape-errors kind obj))]
              (skip-item kind (:ref obj) (:code e) (:message e))
              it)))
        items))

(defn- dim-type-of [k v]
  (cond (or (integer? v) (float? v)) "numeric"
        (boolean? v) "boolean"
        (re-find #"(?i)(date|time|_at)$" (str k)) "time"
        :else "categorical"))

(defn- chosen-props [profile]
  (let [wanted #{"name" "code" "title"}
        props (filter #(and (slug? (:key %)) (not= "node_id" (:key %))) (:properties profile))]
    (take 4 (concat (filter #(wanted (:key %)) props) (remove #(wanted (:key %)) props)))))

(defn- label-items
  "一个图谱标签 → 投影数据集 + 节点维度 + 业务实体 草稿; 同名关系数据集直接复用。"
  [idx datasource profile]
  (let [label (:label profile)
        s (slug label)]
    (if-not (slug? s)
      [(skip-item "entity" label "graph.name_unsupported"
                  (str "图谱标签 “" label "” 无法转成语义对象名 (需以字母开头的字母数字), 已跳过"))]
      (let [ds-ref (or (get (:ds-by-table idx) s) (str "ds." s))
            ds-known? (contains? (:ds idx) ds-ref)
            ds-obj (get (:ds-by-ref idx) ds-ref)
            new-ds (when-not ds-known?
                     {:ref ds-ref
                      :label (cut (str label " 图谱投影") 60)
                      :datasource datasource
                      :source {:kind "graph_node" :label label}
                      :primary_key ["node_id"]
                      :definition_text "由 Neo4j 关系模式挖掘回写生成的图谱投影数据集: 一行 = 一个图节点, 可按标签参与跨源联邦查询。"
                      :tags ["graph-mining"]
                      :provenance {:mode "graph_projection" :datasource datasource :rule "node_label_projection"
                                   :graph_label label :graph_nodes (:nodes profile)}})
            id-dim (when-not ds-known?
                     {:ref (str "dim." s "__node_id") :label (str label " · 节点标识") :dataset ds-ref
                      :expr "node_id" :type "categorical" :sensitive "none"})
            prop-dims (when-not ds-known?
                        (for [p (chosen-props profile)]
                          {:ref (str "dim." s "__" (slug (:key p))) :label (str label " · " (:key p))
                           :dataset ds-ref :expr (str (:key p)) :type (dim-type-of (:key p) (:sample p))
                           :sensitive "none"}))
            known-dims (get (:dims-by-ds idx) ds-ref [])
            identity (if ds-known?
                       (let [pk (set (:primary_key ds-obj))]
                         (vec (for [d known-dims :when (pk (:expr d))] (:ref d))))
                       (when id-dim [(:ref id-dim)]))
            attributes (if ds-known?
                         (vec (take 6 (map :ref known-dims)))
                         (vec (remove nil? (cons (:ref id-dim) (map :ref prop-dims)))))
            entity-ref (str "entity." s)]
        (concat (when new-ds [(make-item "dataset" new-ds)])
                (map #(make-item "dimension" %) (remove nil? (cons id-dim prop-dims)))
                (if (contains? (:entity idx) entity-ref)
                  [{:kind "entity" :ref entity-ref :reuse true :message "实体已存在, 直接复用为关系端点"}]
                  [(make-item "entity"
                              {:ref entity-ref
                               :label (cut (str label " (图谱)") 60)
                               :datasets [ds-ref]
                               :identity identity
                               :attributes attributes
                               :definition_text (str "由 Neo4j 图谱标签 " label " 的关系模式挖掘回写生成, 血缘见 provenance。")
                               :tags ["graph-mining"]
                               :provenance {:mode "graph_mining" :datasource datasource :rule "relationship_pattern"
                                            :graph_label label :graph_nodes (:nodes profile)
                                            :dataset ds-ref :projected (not ds-known?)
                                            :confidence (if ds-known? 0.92 0.85)}})]))))))

(defn- ontrel-item [ents ontrels datasource p]
  (let [fl (:from_label p) tl (:to_label p) rt (:rel_type p)
        sfl (slug fl) stl (slug tl) srt (slug rt)
        from (str "entity." sfl) to (str "entity." stl)
        ref (str "ontrel." sfl "__" srt "__" stl)]
    (cond
      (not (every? slug? [sfl stl srt]))
      (skip-item "entity_relationship" ref "graph.name_unsupported"
                 (str "模式 “" fl "-" rt "->" tl "” 的名称无法转成对象名, 已跳过"))

      (contains? ontrels ref)
      (skip-item "entity_relationship" ref "object.exists" "该实体关系已在工作区中, 未重复创建")

      (not (and (ents from) (ents to)))
      (skip-item "entity_relationship" ref "ontology.entity_missing"
                 (str "端点实体未生成 (标签被跳过或结构不合法): " from " / " to))

      :else
      (make-item "entity_relationship"
                 {:ref ref
                  :label (cut (str fl " " rt " " tl) 60)
                  :from from :to to
                  :cardinality (or (:cardinality p) "many_to_many")
                  :definition_text (str "图谱中发现的关系模式 " fl "-[" rt "]->" tl
                                         ", 出现 " (:count p) " 次; " (:cardinality_reason p ""))
                  :tags ["graph-mining"]
                  :provenance {:mode "graph_mining" :datasource datasource :rule "relationship_pattern"
                               :rel_type rt :edges (:count p)
                               :distinct_src (:distinct_src p) :distinct_dst (:distinct_dst p)
                               :max_out (:max_out p) :max_in (:max_in p)
                               :cardinality_reason (:cardinality_reason p)
                               :sample (:sample p)
                               :confidence (cond (>= (or (:count p) 0) 50) 0.95
                                                 (>= (or (:count p) 0) 10) 0.88
                                                 :else 0.7)}}))))

(defn- create-item! [query-fn user-id it]
  (try
    (let [{:keys [revision]} (ws/create-object! query-fn user-id (:kind it) (:obj it))]
      {:status "created" :kind (:kind it) :ref (:ref it) :label (or (:label (:obj it)) (:ref it)) :revision revision})
    (catch Exception e
      {:status "skipped" :kind (:kind it) :ref (:ref it)
       :reason (or (:code (ex-data e)) "object.create_failed") :message (ex-message e)})))

(defn writeback!
  "把关系模式挖掘结果回写为治理对象草稿 (指标5 5-C1 挖掘→治理联动)。

  默认演练: 只返回将要创建的清单; confirm=true 才真正写入语义工作区。
  层级为 图谱投影数据集 → 节点维度 → 业务实体 → 实体关系, 全部带 graph_mining 血缘与真实统计依据;
  结构不合法、已存在、端点缺失的条目进 skipped 并给出原因, 不静默产出脏对象。"
  [{:keys [query-fn ai]} user {:keys [datasource patterns confirm]}]
  (check-source! query-fn user datasource)
  (let [disc (ai/graph-patterns! ai {:datasource datasource :limit 500})
        key-of (fn [p] [(:from_label p) (:rel_type p) (:to_label p)])
        wanted (when (seq patterns) (set (map key-of patterns)))
        picked (->> (:patterns disc)
                    (filter #(or (nil? wanted) (wanted (key-of %))))
                    (take max-writeback-patterns))
        _ (when (empty? picked)
            (fail 422 "graph.patterns_empty" "没有可回写的关系模式, 请先运行关系模式发现"))
        snap (ws/snapshot query-fn)
        idx (ws-index snap)
        before (set (map (juxt :ref :code) (ws/local-errors snap)))
        by-label (into {} (map (juxt :label identity)) (:label_profiles disc))
        labels (distinct (mapcat #(vector (:from_label %) (:to_label %)) picked))
        l-items (validated (mapcat #(label-items idx datasource
                                               (get by-label % {:label % :nodes 0 :properties []}))
                                   labels))
        ents (into (:entity idx) (keep #(when (= "entity" (:kind %)) (:ref %))
                                       (filter :obj l-items)))
        o-items (validated (map #(ontrel-item ents (:ontrel idx) datasource %) picked))
        items (concat l-items o-items)
        to-create (filter :obj items)
        reused (filter :reuse items)
        skipped (filter :reason items)]
    (if-not confirm
      {:datasource datasource :dry_run true
       :discovered (:pattern_count disc) :selected (count picked)
       :graph {:nodes (:graph_nodes disc) :relationships (:graph_relationships disc)}
       :would_create (mapv (fn [i] {:kind (:kind i) :ref (:ref i)
                                    :label (or (:label (:obj i)) (:ref i))}) to-create)
       :reused (mapv #(select-keys % [:kind :ref :message]) reused)
       :skipped (mapv #(select-keys % [:kind :ref :reason :message]) skipped)}
      (let [results (mapv (partial create-item! query-fn (:id user)) to-create)
            created (vec (filter #(= "created" (:status %)) results))
            failed (vec (remove #(= "created" (:status %)) results))
            after (ws/snapshot query-fn)
            new-errs (vec (remove #(contains? before [(:ref %) (:code %)]) (ws/local-errors after)))]
        (audit! query-fn user "graph.writeback" datasource
                {:selected (count picked) :created (count created) :skipped (count (concat skipped failed))
                 :kinds (frequencies (map :kind created))})
        {:datasource datasource :dry_run false
         :discovered (:pattern_count disc) :selected (count picked)
         :graph {:nodes (:graph_nodes disc) :relationships (:graph_relationships disc)}
         :created created :reused (mapv #(select-keys % [:kind :ref :message]) reused)
         :skipped (vec (concat skipped failed))
         :reference_errors new-errs
         :workspace_errors (count (ws/local-errors after))}))))
