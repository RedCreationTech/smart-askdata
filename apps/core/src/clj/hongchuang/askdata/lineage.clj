(ns hongchuang.askdata.lineage
  "按已授权的目录与发布快照构造相邻资产。对象的键包含类型，物理表还按数据源及 schema 消歧。"
  (:require [clojure.string :as str]))

(defn- node [kind row title identifier]
  (merge (select-keys row [:id :owner :at :revision :version :pipeline_revision :current :method :status])
         {:kind kind :name title :identifier identifier}))

(defn table-key [{:keys [datasource schema_name table_name]}]
  (let [value (pr-str [datasource schema_name table_name])]
    (.encodeToString (.withoutPadding (java.util.Base64/getUrlEncoder))
                     (.getBytes value java.nio.charset.StandardCharsets/UTF_8))))

(defn- ref-key [{:keys [datasource schema_name table]}]
  (mapv #(some-> % str/lower-case) [datasource schema_name table]))

(defn- find-table [index ref]
  (let [[ds schema table :as k] (ref-key ref)
        matches (if (seq schema) (get-in index [:exact k]) (get-in index [:short [ds table]]))]
    (if (= 1 (count matches))
      (:id (first matches))
      (when (str/blank? schema)
        (let [preferred (filter #(and (:default_schema %)
                                      (= (str/lower-case (:default_schema %)) (str/lower-case (or (:schema_name %) "")))) matches)]
          (when (= 1 (count preferred)) (:id (first preferred))))))))

(defn- steps [graph]
  (let [by-id (into {} (map (juxt :id identity)) (:nodes graph))
        parents (group-by :target (:edges graph))
        ordered (fn walk [id]
                  (conj (vec (mapcat #(walk (:source %)) (get parents id))) id))
        output (first (filter #(= "output" (:type %)) (:nodes graph)))]
    (for [id (distinct (ordered (:id output)))
          :let [s (by-id id)] :when s]
      {:id id :type (:type s) :parents (mapv :source (get parents id))
       :config (select-keys (:config s) [:condition :keys :order_by :expressions :columns :by :limit
                                         :group_by :metrics :how :left_key :right_key :datasource
                                         :schema_name :table :view_code])})))

(defn detail [{:keys [documents tables pipelines releases apis views]} kind id]
  (let [table-data (map #(assoc % :table (:table_name %) :id (table-key %)) tables)
        index {:exact (group-by ref-key table-data)
               :short (group-by (fn [r] (let [[ds _ t] (ref-key r)] [ds t])) table-data)}
        graphs (concat (map #(assoc % :kind "pipeline") pipelines) (map #(assoc % :kind "release") releases))
        docs (vals (group-by :id documents))
        all (concat
             (for [[d] docs] (node "document" (assoc d :at (:created_at d)) (:file_name d) (str "DOC-" (:id d))))
             (for [t table-data] (node "table" t (:table t) (str (:datasource t) "." (:schema_name t) "." (:table t))))
             (for [v views] (node "view" (assoc v :owner (:updated_by_name v) :at (:updated_at v)) (:name v) (:code v)))
             (for [p pipelines] (node "pipeline" p (:name p) (:code p)))
             (for [r releases] (node "release" r (str (:name r) " · v" (:version r)) (str "/api/open/v1/" (:slug r))))
             (for [a apis] (node "api" (assoc a :owner (:published_by_name a) :at (:published_at a))
                                 (:name a) (str "/api/open/v1/" (:slug a)))))
        nodes (into {} (map (fn [n] [[(:kind n) (:id n)] n])) all)
        focus [kind id]
        subject (or (nodes focus) (throw (ex-info "资产不存在或不可见" {:status 404 :code "lineage.not_found"})))
        writes (for [d documents :let [tid (find-table index (assoc d :table (:table_name d)))] :when tid]
                 [["document" (:id d)] ["table" tid] (str "写入 " (:inserted_rows d) " 行") (:imported_at d)])
        inputs (for [g graphs
                     ref (or (seq (:refs g)) (for [n (:nodes (:graph g)) :when (= "source" (:type n))] (:config n)))
                     :let [tid (find-table index ref)] :when tid]
                 [["table" tid] [(:kind g) (:id g)] "读取源表"])
        used-views (for [g graphs n (:nodes (:graph g)) :when (= "logical_view" (:type n))
                         :let [vid (get-in n [:config :view_id])] :when vid]
                     [["view" vid] [(:kind g) (:id g)] "采用视图快照"])
        published (for [r releases]
                    [["pipeline" (:pipeline_id r)] ["release" (:id r)]
                     (if-let [rev (:pipeline_revision r)] (str "发布自编排 r" rev) "发布自该编排（历史修订号未记录）")])
        serving (for [r releases]
                  [["release" (:id r)] ["api" (:api_id r)] (if (:current r) "当前生效" "历史发布")])
        neighbors (fn [edges direction]
                    (->> edges
                         (keep (fn [[a b label at]]
                                 (let [[self other] (if (= direction :up) [b a] [a b])]
                                   (when (and (= self focus) (nodes other))
                                     (assoc (nodes other) :relation label :event_at at)))))
                         distinct (sort-by (juxt :kind #(if (:current %) 0 1) #(- (or (:version %) 0)) :name :id)) vec))
        edges (concat writes inputs used-views published serving)
        g (some #(when (= focus [(:kind %) (:id %)]) (:graph %)) graphs)]
    (cond-> {:asset subject :upstream (neighbors edges :up) :downstream (neighbors edges :down)}
      g (assoc :steps (steps g) :params (or (some #(when (= "output" (:type %)) (get-in % [:config :params]))
                                                   (:nodes g)) [])))))
