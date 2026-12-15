(ns hongchuang.askdata.views.ontology-builder
  "多源表拖拽组建动态本体：从数据源目录拖入关系表或图谱投影，自动推断关联键并登记语义/本体草稿，
   在画布上直接生成跨源 SQL、试跑联邦查询，并一键保存为编排与本体查询动作。"
  (:require
   ["@antv/g6" :refer [Graph]]
   [clojure.string :as str]
   [hongchuang.askdata.subs :as subs]
   [hongchuang.askdata.ui :as ui]
   [re-frame.core :as rf]
   [reagent.core :as r]))

(defonce collapsed? (r/atom false))

(rf/reg-sub ::state (fn [db _] (:ontology-builder db)))

(def blank
  {:catalog nil :loading? false :error nil :q ""
   :nodes [] :edges [] :next-id 0 :selected-node nil
   :aggregates? true :busy false :sql nil :params {} :result nil
   :syncing? 0 :modeled {} :save-name "" :saving? false
   :edge-draft nil})

(defn- err-msg [e] (or (get-in e [:error :message]) "请求失败"))
(defn- value [e] (.. e -target -value))
(defn- table-key [n] [(:source n) (:schema n) (:table n)])

(defn- slug [s]
  (let [x (-> (str/lower-case (str s))
              (str/replace #"[^a-z0-9]+" "_")
              (str/replace #"^_+|_+$" ""))]
    (cond (str/blank? x) "t"
          (re-find #"^[0-9]" x) (str "t_" x)
          :else x)))

(defn- short-ref [ref] (last (str/split (str ref) #"\." 2)))
(defn- entity-ref-of [ds-ref] (str "entity." (short-ref ds-ref)))
(defn- node-label [n]
  (let [c (:comment n)]
    (if (or (= "node_label" (:table_type n))
            (and (string? c) (str/starts-with? c "节点标签投影")))
      (:table n)
      (or (not-empty c) (:table n)))))

(def source-meta
  {"dameng" {:color "#1F4FD8" :label "达梦 DM8"}
   "postgresql" {:color "#0E7490" :label "PostgreSQL"}
   "neo4j" {:color "#722ED1" :label "Neo4j 图谱"}
   "mysql" {:color "#B45309" :label "MySQL"}
   "kingbase" {:color "#C2410C" :label "金仓"}
   "sqlite" {:color "#64748B" :label "SQLite"}})

(defn- source-color [t] (get-in source-meta [t :color] "#475569"))
(defn- source-label [t] (get-in source-meta [t :label] t))

(defn- node-type-of [catalog source]
  (some #(when (= source (:code %)) (:type %)) catalog))

;; ---------------------------------------------------------------- 字段与关联推导
(def ignored-join-cols
  #{"id" "name" "status" "remark" "created_at" "updated_at" "labels" "node_id" "rel_id" "start_id" "end_id"})

(defn- default-selected [columns]
  (let [pks (mapv :name (filter :pk columns))
        preferred (mapv :name (filter #(re-find #"(_code|_no|_name|_hours|_amount|_value|_status|^is_)" (:name %)) columns))
        fallback (mapv :name (take 5 columns))
        chosen (vec (distinct (concat pks preferred)))]
    (if (>= (count chosen) 2)
      (vec (take 8 chosen))
      (vec (distinct (concat chosen fallback))))))

(defn- col-score [a b col]
  (let [prefix (first (str/split col #"_"))
        ta (str/lower-case (:table a))
        tb (str/lower-case (:table b))
        pk? (or (some #(and (= col (:name %)) (:pk %)) (:columns a))
                (some #(and (= col (:name %)) (:pk %)) (:columns b)))]
    (+ (if pk? 4 0)
       (if (or (str/starts-with? ta prefix) (str/starts-with? tb prefix)) 3 0)
       (if (re-find #"_(code|no)$" col) 2 0)
       (if (str/ends-with? col "_id") 1 0))))

(defn- infer-join
  "同名业务键 / 主外键自动匹配，排除 node_id、labels 等通用审计列。"
  [a b]
  (let [cols-b (set (map :name (:columns b)))
        shared (->> (:columns a)
                    (map :name)
                    (filter #(and (contains? cols-b %) (not (contains? ignored-join-cols %)))))]
    (when-let [best (first (sort-by #(- (col-score a b %)) shared))]
      {:left_col best :right_col best :type "inner" :inferred? true})))

(defn- edge-between? [edges a b]
  (some #(or (and (= (:source %) a) (= (:target %) b))
             (and (= (:source %) b) (= (:target %) a)))
        edges))

(defn- connected? [edges a b]
  (loop [seen #{a} frontier [a]]
    (if (empty? frontier)
      false
      (let [u (first frontier)
            nxt (keep (fn [e]
                        (cond
                          (and (= (:source e) u) (not (contains? seen (:target e)))) (:target e)
                          (and (= (:target e) u) (not (contains? seen (:source e)))) (:source e)
                          :else nil))
                      edges)]
        (if (some #(= % b) nxt)
          true
          (recur (into seen nxt) (vec nxt)))))))

(defn- ordered-joins
  "从 t0 做广度优先展开，保证每个 JOIN 的右表都是新引入的实体（避免重复别名）。"
  [nodes edges]
  (let [idx-of (into {} (map-indexed (fn [i n] [(:id n) i]) nodes))
        adj (reduce (fn [m e]
                      (-> m
                          (update (:source e) (fnil conj []) [(:target e) e])
                          (update (:target e) (fnil conj []) [(:source e) e])))
                    {} edges)
        step (fn [{:keys [seen joins used]}]
               (let [frontier (filter #(not (contains? seen (first %)))
                                      (mapcat (fn [u] (map (fn [[v e]] [u v e]) (get adj u))) seen))]
                 (if (empty? frontier)
                   nil
                   (reduce (fn [acc [u v e]]
                             (if (contains? (:seen acc) v)
                               acc
                               (let [forward? (= (:source e) u)
                                     lcol (if forward? (:left_col e) (:right_col e))
                                     rcol (if forward? (:right_col e) (:left_col e))]
                                 (-> acc
                                     (update :seen conj v)
                                     (update :used conj (:id e))
                                     (update :joins conj {:type (or (:type e) "inner")
                                                          :left {:entity (idx-of u) :column lcol}
                                                          :right {:entity (idx-of v) :column rcol}})))))
                           {:seen seen :joins joins :used used}
                           frontier))))]
    (loop [state {:seen (if (seq nodes) #{(-> nodes first :id)} #{}) :joins [] :used #{}}]
      (if-let [next-state (step state)]
        (recur next-state)
        (let [done (reduce (fn [acc e]
                              (let [s (:source e) t (:target e)]
                                (cond
                                  (contains? (:used acc) (:id e)) acc
                                  (and (contains? (:seen acc) s) (not (contains? (:seen acc) t)))
                                  (-> acc
                                      (update :seen conj t)
                                      (update :used conj (:id e))
                                      (update :joins conj {:type (or (:type e) "inner")
                                                           :left {:entity (idx-of s) :column (:left_col e)}
                                                           :right {:entity (idx-of t) :column (:right_col e)}}))
                                  (and (contains? (:seen acc) t) (not (contains? (:seen acc) s)))
                                  (-> acc
                                      (update :seen conj s)
                                      (update :used conj (:id e))
                                      (update :joins conj {:type (or (:type e) "inner")
                                                           :left {:entity (idx-of t) :column (:right_col e)}
                                                           :right {:entity (idx-of s) :column (:left_col e)}}))
                                  :else acc)))
                            state edges)]
          (:joins done))))))

(defn- query-payload [b]
  (let [nodes (:nodes b)
        idx-of (into {} (map-indexed (fn [i n] [(:id n) i]) nodes))
        joins (ordered-joins nodes (:edges b))
        required (reduce (fn [m j]
                           (-> m
                               (update (:entity (:left j)) (fnil conj #{}) (:column (:left j)))
                               (update (:entity (:right j)) (fnil conj #{}) (:column (:right j)))))
                         {} joins)]
    {:mode "join"
     :entities (mapv (fn [i n]
                       (let [must (get required i #{})]
                         {:source (:source n) :schema (:schema n) :table (:table n)
                          :columns (mapv (fn [c] {:name c :agg (get-in n [:aggs c])})
                                         (filter #(or (contains? (set (:selected n)) %) (contains? must %))
                                                 (map :name (:columns n))))}))
                     (range) nodes)
     :joins joins
     :filters []
     :aggregates (boolean (:aggregates? b))}))

;; ---------------------------------------------------------------- 目录
(rf/reg-event-fx
 ::load
 (fn [{:keys [db]} _]
   {:db (update db :ontology-builder #(merge blank % {:catalog (:catalog %) :loading? true :error nil}))
    :http {:url "/datasources" :on-ok [::datasources-loaded] :on-err [::failed]}}))

(rf/reg-event-fx
 ::datasources-loaded
 (fn [{:keys [db]} [_ r]]
   {:db (assoc-in db [:ontology-builder :datasource-ids] (into {} (map (juxt :code :id) (:items r))))
    :http {:url "/federation/catalog" :on-ok [::loaded] :on-err [::failed]}}))

(rf/reg-event-db
 ::loaded
 (fn [db [_ r]]
   (let [ids (get-in db [:ontology-builder :datasource-ids])]
     (update db :ontology-builder merge
             {:catalog (mapv #(assoc % :datasource_id (get ids (:code %))) (:sources r))
              :loading? false :error nil}))))

(rf/reg-event-db
 ::failed
 (fn [db [_ e]]
   (update db :ontology-builder merge {:loading? false :error (err-msg e)})))

(rf/reg-event-db ::set-q (fn [db [_ q]] (assoc-in db [:ontology-builder :q] q)))
(rf/reg-event-db ::select-node (fn [db [_ id]] (assoc-in db [:ontology-builder :selected-node] id)))

;; ---------------------------------------------------------------- 语义与本体草稿登记
(defn- cross-source-draft-events
  "跨源画布连线 → ontrel.* 草稿（已存在则跳过冲突）。"
  [b focus-key]
  (let [nodes (:nodes b)
        by-id (into {} (map (juxt :id identity)) nodes)
        ds-of (fn [n] (get (:modeled b) (table-key n)))]
    (vec
     (keep (fn [e]
             (let [a (by-id (:source e))
                   b-node (by-id (:target e))
                   ka (some-> a table-key)
                   kb (some-> b-node table-key)]
               (when (and a b-node (or (= ka focus-key) (= kb focus-key))
                          (not= (:source a) (:source b-node)))
                 (when-let [[da db-ref] (let [da (ds-of a) db-ref (ds-of b-node)] (when (and da db-ref) [da db-ref]))]
                   (let [ref (str "ontrel." (short-ref da) "__" (short-ref db-ref))]
                     [:http {:method "POST" :url "/semantic/objects"
                              :body {:kind "entity_relationship"
                                     :definition {:ref ref
                                                  :label (str (node-label a) " → " (node-label b-node))
                                                  :from (entity-ref-of da)
                                                  :to (entity-ref-of db-ref)
                                                  :cardinality "many_to_one"
                                                  :provenance {:mode "drag_composition"
                                                               :rule "canvas_join"
                                                               :join_on [[(:left_col e) (:right_col e)]]
                                                               :confidence 0.9}}}
                              :on-ok [::draft-ignored] :on-err [::draft-ignored]}])))))
           (:edges b)))))

(rf/reg-event-fx ::draft-ignored (fn [{:keys [db]} _] {:db db}))

(rf/reg-event-fx
 ::ontology-bootstrapped
 (fn [{:keys [db]} [_ focus-key]]
   (let [b (:ontology-builder db)
         fx (cross-source-draft-events b focus-key)]
     {:db (update-in db [:ontology-builder :syncing?] dec)
      :toast [:success "已生成数据集与动态本体草稿"]
      :fx (conj (vec fx) [:dispatch [:hongchuang.askdata.views.ontology/load]])})))

(rf/reg-event-fx
 ::ds-modeled
 (fn [{:keys [db]} [_ focus-key ds-ref]]
   {:db (assoc-in db [:ontology-builder :modeled focus-key] ds-ref)
    :http {:method "POST" :url "/semantic/ontology/bootstrap" :body {}
           :on-ok [::ontology-bootstrapped focus-key] :on-err [::sync-failed]}}))

(rf/reg-event-fx
 ::bootstrap-ok
 (fn [{:keys [db]} [_ node out]]
   (let [ds-ref (or (some #(when (= "dataset" (:kind %)) (:ref %)) (:created out))
                    (some #(when (str/starts-with? (str (:ref %)) "ds.") (:ref %)) (:skipped out))
                    (str "ds." (slug (:table node))))]
     {:db (assoc-in db [:ontology-builder :modeled (table-key node)] ds-ref)
      :http {:method "POST" :url "/semantic/ontology/bootstrap" :body {}
             :on-ok [::ontology-bootstrapped (table-key node)] :on-err [::sync-failed]}})))

(rf/reg-event-fx
 ::graph-ds-created
 (fn [{:keys [db]} [_ node ds-ref]]
   {:db (assoc-in db [:ontology-builder :modeled (table-key node)] ds-ref)
    :http {:method "POST" :url "/semantic/ontology/bootstrap" :body {}
           :on-ok [::ontology-bootstrapped (table-key node)] :on-err [::sync-failed]}}))

(rf/reg-event-fx
 ::sync-failed
 (fn [{:keys [db]} [_ e]]
   {:db (update-in db [:ontology-builder :syncing?] dec)
    :toast [:error (err-msg e)]}))

(rf/reg-event-fx
 ::graph-ds-failed
 (fn [{:keys [db]} [_ node ds-ref e]]
   (if (= "object.conflict" (get-in e [:error :code]))
     {:dispatch [::graph-ds-created node ds-ref]}
     {:dispatch [::sync-failed e]})))

(rf/reg-event-fx
 ::ensure-modeled
 (fn [{:keys [db]} [_ node]]
   (let [k (table-key node)]
     (if-let [existing (get-in db [:ontology-builder :modeled k])]
       {:dispatch [::ds-modeled k existing]}
       (if (= "node_label" (:table_type node))
         (let [ds-ref (str "ds." (slug (:source node)) "_" (slug (:table node)))]
           {:db (update-in db [:ontology-builder :syncing?] inc)
            :http {:method "POST" :url "/semantic/objects"
                   :body {:kind "dataset"
                          :definition {:ref ds-ref :label (node-label node) :datasource (:source node)
                                       :source {:kind "graph_node" :label (:table node)}
                                       :primary_key ["node_id"]}}
                   :on-ok [::graph-ds-created node ds-ref]
                   :on-err [::graph-ds-failed node ds-ref]}})
         {:db (update-in db [:ontology-builder :syncing?] inc)
          :http {:method "POST" :url "/semantic/bootstrap"
                 :body {:datasource_id (:datasource_id node) :table_ids [(:table_id node)]}
                 :on-ok [::bootstrap-ok node] :on-err [::sync-failed]}})))))

;; ---------------------------------------------------------------- 画布编辑
(defn- next-position [nodes]
  (let [i (count nodes)]
    [(+ 150 (* 250 (mod i 2))) (+ 130 (* 130 (quot i 2)))]))

(rf/reg-event-fx
 ::add-table
 (fn [{:keys [db]} [_ t x y]]
   (let [b (or (:ontology-builder db) blank)
         k [(:source t) (:schema t) (:table t)]]
     (if (some #(= k (table-key %)) (:nodes b))
       {:toast [:info (str "「" (or (:comment t) (:table t)) "」已在画布中")]}
       (let [id (str "n" (:next-id b))
             catalog (:catalog b)
             node {:id id :source (:source t) :datasource_id (:datasource_id t) :table_id (or (:table_id t) (:id t))
                   :schema (:schema t) :table (:table t) :table_type (:table_type t)
                   :comment (:comment t) :columns (vec (:columns t))
                   :selected (default-selected (:columns t)) :aggs {}
                   :x x :y y}
             inferred (if-let [best (->> (:nodes b)
                                                 (keep (fn [other]
                                                         (when-let [j (infer-join other node)]
                                                           (assoc j :other-id (:id other)
                                                                  :score (col-score other node (:left_col j))))))
                                                 (sort-by :score >)
                                                 first)]
                        [(-> best
                             (dissoc :score)
                             (assoc :id (str "e_" (:other-id best) "_" id)
                                    :source (:other-id best)
                                    :target id))]
                        [])
             b' (-> b
                    (update :nodes conj node)
                    (update :edges #(vec (concat % inferred)))
                    (update :next-id inc)
                    (assoc :selected-node id :sql nil :result nil))]
         {:db (assoc db :ontology-builder b')
          :fx [[:dispatch [::ensure-modeled node]]
               (if (seq inferred)
                 [:toast [:success (str "已按 " (str/join "、" (map :left_col inferred)) " 自动关联")]]
                 [:toast [:info "已加入画布，可拖线或手动配置关联"]])]})))))

(rf/reg-event-fx
 ::add-table-at
 (fn [{:keys [db]} [_ t]]
   (let [[x y] (next-position (get-in db [:ontology-builder :nodes]))]
     {:dispatch [::add-table t x y]})))

(rf/reg-event-db
 ::node-moved
 (fn [db [_ id x y]]
   (update-in db [:ontology-builder :nodes]
              (fn [ns] (mapv #(if (= id (:id %)) (assoc % :x x :y y) %) ns)))))

(rf/reg-event-db
 ::remove-node
 (fn [db [_ id]]
   (update db :ontology-builder
           (fn [b]
             (-> b
                 (update :nodes #(vec (remove (fn [n] (= id (:id %))) %)))
                 (update :edges #(vec (remove (fn [e] (or (= id (:source e)) (= id (:target e)))) %)))
                 (assoc :sql nil :result nil :selected-node nil))))))

(rf/reg-event-db
 ::auto-layout
 (fn [db _]
   (update-in db [:ontology-builder :nodes]
              (fn [ns]
                (mapv (fn [i n]
                        (let [col (mod i 3) row (quot i 3)]
                          (assoc n :x (+ 160 (* col 250)) :y (+ 120 (* row 150)))))
                      (range) ns)))))

(rf/reg-event-db
 ::clear
 (fn [db _]
   (update db :ontology-builder #(merge blank {:catalog (:catalog %) :q (:q %)}))))

(rf/reg-event-db
 ::set-columns
 (fn [db [_ id cols]]
   (-> db
       (assoc-in [:ontology-builder :sql] nil)
       (assoc-in [:ontology-builder :result] nil)
       (update-in [:ontology-builder :nodes]
                  (fn [ns] (mapv #(if (= id (:id %)) (assoc % :selected (vec cols)) %) ns))))))

(rf/reg-event-db
 ::set-agg
 (fn [db [_ id col agg]]
   (update-in db [:ontology-builder :nodes]
              (fn [ns]
                (mapv #(if (= id (:id %))
                         (update % :aggs (fn [m] (if agg (assoc m col agg) (dissoc m col))))
                         %)
                      ns)))))

(rf/reg-event-db
 ::toggle-aggregates
 (fn [db _]
   (-> db
       (update-in [:ontology-builder :aggregates?] not)
       (assoc-in [:ontology-builder :sql] nil)
       (assoc-in [:ontology-builder :result] nil))))

;; ---------------------------------------------------------------- 手动拖线与关联编辑
(rf/reg-event-fx
 ::connect
 (fn [{:keys [db]} [_ source target]]
   (let [b (:ontology-builder db)
         a (some #(when (= source (:id %)) %) (:nodes b))
         z (some #(when (= target (:id %)) %) (:nodes b))]
     (cond
       (or (nil? a) (nil? z) (= source target)) {:db db}
       (edge-between? (:edges b) source target)
       {:db db :toast [:info "两个实体之间已有一条关联，点击已有连线可修改关联键"]}
       (connected? (:edges b) source target)
       {:db db :toast [:info "两个实体已在同一关联路径上，无需重复 JOIN"]}
       :else
       (if-let [j (infer-join a z)]
         (let [e (merge j {:id (str "e_" source "_" target) :source source :target target})]
           {:db (-> db
                    (update-in [:ontology-builder :edges] conj e)
                    (assoc-in [:ontology-builder :sql] nil)
                    (assoc-in [:ontology-builder :result] nil))
            :toast [:success (str "已关联 " (:left_col j))]})
         {:db (assoc-in db [:ontology-builder :edge-draft]
                        {:id (str "e_" source "_" target) :source source :target target
                         :left_col (some-> a :columns first :name)
                         :right_col (some-> z :columns first :name)
                         :type "left" :inferred? false})})))))

(rf/reg-event-db
 ::edit-edge
 (fn [db [_ id]]
   (let [e (some #(when (= id (:id %)) %) (get-in db [:ontology-builder :edges]))]
     (cond-> db e (assoc-in [:ontology-builder :edge-draft] e)))))

(rf/reg-event-db
 ::edge-draft-field
 (fn [db [_ k v]]
   (assoc-in db [:ontology-builder :edge-draft k] v)))

(rf/reg-event-db
 ::close-edge-draft
 (fn [db _]
   (assoc-in db [:ontology-builder :edge-draft] nil)))

(rf/reg-event-db
 ::save-edge-draft
 (fn [db _]
   (let [{:keys [id source target left_col right_col type inferred?]} (get-in db [:ontology-builder :edge-draft])
         e {:id id :source source :target target :left_col left_col :right_col right_col
            :type (or type "inner") :inferred? (boolean inferred?)}]
     (-> db
         (update-in [:ontology-builder :edges] (fn [es] (conj (vec (remove #(= id (:id %)) es)) e)))
         (assoc-in [:ontology-builder :edge-draft] nil)
         (assoc-in [:ontology-builder :sql] nil)
         (assoc-in [:ontology-builder :result] nil)))))

(rf/reg-event-db
 ::remove-edge
 (fn [db [_ id]]
   (-> db
       (update-in [:ontology-builder :edges] (fn [es] (vec (remove #(= id (:id %)) es))))
       (assoc-in [:ontology-builder :sql] nil)
       (assoc-in [:ontology-builder :result] nil))))

;; ---------------------------------------------------------------- 跨源 SQL 生成与试算
(rf/reg-event-fx
 ::run-query
 (fn [{:keys [db]} _]
   (let [b (:ontology-builder db)]
     (if (empty? (:nodes b))
       {:toast [:warning "先从左侧拖入至少一张数据表"]}
       {:db (assoc-in db [:ontology-builder :busy] true)
        :http {:method "POST" :url "/federation/generate" :body (query-payload b)
               :on-ok [::generated] :on-err [::query-failed]}}))))

(rf/reg-event-fx
 ::generated
 (fn [{:keys [db]} [_ r]]
   (let [b (:ontology-builder db)
         sources (or (not-empty (:sources r)) (vec (distinct (map :source (:nodes b)))))]
     {:db (-> db
              (assoc-in [:ontology-builder :sql] (:sql r))
              (assoc-in [:ontology-builder :params] (:params r))
              (assoc-in [:ontology-builder :result] nil))
      :http {:method "POST" :url "/federation/preview"
             :body {:sql (:sql r) :sources sources :params (:params r) :limit 200 :timeout_ms 60000}
             :on-ok [::previewed] :on-err [::query-failed]}})))

(rf/reg-event-fx
 ::previewed
 (fn [{:keys [db]} [_ r]]
   {:db (-> db
            (assoc-in [:ontology-builder :busy] false)
            (assoc-in [:ontology-builder :result] r))
    :toast [:success (str "跨源查询完成 · " (:row_count r) " 行 · " (:elapsed_ms r) " ms")]}))

(rf/reg-event-fx
 ::query-failed
 (fn [{:keys [db]} [_ e]]
   {:db (assoc-in db [:ontology-builder :busy] false)
    :toast [:error (err-msg e)]}))

;; ---------------------------------------------------------------- 保存为编排 + 本体查询动作
(rf/reg-event-db ::set-save-name (fn [db [_ v]] (assoc-in db [:ontology-builder :save-name] v)))

(rf/reg-event-fx
 ::pipeline-saved
 (fn [{:keys [db]} [_ name entity-ref p]]
   {:http {:method "POST" :url "/semantic/objects"
           :body {:kind "action"
                  :definition {:ref (str "action." (:code p))
                               :label name
                               :entity entity-ref
                               :kind "query"
                               :pipeline_id (:id p)
                               :description "由多源拖拽本体画布生成的跨源查询动作"}}
           :on-ok [::action-saved name] :on-err [::save-failed]}}))

(rf/reg-event-fx
 ::action-saved
 (fn [{:keys [db]} [_ name _]]
   {:db (assoc-in db [:ontology-builder :saving?] false)
    :toast [:success (str "已保存编排并绑定本体动作「" name "」，发布后可在问数与本体中调用")]
    :dispatch [:hongchuang.askdata.views.ontology/load]}))

(rf/reg-event-fx
 ::save-failed
 (fn [{:keys [db]} [_ e]]
   {:db (assoc-in db [:ontology-builder :saving?] false)
    :toast [:error (err-msg e)]}))

(rf/reg-event-fx
 ::save-action
 (fn [{:keys [db]} _]
   (let [b (:ontology-builder db)
         name (str/trim (str (:save-name b)))
         first-node (first (:nodes b))
         ds-ref (get-in b [:modeled (table-key first-node)] (str "ds." (slug (:table first-node))))
         code (str "ont_" (subs (slug (:table first-node)) 0 (min 12 (count (slug (:table first-node)))))
                   "_" (mod (.now js/Date) 10000000))
         graph {:nodes [{:id "v1" :type "logical_view" :position {:x 80 :y 120}
                         :config {:sql (:sql b) :sources (vec (distinct (map :source (:nodes b))))}}
                        {:id "out" :type "output" :position {:x 420 :y 120} :config {}}]
                :edges [{:id "e_out" :source "v1" :target "out"}]}]
     (cond
       (str/blank? (str (:sql b))) {:toast [:warning "请先生成并执行跨源查询"]}
       (str/blank? name) {:toast [:warning "请填写动作名称"]}
       :else
       {:db (assoc-in db [:ontology-builder :saving?] true)
        :http {:method "POST" :url "/pipelines"
               :body {:code code :name name :description "多源拖拽本体画布自动生成" :graph graph :status "draft"}
               :on-ok [::pipeline-saved name (entity-ref-of ds-ref)] :on-err [::save-failed]}}))))

;; ---------------------------------------------------------------- G6 画布
(defn- g6-data [nodes edges selected]
  {:nodes (for [[i n] (map-indexed vector nodes)
                :let [color (source-color (:source-type n))
                      sel? (= selected (:id n))]]
            {:id (:id n)
             :style {:x (:x n) :y (:y n) :size #js [196 56] :radius 8
                     :fill (if sel? (str color "24") "#FFFFFF")
                     :stroke color :lineWidth (if sel? 2.5 1.6)
                     :halo sel? :haloStroke color :haloLineWidth 10 :haloStrokeOpacity 0.2
                     :labelText (str "t" i " · " (node-label n) "\n" (:source n) "." (:table n))
                     :labelPlacement "center" :labelFontSize 12 :labelLineHeight 18
                     :labelFill "#1F2329" :labelFontWeight (if sel? 600 500)
                     :cursor "grab"}})
   :edges (for [e edges
                :when (and (some #(= (:source e) (:id %)) nodes)
                           (some #(= (:target e) (:id %)) nodes))
                :let [sel? (= selected (:id e))]]
            {:id (:id e) :source (:source e) :target (:target e)
             :style {:stroke (if sel? "#1F4FD8" "#7C8DB0") :lineWidth (if sel? 2.6 1.6)
                     :lineDash (when-not (:inferred? e) #js [5 3])
                     :endArrow true :endArrowSize 7 :cursor "pointer"
                     :labelText (if (= (:left_col e) (:right_col e))
                                  (:left_col e)
                                  (str (:left_col e) "=" (:right_col e)))
                     :labelFontSize 11 :labelFill "#344054"
                     :labelBackground true :labelBackgroundFill "#FFFFFF" :labelBackgroundOpacity 0.92}})})

(defn- canvas-shape [nodes edges]
  [(mapv (juxt :id :x :y) nodes)
   (mapv (juxt :id :source :target :left_col :right_col) edges)])

(defn- fit-graph! [^js gr]
  (-> (.fitView gr)
      (.then #(when (> (.getZoom gr) 1) (.zoomTo gr 1 false)))
      (.catch (fn [_]))))

(defn- builder-canvas [nodes edges selected]
  (let [el (atom nil)
        graph (atom nil)]
    (r/create-class
     {:display-name "ontology-builder-graph"
      :component-did-mount
      (fn [this]
        (let [[_ _ _ _ on-drop] (r/argv this)
              _ on-drop
              gr (Graph.
                  (clj->js
                   {:container @el :animation false :padding 32
                    :node {:type "rect"} :edge {:type "cubic-horizontal"}
                    :behaviors ["drag-canvas" "zoom-canvas" "drag-element"
                                {:type "create-edge" :key "create-edge" :trigger "drag"
                                 :style {:stroke "#1F4FD8" :lineWidth 2 :lineDash #js [4 4] :endArrow true}
                                 :onFinish (fn [^js edge]
                                             (when-let [^js g @graph]
                                               (.removeEdgeData g #js [(.-id edge)])
                                               (.draw g))
                                             (rf/dispatch [::connect (.-source edge) (.-target edge)]))}]
                    :data (g6-data nodes edges selected)}))]
          (reset! graph gr)
          (set! (.-__ontologyGraph ^js @el) gr)
          (.on gr "node:dragend"
               (fn [e]
                 (let [id (.. e -target -id)
                       ^js pos (.getElementPosition gr id)]
                   (rf/dispatch [::node-moved id (aget pos 0) (aget pos 1)]))))
          (.on gr "node:click" #(rf/dispatch [::select-node (.. % -target -id)]))
          (.on gr "edge:click" #(rf/dispatch [::edit-edge (.. % -target -id)]))
          (.on gr "canvas:click" #(rf/dispatch [::select-node nil]))
          (-> (.render gr) (.then #(fit-graph! gr)))))
      :component-did-update
      (fn [this [_ old-nodes old-edges old-selected _]]
        (let [[_ nodes edges selected _] (r/argv this)
              ^js gr @graph
              count-changed? (not= (count old-nodes) (count nodes))]
          (cond
            (not= (canvas-shape old-nodes old-edges) (canvas-shape nodes edges))
            (do (.setData gr (clj->js (g6-data nodes edges selected)))
                (-> (.render gr) (.then #(when count-changed? (fit-graph! gr)))))
            (not= old-selected selected)
            (let [{:keys [nodes edges]} (g6-data nodes edges selected)]
              (.updateNodeData gr (clj->js (map #(select-keys % [:id :style]) nodes)))
              (.updateEdgeData gr (clj->js (map #(select-keys % [:id :style]) edges)))
              (.draw gr)))))
      :component-will-unmount
      (fn [_] (some-> @graph .destroy) (reset! graph nil))
      :reagent-render
      (fn [_ _ _ on-drop]
        [:div {:ref #(reset! el %)
               :style {:width "100%" :height "100%"}
               :onDragOver (fn [e]
                             (.preventDefault e)
                             (set! (.. e -dataTransfer -dropEffect) "copy"))
               :onDrop (fn [e]
                         (.preventDefault e)
                         (let [raw (.. e -dataTransfer (getData "text/plain"))
                               ^js gr @graph]
                           (when (and gr (not (str/blank? raw)))
                             (let [^js pt (.getCanvasByClient gr #js [(.-clientX e) (.-clientY e)])]
                               (on-drop raw (aget pt 0) (aget pt 1))))))}])})))

;; ---------------------------------------------------------------- 面板 UI
(defn- source-tag [catalog code]
  (let [t (node-type-of catalog code)]
    [:> ui/Tag {:color (if (= "neo4j" t) "purple" "blue") :style {:marginInlineEnd 4}}
     (str code " · " (source-label t))]))

(defn- palette [catalog q on-pick]
  (let [ql (str/lower-case (str/trim (str q)))
        match? (fn [s] (str/includes? (str/lower-case (str s)) ql))
        sources (->> catalog
                     (sort-by #(if (str/starts-with? (:code %) "zj_") 0 1))
                     (map (fn [d]
                            (let [tables (->> (:tables d)
                                              (filter #(or (str/blank? ql)
                                                           (match? (:table %)) (match? (:schema %))
                                                           (match? (:comment %)) (match? (:code d))))
                                              (sort-by #(if (= "zhongji" (:schema %)) 0 1)))]
                              (assoc d :tables (vec tables)))))
                     (filter #(seq (:tables %))))]
    [:div {:style {:width 280 :flexShrink 0 :border "1px solid #E5E7EB" :borderRadius 6
                   :background "#FAFBFC" :display "flex" :flexDirection "column"}}
     [:div {:style {:padding "8px 8px 6px"}}
      [:> ui/Input {:size "small" :allowClear true :prefix (ui/i :search)
                    :placeholder "搜索数据源 / 表 / 注释" :value q
                    :onChange #(rf/dispatch [::set-q (value %)])}]]
     [:div {:style {:flex 1 :overflowY "auto" :maxHeight 486 :padding "0 8px 8px"}}
      (if (empty? sources)
        [:> ui/Blank {:image "simple" :description "没有匹配的数据表"}]
        (for [d sources]
          ^{:key (:code d)}
          [:div {:style {:marginBottom 8}}
           [:div {:style {:display "flex" :alignItems "center" :gap 4 :padding "4px 2px"}}
            [source-tag catalog (:code d)]
            [:> ui/Text {:type "secondary" :style {:fontSize 12}}
             (str (count (:tables d)) " 张")]]
           (for [t (take (if (str/blank? ql) 10 30) (:tables d))
                 :let [item (assoc t :source (:code d) :datasource_id (:datasource_id d) :table_id (:id t))]]
             ^{:key (str (:id t))}
             [:div {:draggable true
                    :title (str "拖到画布，或点击加入：" (:schema t) "." (:table t))
                    :onDragStart (fn [e]
                                   (.. e -dataTransfer (setData "text/plain" (str (:source item) "/" (:id item))))
                                   (set! (.. e -dataTransfer -effectAllowed) "copy"))
                    :onClick #(on-pick item)
                    :style {:background "#fff" :border "1px solid #E5E7EB" :borderRadius 4
                            :padding "5px 8px" :marginBottom 4 :cursor "grab"}}
              [:div {:style {:display "flex" :justifyContent "space-between" :gap 4}}
               [:span {:style {:fontWeight 600 :fontSize 12 :color "#1F2329"}}
                (if (= "node_label" (:table_type t)) (str "◈ " (:table t)) (:table t))]
               (when (seq (filter :pk (:columns t)))
                 [:span {:style {:fontSize 10 :color "#B45309"}} "PK"])]
              [:div {:style {:fontSize 11 :color "#667085" :whiteSpace "nowrap"
                             :overflow "hidden" :textOverflow "ellipsis"}}
               (or (not-empty (:comment t)) (:schema t))]])
           (when (and (str/blank? ql) (> (count (:tables d)) 10))
             [:div {:style {:fontSize 11 :color "#98A2B3" :padding "2px"}}
              (str "其余 " (- (count (:tables d)) 10) " 张可搜索定位")])]))]]))

(defn- join-list [nodes edges]
  (when (seq edges)
    (let [by-id (into {} (map (juxt :id identity)) nodes)
          tname (fn [id] (some (fn [[i n]] (when (= id (:id n)) (str "t" i))) (map-indexed vector nodes)))]
      [:div
       [:div {:style {:fontSize 12 :fontWeight 600 :color "#344054" :marginBottom 4}} "实体关联（点击可改关联键）"]
       (for [e edges]
         ^{:key (:id e)}
         [:div {:style {:display "flex" :alignItems "center" :gap 4 :padding "3px 0" :fontSize 12}}
          [:> ui/Tag {:color (if (:inferred? e) "cyan" "default") :style {:marginInlineEnd 0}}
           (str (tname (:source e)) "." (:left_col e) " = " (tname (:target e)) "." (:right_col e))]
          [:> ui/Button {:type "text" :size "small" :icon (ui/i :delete)
                         :onClick #(rf/dispatch [::remove-edge (:id e)])}]])])))

(defn- field-picker [n i aggregates?]
  [:div {:style {:marginBottom 6}}
   [:div {:style {:fontSize 12 :marginBottom 2}}
    [:> ui/Tag {:style {:marginInlineEnd 4}} (str "t" i)]
    [:b (node-label n)]
    [:span {:style {:color "#98A2B3", :marginLeft 4}} (:table n)]]
   [:> ui/Select
    {:mode "multiple" :size "small" :style {:width "100%"} :maxTagCount 3
     :value (clj->js (:selected n))
     :options (clj->js (map (fn [c] {:value (:name c)
                                     :label (str (:name c) (when (:pk c) " · PK"))})
                            (:columns n)))
     :onChange #(rf/dispatch [::set-columns (:id n) (js->clj %)])}]
   (when aggregates?
     [:div {:style {:display "flex" :flexWrap "wrap" :gap 4 :marginTop 4}}
      (for [c (:selected n)]
        ^{:key c}
        [:> ui/Select
         {:size "small" :style {:width 118} :value (or (get-in n [:aggs c]) "")
          :options (clj->js [{:value "" :label c}
                             {:value "sum" :label (str "SUM(" c ")")}
                             {:value "count" :label (str "COUNT(" c ")")}
                             {:value "avg" :label (str "AVG(" c ")")}
                             {:value "max" :label (str "MAX(" c ")")}
                             {:value "min" :label (str "MIN(" c ")")}])
          :onChange (fn [v] (rf/dispatch [::set-agg (:id n) c (when-not (str/blank? (str v)) v)]))}])])])

(defn- source-mode-label [s]
  (let [rows (reduce + 0 (keep :rows (:tables s)))]
    (str (:code s) " · "
         (if (= "attach" (:mode s))
           "直连下推"
           (str (if (= "neo4j" (:type s)) "图谱抽取" "抽取物化")
                (when (pos? rows) (str " " rows " 行")))))))

(defn- result-table [{:keys [columns rows]}]
  [:> ui/Table
   {:rowKey "__i" :size "small" :scroll #js {:x "max-content" :y 180}
    :pagination #js {:pageSize 5 :size "small" :hideOnSinglePage true}
    :dataSource (clj->js
                 (map-indexed
                  (fn [i row]
                    (assoc (zipmap (map #(str "c" %) (range (count columns)))
                                   (map #(if (nil? %) "∅" (str %))
                                        (take (count columns) (concat row (repeat nil)))))
                           "__i" i))
                  rows))
    :columns (clj->js
              (map-indexed
               (fn [i c] {:title (or (:name c) (str c)) :dataIndex (str "c" i)
                          :key (str "c" i) :ellipsis true :width 130})
               columns))}])

(defn- inspector [state can-edit?]
  (let [{:keys [nodes edges aggregates? busy sql result save-name saving? syncing? modeled]} state]
    [:div {:style {:width 420 :flexShrink 0 :display "flex" :flexDirection "column" :gap 6}}
     [:div {:style {:display "flex" :flexWrap "wrap" :gap 4 :alignItems "center"}}
      [:> ui/Tag {:color "blue"} (str (count nodes) " 个实体")]
      [:> ui/Tag {:color "purple"} (str (count edges) " 条关系")]
      [:> ui/Tag {:color "cyan"} (str (count (distinct (map :source nodes))) " 个数据源")]
      (when (pos? (count modeled))
        [:> ui/Tag {:color "green"} (str (count modeled) " 项语义草稿")])
      (when (pos? syncing?) [:> ui/Spin {:size "small"}])]
     [:div {:style {:flex 1 :overflowY "auto" :maxHeight 330 :paddingRight 2}}
      [join-list nodes edges]
      (for [[i n] (map-indexed vector nodes)]
        ^{:key (:id n)}
        [field-picker n i aggregates?])]
     [:div {:style {:borderTop "1px solid #EAECF0" :paddingTop 8 :display "flex" :flexDirection "column" :gap 6}}
      [:div {:style {:display "flex" :alignItems "center" :gap 8 :flexWrap "wrap"}}
       [:> ui/Switch {:size "small" :checked (boolean aggregates?)
                      :checkedChildren "分组汇总" :unCheckedChildren "明细"
                      :onChange #(rf/dispatch [::toggle-aggregates])}]
       [:> ui/Button {:type "primary" :size "small" :icon (ui/i :play) :loading busy
                      :disabled (empty? nodes)
                      :onClick #(rf/dispatch [::run-query])}
        "生成并执行跨源查询"]]
      (when sql
        [:> ui/TextArea {:rows 4 :readOnly true :value sql
                         :style {:fontFamily "monospace" :fontSize 11}}])
      (when result
        [:<>
         [:div {:style {:display "flex" :flexWrap "wrap" :gap 4}}
          [:> ui/Tag {:color "success"} (str (:row_count result) " 行 · " (:elapsed_ms result) " ms")]
          (map-indexed (fn [i s] ^{:key i} [:> ui/Tag {} (source-mode-label s)]) (:sources result))]
         (when (seq (:columns result))
           [result-table result])
         (when can-edit?
           [:div {:style {:display "flex" :gap 6}}
            [:> ui/Input {:size "small" :placeholder "动作名称，如 各实验室设备停机与维修费用"
                           :value (or save-name "")
                          :onChange #(rf/dispatch [::set-save-name (value %)])}]
            [:> ui/Button {:size "small" :type "primary" :ghost true :icon (ui/i :save)
                           :loading saving? :onClick #(rf/dispatch [::save-action])}
             "存为本体动作"]])])]]))

(defn- edge-draft-modal [draft nodes]
  (when draft
    (let [by-id (into {} (map (juxt :id identity)) nodes)
          a (by-id (:source draft))
          b (by-id (:target draft))
          col-opts (fn [n] (clj->js (map (fn [c] {:value (:name c) :label (:name c)}) (:columns n))))]
      [:> ui/Modal
       {:open true :title (str "配置关联：" (some-> a node-label) " ↔ " (some-> b node-label))
        :okText "确定关联" :onOk #(rf/dispatch [::save-edge-draft])
        :onCancel #(rf/dispatch [::close-edge-draft])}
       [:> ui/Space {:direction "vertical" :style {:width "100%"} :size 10}
        [:div
         [:div {:style {:marginBottom 4 :fontSize 12}} (str "左表字段（" (:table a) "）")]
         [:> ui/Select {:style {:width "100%"} :value (:left_col draft) :options (col-opts a)
                        :onChange #(rf/dispatch [::edge-draft-field :left_col %])}]]
        [:div
         [:div {:style {:marginBottom 4 :fontSize 12}} (str "右表字段（" (:table b) "）")]
         [:> ui/Select {:style {:width "100%"} :value (:right_col draft) :options (col-opts b)
                        :onChange #(rf/dispatch [::edge-draft-field :right_col %])}]]
        [:div
         [:div {:style {:marginBottom 4 :fontSize 12}} "关联方式"]
         [:> ui/Select {:style {:width "100%"} :value (:type draft)
                        :options #js [{:value "inner" :label "INNER JOIN（两边都有才保留）"}
                                      {:value "left" :label "LEFT JOIN（保留左表全部）"}]
                        :onChange #(rf/dispatch [::edge-draft-field :type %])}]]]])))

(defn card []
  (let [{:keys [catalog loading? error q nodes edges selected sql result] :as state} (or @(rf/subscribe [::state]) blank)
        can-edit? @(rf/subscribe [::subs/can? "model.edit"])
        on-pick (fn [t] (rf/dispatch [::add-table-at t]))
        on-drop (fn [raw x y]
                  (let [[code id-str] (str/split raw #"/" 2)
                        t (some (fn [d] (when (= code (:code d))
                                          (some #(when (= (str (:id %)) id-str)
                                       (assoc % :source code :datasource_id (:datasource_id d) :table_id (:id %)))
                                    (:tables d))))
                                catalog)]
                    (when t (rf/dispatch [::add-table t x y]))))]
    [:> ui/Card
     {:size "small"
      :title (ui/el [:> ui/Space
                     [:> ui/Tag {:color "blue"} "NEW"]
                     "多源拖拽组建动态本体"
                     [:> ui/Tooltip {:title "从左侧拖入达梦、PostgreSQL、Neo4j 等数据表/图谱节点，自动推断关联并生成工作区草稿；画布连线直接编译为跨源 SQL 并试跑，可保存为编排与本体查询动作。"}
                      [:> ui/Button {:type "text" :size "small" :icon (ui/i :question) :aria-label "拖拽组建说明"}]]])
      :extra (ui/el
              [:> ui/Space {:size 6}
               [:> ui/Button {:size "small" :icon (ui/i :flow) :disabled (empty? nodes)
                              :onClick #(rf/dispatch [::auto-layout])} "自动排布"]
               [:> ui/Button {:size "small" :icon (ui/i :undo) :disabled (empty? nodes)
                              :onClick #(rf/dispatch [::clear])} "清空"]
               [:> ui/Button {:size "small" :type "text" :onClick #(swap! collapsed? not)}
                (if @collapsed? "展开画布" "收起画布")]])}
     (when-not @collapsed?
       (if loading?
         [:div.boot [:> ui/Spin {:size "large"}]]
         [:<>
          (when error [:> ui/TransientAlert {:type "error" :showIcon true :title error :style {:marginBottom 8}}])
          [:div {:style {:display "flex" :gap 12 :alignItems "stretch"}}
           [palette catalog q on-pick]
           [:div {:style {:flex 1 :minWidth 0 :height 520 :position "relative"
                          :border "1px dashed #B8C7E6" :borderRadius 6 :background "#F8FAFF" :overflow "hidden"}}
            [:div {:style {:position "absolute" :top 8 :left 10 :zIndex 2 :pointerEvents "none"}}
             [:> ui/Text {:type "secondary" :style {:fontSize 12}}
              "从左侧拖入数据表组建实体 · 拖动节点调整位置 · 从节点边缘拖出连线补充关联"]]
            (when (empty? nodes)
              [:div {:style {:position "absolute" :inset 0 :display "flex" :alignItems "center"
                             :justifyContent "center" :pointerEvents "none"}}
               [:div {:style {:textAlign "center" :color "#98A2B3"}}
                [:div {:style {:fontSize 28 :marginBottom 6}} "⇢"]
                [:div "将多源数据表拖到这里，自动组建动态本体并查询"]]])
            [builder-canvas (map #(assoc % :source-type (node-type-of catalog (:source %))) nodes)
             edges selected on-drop]]
           [inspector state can-edit?]]]))
     [edge-draft-modal (:edge-draft state) nodes]]))
