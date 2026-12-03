(ns hongchuang.askdata.semantic.workspace
  "语义工作区 (01 §4): 对象草稿的读写、快照组装、发布前本地校验、与已发布版本的差异。

  工作区 = sm_object (数据集/关系/维度/指标) + sm_term (同义词) + datasource 表。
  发布 = 把工作区组装成快照写入 model_release (不可变), 再切换 tenant_active_release。"
  (:require
   [clojure.set :as set]
   [clojure.string :as str]
   [hongchuang.askdata.plan.sign :as sign]
   [jsonista.core :as json]
   [malli.core :as m]
   [malli.error :as me]))

(def tenant-id 1)

(def kinds {"dataset" {:prefix "ds." :key :datasets}
            "dimension" {:prefix "dim." :key :dimensions}
            "metric" {:prefix "metric." :key :metrics}
            "relationship" {:prefix "rel." :key :relationships}
            "entity" {:prefix "entity." :key :entities}
            "entity_relationship" {:prefix "ontrel." :key :entity_relationships}
            "action" {:prefix "action." :key :actions}})

(defn- ->json [x] (json/write-value-as-string x))

(defn ->data [x]
  (cond
    (nil? x) nil
    (string? x) (json/read-value x json/keyword-keys-object-mapper)
    (instance? org.postgresql.util.PGobject x) (->data (.getValue ^org.postgresql.util.PGobject x))
    :else x))

(defn- pg-array [xs]
  (str "{" (str/join "," (map #(str "\"" (str/replace (str %) "\"" "\\\"") "\"") xs)) "}"))

(defn- short-name [ref] (second (str/split ref #"\." 2)))

(defn rel-ref [{:keys [from to role]}]
  (str "rel." (short-name from) "__" (short-name to) (when role (str "__" role))))

;; ---------------------------------------------------------------- 结构校验 (编辑器入参)
(def Ref-re #"^[a-z]+\.[a-z][a-z0-9_]*$")
(def FilterSchema
  [:map [:ref [:re #"^dim\.[a-z][a-z0-9_]*$"]]
   [:op [:enum "=" "!=" "in" "not_in" ">" ">=" "<" "<=" "between" "like" "is_null" "not_null"]]
   [:values {:optional true} [:vector :any]]])

(def MetricSchema
  [:map
   [:ref [:re #"^metric\.[a-z][a-z0-9_]*$"]]
   [:label [:string {:min 1 :max 60}]]
   [:type [:enum "simple" "ratio" "derived"]]
   [:measure {:optional true} [:maybe [:map [:dataset [:re #"^ds\."]]
                                       [:agg [:enum "sum" "count" "count_distinct" "avg" "min" "max"]]
                                       [:expr [:string {:min 1 :max 500}]]]]]
   [:filters {:optional true} [:vector FilterSchema]]
   [:time_dimension {:optional true} [:maybe [:re #"^dim\."]]]
   [:numerator {:optional true} [:maybe [:re #"^metric\."]]]
   [:denominator {:optional true} [:maybe [:re #"^metric\."]]]
   [:expr {:optional true} [:maybe :string]]
   [:additivity {:optional true} [:enum "additive" "semi_additive" "non_additive"]]
   [:allowed_dimensions {:optional true} [:or [:= "reachable"] [:vector [:re #"^dim\."]]]]
   [:format {:optional true} [:map [:unit {:optional true} :string] [:decimals {:optional true} :int]
                              [:scale {:optional true} :string]]]
   [:owner {:optional true} [:maybe :string]]
   [:tags {:optional true} [:vector :string]]
   [:definition_text {:optional true} [:maybe :string]]])

(def DimensionSchema
  [:map [:ref [:re #"^dim\.[a-z][a-z0-9_]*$"]] [:label [:string {:min 1}]] [:dataset [:re #"^ds\."]]
   [:expr [:string {:min 1 :max 300}]] [:type [:enum "categorical" "time" "numeric" "boolean" "geo"]]
   [:sensitive {:optional true} [:enum "none" "mask" "deny"]]])

(def EntitySchema
  [:map
   [:ref [:re #"^entity\.[a-z][a-z0-9_]*$"]]
   [:label [:string {:min 1 :max 60}]]
   ;; 关系库推导的实体必须有数据集; 图挖掘发现的实体改带 :graph (数据源编码 + 节点标签)
   [:datasets {:optional true} [:vector [:re #"^ds\."]]]
   [:graph {:optional true} [:map [:datasource [:string {:min 1}]] [:node_label [:string {:min 1}]]]]
   [:identity {:optional true} [:vector [:re #"^dim\."]]]
   [:attributes {:optional true} [:vector [:re #"^dim\."]]]
   [:description {:optional true} [:maybe :string]]
   [:provenance {:optional true} [:map-of :keyword :any]]])

(def EntityRelationshipSchema
  [:map
   [:ref [:re #"^ontrel\.[a-z][a-z0-9_]*$"]]
   [:label [:string {:min 1 :max 60}]]
   [:from [:re #"^entity\."]]
   [:to [:re #"^entity\."]]
   [:cardinality [:enum "many_to_one" "one_to_many" "one_to_one" "many_to_many"]]
   [:via {:optional true} [:maybe [:re #"^rel\."]]]
   [:provenance {:optional true} [:map-of :keyword :any]]])

(def ActionSchema
  [:map
   [:ref [:re #"^action\.[a-z][a-z0-9_]*$"]]
   [:label [:string {:min 1 :max 60}]]
   [:entity [:re #"^entity\."]]
   [:kind [:enum "query" "alert" "dispatch"]]
   [:metric {:optional true} [:maybe [:re #"^metric\."]]]
   [:pipeline_id {:optional true} [:maybe :int]]
   [:params {:optional true} [:map-of :keyword :any]]
   [:description {:optional true} [:maybe :string]]])

(def schemas {"metric" MetricSchema
              "dimension" DimensionSchema
              "entity" EntitySchema
              "entity_relationship" EntityRelationshipSchema
              "action" ActionSchema})

(defn shape-errors
  "编辑器提交的对象结构错误 (Malli)。未定义 schema 的类型只检查 ref 前缀。"
  [kind obj]
  (let [prefix (get-in kinds [kind :prefix])]
    (cond
      (nil? prefix) [{:code "object.kind" :message (str "未知对象类型 " kind)}]
      (not (and (string? (:ref obj)) (str/starts-with? (:ref obj) prefix) (re-matches Ref-re (:ref obj))))
      [{:code "object.ref" :message (str "ref 必须形如 " prefix "snake_case")}]
      :else
      (if-let [s (schemas kind)]
        (if-let [ex (m/explain s obj)]
          [{:code "object.schema" :message (pr-str (me/humanize ex))}]
          [])
        []))))

;; ---------------------------------------------------------------- 读取与快照
(defn- row->object [row]
  (let [d (->data (:definition row))]
    (assoc d ::kind (:kind row) ::status (:status row) ::revision (:revision row) ::updated_at (:updated_at row))))

(defn clean [obj] (into {} (remove (fn [[k _]] (= (namespace k) (namespace ::x)))) obj))

(defn load-objects [query-fn]
  (mapv row->object (query-fn :list-objects {:tenant_id tenant-id :kind nil :q nil})))

(defn load-terms [query-fn]
  (mapv (fn [t] {:id (:id t) :text (:text t) :kind (:kind t) :target (->data (:target t))})
        (query-fn :list-terms {:tenant_id tenant-id})))

(defn snapshot
  "把工作区组装为 Release 快照结构 (与 demo/semantic_model.json 一致, 不含 security 段)。"
  ([query-fn] (snapshot query-fn nil))
  ([query-fn {:keys [override notes]}]
   (let [objs (->> (load-objects query-fn) (remove #(= "deprecated" (::status %))))
         objs (if override
                (conj (vec (remove #(= (:ref %) (:ref override)) objs)) override)
                objs)
         by-kind (group-by #(or (::kind %) (some (fn [[k {:keys [prefix]}]] (when (str/starts-with? (:ref %) prefix) k)) kinds)) objs)
         pick (fn [k] (vec (sort-by :ref (map clean (get by-kind k)))))]
     {:release {:protocol "1.0" :notes notes}
      :datasources (mapv (fn [d] {:code (:code d) :name (:name d) :type (:type d) :conn (->data (:conn d))
                                  :max_rows (:max_rows d) :timeout_ms (:timeout_ms d)})
                         (query-fn :list-datasources {:tenant_id tenant-id}))
      :datasets (pick "dataset")
      :relationships (pick "relationship")
      :dimensions (pick "dimension")
      :metrics (pick "metric")
      :entities (pick "entity")
      :entity_relationships (pick "entity_relationship")
      :actions (pick "action")
      :terms (mapv #(dissoc % :id) (load-terms query-fn))})))

;; ---------------------------------------------------------------- 本地校验 (引用完整性 / 循环)
(defn- metric-deps [m]
  (case (:type m)
    "ratio" (remove nil? [(:numerator m) (:denominator m)])
    "derived" (map second (re-seq #"\{(metric\.[a-z0-9_]+)\}" (str (:expr m))))
    []))

(defn local-errors
  "发布前 Core 侧校验 (01 §4 清单 1/5 与引用完整性)。返回 [{:ref :code :message}]。"
  [snap]
  (let [ids (fn [k] (set (map :ref (get snap k))))
        ds (ids :datasets) dims (ids :dimensions) metrics (ids :metrics)
        entities (ids :entities)
        rel-refs (set (map rel-ref (:relationships snap)))
        dim-type (into {} (map (juxt :ref :type)) (:dimensions snap))
        err (fn [ref code msg] {:ref ref :code code :message msg})
        dup (for [k [:datasets :dimensions :metrics] :let [refs (map :ref (get snap k))]
                  [r n] (frequencies refs) :when (> n 1)]
              (err r "model.duplicate_ref" "ref 重复"))
        ds-src (into {} (map (juxt :ref :datasource)) (:datasets snap))
        rels (concat
              (for [r (:relationships snap), side [:from :to] :when (not (ds (get r side)))]
                (err (rel-ref r) "model.unknown_ref" (str "关系引用了不存在的数据集 " (get r side))))
              ;; 两张表不在同一个库, 编译器无法在一条 SQL 里关联 (关系图上同样标红)
              (for [r (:relationships snap)
                    :let [a (ds-src (:from r)) b (ds-src (:to r))]
                    :when (and a b (not= a b))]
                (err (rel-ref r) "model.cross_datasource" (str "关系跨数据源 (" a " → " b "), 无法在一条 SQL 里关联"))))
        dim-errs (for [d (:dimensions snap) :when (not (ds (:dataset d)))]
                   (err (:ref d) "model.unknown_ref" (str "维度所在数据集不存在: " (:dataset d))))
        metric-errs
        (for [m (:metrics snap)
              e (concat
                 (case (:type m)
                   "simple" (concat
                             (when-not (ds (get-in m [:measure :dataset])) [["model.unknown_ref" "度量的数据集不存在"]])
                             (when (str/blank? (get-in m [:measure :expr])) [["model.invalid" "度量表达式不能为空"]]))
                   "ratio" (for [k [:numerator :denominator] :when (not (metrics (get m k)))]
                             ["model.unknown_ref" (str (name k) " 指标不存在: " (get m k))])
                   "derived" (concat (when (str/blank? (:expr m)) [["model.invalid" "派生表达式不能为空"]])
                                     (for [r (metric-deps m) :when (not (metrics r))]
                                       ["model.unknown_ref" (str "派生表达式引用了不存在的指标 " r)]))
                   [["model.invalid" (str "未知指标类型 " (:type m))]])
                 (for [f (:filters m) :when (not (dims (:ref f)))]
                   ["model.unknown_ref" (str "口径过滤引用了不存在的维度 " (:ref f))])
                 (when-let [td (:time_dimension m)]
                   (cond (not (dims td)) [["model.unknown_ref" (str "时间维度不存在 " td)]]
                         (not= "time" (dim-type td)) [["model.invalid" (str td " 不是时间维度")]]))
                 (when (sequential? (:allowed_dimensions m))
                   (for [d (:allowed_dimensions m) :when (not (dims d))]
                     ["model.unknown_ref" (str "可用维度不存在 " d)])))]
          (apply err (:ref m) e))
        entity-errs
        (concat
         ;; 实体必须有物理落点: 关系库数据集, 或图挖掘登记的 Neo4j 标签 (指标5 加分项 5-C1)
         (for [e (:entities snap)
               :when (and (empty? (:datasets e)) (not (get-in e [:graph :datasource])))]
           (err (:ref e) "ontology.no_source" "实体既没有映射数据集, 也没有图来源 (graph.datasource + node_label)"))
         (for [e (:entities snap)
               ref (concat (:datasets e) (:identity e) (:attributes e))
               :when (not (or (ds ref) (dims ref)))]
           (err (:ref e) "ontology.unknown_ref" (str "实体引用不存在: " ref)))
         (for [r (:entity_relationships snap)
               ref [(:from r) (:to r)]
               :when (not (entities ref))]
           (err (:ref r) "ontology.unknown_entity" (str "实体关系端点不存在: " ref)))
         (for [r (:entity_relationships snap)
               :when (and (:via r) (not (rel-refs (:via r))))]
           (err (:ref r) "ontology.unknown_relation" (str "实体关系引用的语义关系不存在: " (:via r))))
         (for [a (:actions snap)
               [code message] (concat
                               (when-not (entities (:entity a))
                                 [["ontology.unknown_entity" (str "动作实体不存在: " (:entity a))]])
                               (when (and (:metric a) (not (metrics (:metric a))))
                                 [["ontology.unknown_metric" (str "动作指标不存在: " (:metric a))]]))]
           (err (:ref a) code message)))
        cycles (let [deps (into {} (map (juxt :ref metric-deps)) (:metrics snap))
                     visit (fn visit [path r]
                             (cond (some #{r} path) [(conj path r)]
                                   :else (mapcat #(visit (conj path r) %) (get deps r))))]
                 (for [m (:metrics snap) :let [c (first (visit [] (:ref m)))] :when c]
                   (err (:ref m) "model.cycle" (str "指标循环引用: " (str/join " → " c)))))
        term-errs (for [t (:terms snap)
                        :let [tg (:target t)
                              refs (cond (string? tg) [tg] (map? tg) [(:dim tg)] (sequential? tg) tg)]
                        r refs :when (not (or (ds r) (dims r) (metrics r) (entities r)))]
                    (err (str "term:" (:text t)) "model.unknown_ref" (str "同义词“" (:text t) "”指向不存在的对象 " r)))]
    (vec (concat dup rels dim-errs metric-errs entity-errs (distinct cycles) term-errs))))

;; ---------------------------------------------------------------- 差异
(defn- keyed [k items]
  (into {} (map (fn [x] [(if (= k :relationships) [(:from x) (:to x) (:role x)] (:ref x)) (dissoc x :ref)]))
        items))

(defn diff
  "对象级差异: {:added [...] :removed [...] :changed [...]}; 每项 {:kind :ref :label}。"
  [old new]
  (let [entries (for [[kind {:keys [key]}] kinds
                      :let [a (keyed key (get old key)) b (keyed key (get new key))
                            label (fn [id m] {:kind kind :ref (if (vector? id) (rel-ref {:from (first id) :to (second id)}) id)
                                              :label (or (:label m) (if (vector? id) (str (first id) " → " (second id)) id))})]]
                  {:added (for [[id m] b :when (not (contains? a id))] (label id m))
                   :removed (for [[id m] a :when (not (contains? b id))] (label id m))
                   :changed (for [[id m] b :when (and (contains? a id) (not= m (get a id)))] (label id m))})
        term-key (fn [t] [(:text t) (:target t)])
        ta (set (map term-key (:terms old))) tb (set (map term-key (:terms new)))]
    {:added (vec (concat (mapcat :added entries)
                         (for [[text _] (set/difference tb ta)] {:kind "term" :ref (str "term:" text) :label text})))
     :removed (vec (concat (mapcat :removed entries)
                           (for [[text _] (set/difference ta tb)] {:kind "term" :ref (str "term:" text) :label text})))
     :changed (vec (mapcat :changed entries))}))

(defn field-diff
  "两个对象定义的字段级差异 [{:path \"measure.expr\" :before :after}]; 嵌套的 map 逐层展开, 数组整体比较。"
  ([a b] (field-diff [] a b))
  ([prefix a b]
   (vec (for [k (sort (distinct (concat (keys a) (keys b))))
              :let [x (get a k) y (get b k) path (conj prefix (name k))]
              :when (not= x y)
              d (if (and (map? x) (map? y))
                  (field-diff path x y)
                  [{:path (str/join "." path) :before x :after y}])]
          d))))

(defn diff-detail
  "版本对比: 与 diff 相同的对象级增删改, 修改的对象附带字段级差异 :fields; 新增/删除的对象附带定义 :definition。"
  [old new]
  (let [d (diff old new)
        by (fn [snap] (into {} (for [[_ {:keys [key]}] kinds x (get snap key)]
                                 [(if (= key :relationships) (rel-ref x) (:ref x)) x])))
        a (by old) b (by new)
        terms (fn [snap] (into {} (map (juxt #(str "term:" (:text %)) identity)) (:terms snap)))
        ta (terms old) tb (terms new)]
    {:added (mapv #(assoc % :definition (or (b (:ref %)) (tb (:ref %)))) (:added d))
     :removed (mapv #(assoc % :definition (or (a (:ref %)) (ta (:ref %)))) (:removed d))
     :changed (mapv #(assoc % :fields (field-diff (dissoc (a (:ref %)) :ref) (dissoc (b (:ref %)) :ref))) (:changed d))}))

(defn used-by
  "哪些指标 / 同义词引用了 ref。"
  [snap ref]
  {:metrics (vec (for [m (:metrics snap)
                       :when (or (some #{ref} (metric-deps m))
                                 (= ref (get-in m [:measure :dataset]))
                                 (= ref (:time_dimension m))
                                 (some #(= ref (:ref %)) (:filters m)))]
                   {:ref (:ref m) :label (:label m)}))
   :terms (vec (for [t (:terms snap)
                     :let [tg (:target t)]
                     :when (or (= tg ref) (= (:dim tg) ref) (and (sequential? tg) (some #{ref} tg)))]
                 (:text t)))})

;; ---------------------------------------------------------------- 写入
(defn- object-row [kind obj user-id status]
  {:tenant_id tenant-id :kind kind :ref (:ref obj) :label (or (:label obj) (:ref obj))
   :definition (->json (clean obj)) :description (:definition_text obj) :owner (:owner obj)
   :tags (pg-array (:tags obj [])) :status status :updated_by user-id})

(defn create-object! [query-fn user-id kind obj]
  (when (query-fn :get-object {:tenant_id tenant-id :ref (:ref obj)})
    (throw (ex-info (str "ref 已存在: " (:ref obj)) {:code "object.conflict" :status 409})))
  (let [{:keys [id revision]} (query-fn :insert-object! (object-row kind obj user-id "draft"))]
    (query-fn :insert-object-history! {:object_id id :revision revision :definition (->json (clean obj))
                                       :changed_by user-id :change_note "新建"})
    {:ref (:ref obj) :revision revision}))

(defn update-object! [query-fn user-id kind obj revision note]
  (let [rows (query-fn :update-object! (assoc (object-row kind obj user-id "draft") :revision revision))]
    (if-let [{:keys [id revision]} (first rows)]
      (do (query-fn :insert-object-history! {:object_id id :revision revision :definition (->json (clean obj))
                                             :changed_by user-id :change_note note})
          {:ref (:ref obj) :revision revision})
      (throw (ex-info "对象已被其他人修改, 请刷新后再保存" {:code "object.revision_conflict" :status 409})))))

(defn deprecate! [query-fn user-id ref revision]
  (let [row (query-fn :get-object {:tenant_id tenant-id :ref ref})
        obj (->data (:definition row))
        rows (query-fn :update-object! (assoc (object-row (:kind row) obj user-id "deprecated") :revision revision))]
    (when-not (seq rows)
      (throw (ex-info "对象已被其他人修改, 请刷新后再操作" {:code "object.revision_conflict" :status 409})))
    (let [{:keys [id revision]} (first rows)]
      (query-fn :insert-object-history! {:object_id id :revision revision :definition (->json (clean obj))
                                         :changed_by user-id :change_note "废弃"}))
    {:ref ref :revision (:revision (first rows))
     :terms_removed (query-fn :delete-terms-for-target! {:tenant_id tenant-id :ref ref})}))

(defn import-snapshot!
  "把快照导入空工作区 (Demo 初始化用)。已有对象时不覆盖。"
  [query-fn snap user-id]
  (when (zero? (:n (query-fn :count-objects {:tenant_id tenant-id})))
    (doseq [[kind {:keys [key]}] kinds
            obj (get snap key)
            :let [obj (if (= kind "relationship") (assoc obj :ref (rel-ref obj)) obj)]]
      (query-fn :insert-object! (object-row kind obj user-id "ready")))
    (doseq [t (:terms snap)]
      (query-fn :insert-term! {:tenant_id tenant-id :text (:text t) :kind (:kind t) :target (->json (:target t))
                               :source "import" :created_by user-id}))
    true))

(defn snapshot-hash [snap] (sign/sha256 (sign/canonical-json snap)))
