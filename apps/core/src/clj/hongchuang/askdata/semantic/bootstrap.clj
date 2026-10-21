(ns hongchuang.askdata.semantic.bootstrap
  "从 Schema 生成语义草稿 (05 §2.5 /semantic/bootstrap, 06 §3.3): 选中的表 → 数据集、维度、关系, 写入工作区草稿。

  规则 (确定性, 不调用模型):
  - 数据集: ds.<表名>; 标签用表注释, 没有注释用表名; 主键来自扫描结果。
  - 维度: 日期/时间列 → time (支持日/周/月/季/年); 文本列 → categorical (样本内去重数 ≤ 200 时建值索引);
    布尔列 → boolean。数值列视为度量, 外键列由对端表提供维度, 都不生成维度。标签用列注释, 没有注释用列名。
  - 关系: 外键 (声明或按命名推断) 指向同批选中的表, 或指向已建模的同一张表 → many_to_one。
  - ref 冲突时依次改用 dim.<表名>_<列名>、dim.<数据源>_<列名>, 已存在的对象不覆盖; 同一数据源下已建模的表复用原数据集, 列为 skipped。
  - 指标需要业务口径, 不自动生成; 数值列作为度量候选 (:measures) 返回给界面。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.datasource :as ds]
   [hongchuang.askdata.semantic.workspace :as ws]
   [jsonista.core :as json]))

(defn- slug [s]
  (let [x (-> (str/lower-case (str s)) (str/replace #"[^a-z0-9]+" "_") (str/replace #"^_+|_+$" ""))]
    (cond (str/blank? x) "t"
          (re-find #"^[0-9]" x) (str "t_" x)
          :else x)))

(defn column-kind
  "列类型 → 维度类型; nil 表示不生成维度 (度量或键)。"
  [{:keys [data_type is_pk fk_ref]}]
  (let [t (str/lower-case (str data_type))]
    (cond
      fk_ref nil
      (re-find #"date|time" t) "time"
      (re-find #"^(bool|boolean|tinyint\(1\)|bit\(1\))" t) "boolean"
      (re-find #"char|text|enum|uuid|citext" t) "categorical"
      is_pk nil
      :else nil)))

(defn measure-column?
  "数值型且不是主键/外键的列: 可作为指标的度量 (只作提示, 不自动建指标)。"
  [{:keys [data_type is_pk fk_ref]}]
  (and (not is_pk) (not fk_ref)
       (boolean (re-find #"^(int|integer|bigint|smallint|tinyint|mediumint|numeric|decimal|real|double|float|money)" (str/lower-case (str data_type))))))

(defn- dim-candidates
  "维度 ref 候选: dim.<列名> → dim.<表名>_<列名> (列名已以表名开头时跳过) → dim.<数据源>_<列名>。"
  [code t c]
  (let [col (slug (:column_name c)) tbl (slug (:table_name t))]
    (distinct
     (concat [(str "dim." col)]
             (when-not (str/starts-with? col (str tbl "_")) [(str "dim." tbl "_" col)])
             [(str "dim." (slug code) "_" col)]))))

(defn- dim-object [ds-ref table col ref]
  (let [kind (column-kind col)
        distinct (get-in col [:profile :distinct_in_sample])]
    (cond-> {:ref ref :label (or (not-empty (:comment col)) (:column_name col)) :dataset ds-ref
             :expr (:column_name col) :type kind}
      (= kind "time") (assoc :time_grains ["day" "week" "month" "quarter" "year"])
      (and (= kind "categorical") (not (:is_pk col)) distinct (<= distinct 200)) (assoc :value_index true))))

(defn plan-drafts
  "纯函数: 扫描结果 → 待创建的对象与跳过原因。existing: 工作区已有的 ref 集合; modeled: {[schema table] ds-ref} 已建模的表;
  retired: 以前生成后又废弃的对象 {:datasets {[schema table] ref} :dimensions {[ds-ref 列名] ref}}, 重新生成时沿用原 ref。"
  ([d tables columns-by-table existing modeled] (plan-drafts d tables columns-by-table existing modeled {}))
  ([{:keys [code]} tables columns-by-table existing modeled retired]
  (let [taken (atom (set existing))
        claim! (fn [candidates]
                 (let [r (or (first (remove @taken candidates))
                             (first (remove @taken (for [n (range 2 1000)] (str (last candidates) "_" n)))))]
                   (swap! taken conj r)
                   r))
        ;; 数据集 ref: 同一张表已建模则复用, 否则 ds.<表名> (冲突时加数据源前缀)
        ds-refs (into {}
                      (for [t tables
                            :let [k [(:schema_name t) (:table_name t)]]]
                        [(:id t) (or (modeled k)
                                     (get-in retired [:datasets k])
                                     (claim! [(str "ds." (slug (:table_name t)))
                                              (str "ds." (slug code) "_" (slug (:table_name t)))]))]))
        measures (for [t tables
                       :when (not (modeled [(:schema_name t) (:table_name t)]))
                       c (sort-by :ordinal (columns-by-table (:id t)))
                       :when (measure-column? c)]
                   {:dataset (ds-refs (:id t)) :column (:column_name c) :label (or (not-empty (:comment c)) (:column_name c))})
        by-name (into modeled (for [t tables] [[(:schema_name t) (:table_name t)] (ds-refs (:id t))]))
        out (vec (for [t tables
                  :let [ds-ref (ds-refs (:id t))
                        cols (sort-by :ordinal (columns-by-table (:id t)))
                        reused? (some? (modeled [(:schema_name t) (:table_name t)]))
                        ;; 立即求值: ref 按表、列顺序依次占用, 结果稳定
                        dims (when-not reused?
                               (mapv #(dim-object ds-ref t % (or (get-in retired [:dimensions [ds-ref (:column_name %)]])
                                                                 (claim! (dim-candidates code t %))))
                                     (filter column-kind cols)))
                        time-dim (some #(when (= "time" (:type %)) (:ref %)) dims)
                        dataset (when-not reused?
                                  (cond-> {:ref ds-ref :label (or (not-empty (:comment t)) (:table_name t)) :datasource code
                                           :source {:kind "table" :schema (:schema_name t) :table (:table_name t)}
                                           :primary_key (vec (for [c cols :when (:is_pk c)] (:column_name c)))
                                           :detail_fields (vec (take 6 (map :ref dims)))}
                                    time-dim (assoc :default_time_dimension time-dim)))
                        rels (for [c cols
                                   :let [[fs ft fc] (some-> (:fk_ref c) (str/split #"\." 3))
                                         target (by-name [fs ft])]
                                   :when (and target (not= target ds-ref))]
                               {:from ds-ref :to target :on [[(:column_name c) fc]] :cardinality "many_to_one"
                                :inferred (= "inferred" (get-in c [:profile :fk_source]))})]]
              {:dataset dataset :dimensions dims :relationships rels :skipped (when reused? {:ref ds-ref :reason "该表已建模"})}))]
    {:datasets (keep :dataset out)
     :dimensions (mapcat :dimensions out)
     :relationships (mapcat :relationships out)
     :measures (vec measures)
     :skipped (keep :skipped out)})))

(defn modeled-tables
  "{[schema table] 数据集 ref}: 该数据源下已建模 (未废弃) 的表。objects 为 :list-objects 的行。"
  [objects code]
  (into {} (for [o objects
                 :when (and (= "dataset" (:kind o)) (not= "deprecated" (:status o)))
                 :let [def (ws/->data (:definition o))]
                 :when (and (= code (:datasource def)) (= "table" (get-in def [:source :kind] "table")))]
             [[(get-in def [:source :schema]) (get-in def [:source :table])] (:ref o)])))

(defn retired-objects
  "以前生成后又废弃的数据集 (按表) 与维度 (按数据集 + 列), 同一张表有多个时取 ref 最短的。"
  [objects code]
  (let [dead (sort-by :ref #(compare %2 %1) (filter #(= "deprecated" (:status %)) objects))
        defs (map (fn [o] [o (ws/->data (:definition o))]) dead)]
    {:datasets (into {} (for [[o d] defs
                              :when (and (= "dataset" (:kind o)) (= code (:datasource d)) (= "table" (get-in d [:source :kind] "table")))]
                          [[(get-in d [:source :schema]) (get-in d [:source :table])] (:ref o)]))
     :dimensions (into {} (for [[o d] defs :when (= "dimension" (:kind o))]
                            [[(:dataset d) (:expr d)] (:ref o)]))}))

(defn bootstrap!
  "生成并写入草稿; 返回 {:created [{:kind :ref :label}] :inferred_relationships [...] :measures [...] :skipped [...]}。"
  [{:keys [query-fn] :as deps} user {:keys [datasource_id table_ids]}]
  (when (empty? table_ids)
    (throw (ex-info "请至少选择一张表" {:status 422 :code "bootstrap.empty"})))
  (let [d (ds/get-one deps datasource_id)
        tables (->> (ds/tables deps datasource_id nil) (filter #(some #{(:id %)} table_ids)) vec)
        _ (when (empty? tables) (throw (ex-info "所选表不存在, 请重新扫描" {:status 422 :code "bootstrap.empty"})))
        columns (group-by :table_id (ds/columns-of deps (map :id tables)))
        objects (query-fn :list-objects {:tenant_id ws/tenant-id :kind nil :q nil})
        existing (set (map :ref objects))
        modeled (modeled-tables objects (:code d))
        by-ref (into {} (map (juxt :ref identity)) objects)
        dead? #(= "deprecated" (:status (by-ref %)))
        {:keys [datasets dimensions relationships skipped measures]}
        (plan-drafts d tables columns existing modeled (retired-objects objects (:code d)))
        rel-objs (for [r relationships
                       :let [obj (assoc (dissoc r :inferred) :ref (ws/rel-ref r))]
                       :when (or (not (existing (:ref obj))) (dead? (:ref obj)))]
                   obj)
        ;; 新 ref 新建; 以前废弃的同一对象恢复为草稿 (保留 ref 与修改历史)
        create! (fn [kind obj]
                  (if (dead? (:ref obj))
                    (ws/update-object! query-fn (:id user) kind obj (:revision (by-ref (:ref obj))) "从 Schema 重新生成")
                    (ws/create-object! query-fn (:id user) kind obj))
                  {:kind kind :ref (:ref obj) :label (or (:label obj) (:ref obj))})
        created (vec (concat (map #(create! "dataset" %) datasets)
                             (map #(create! "dimension" %) dimensions)
                             (map #(create! "relationship" %) rel-objs)))]
    (query-fn :audit! {:tenant_id ws/tenant-id :actor_id (:id user) :action "semantic.bootstrap" :object_type "datasource"
                       :object_id (str datasource_id)
                       :detail (json/write-value-as-string {:tables (mapv :table_name tables) :created (mapv :ref created)})
                       :trace_id nil})
    {:created created
     :inferred_relationships (vec (for [r relationships :when (:inferred r)] (ws/rel-ref r)))
     :measures measures
     :skipped (vec skipped)}))
