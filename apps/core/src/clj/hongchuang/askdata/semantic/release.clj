(ns hongchuang.askdata.semantic.release
  "语义模型 Release 快照的加载与图查询 (01, 04 §2.2)。快照不可变, 按 release_id 缓存。"
  (:require
   [integrant.core :as ig]
   [jsonista.core :as json]))

(defn- ->data [x]
  (cond
    (string? x) (json/read-value x json/keyword-keys-object-mapper)
    (instance? org.postgresql.util.PGobject x) (->data (.getValue ^org.postgresql.util.PGobject x))
    :else x))

(defn index-model
  "把快照 JSON 建成便于查询的索引。"
  [release-id snapshot]
  (let [by-ref (fn [k] (into {} (map (juxt :ref identity)) (get snapshot k)))
        edges  (->> (:relationships snapshot)
                    (filter #(#{"many_to_one" "one_to_one" nil} (:cardinality %)))
                    (group-by :from))]
    {:release-id  release-id
     :snapshot    snapshot
     :datasources (into {} (map (juxt :code identity)) (:datasources snapshot))
     :datasets    (by-ref :datasets)
     :dimensions  (by-ref :dimensions)
     :metrics     (by-ref :metrics)
     :edges       edges}))

(defn has-ref? [model ref]
  (boolean (or (get-in model [:metrics ref]) (get-in model [:dimensions ref]) (get-in model [:datasets ref]))))

(defn label [model ref]
  (or (get-in model [:metrics ref :label]) (get-in model [:dimensions ref :label])
      (get-in model [:datasets ref :label]) ref))

(defn reachable?
  "from 数据集能否沿 N:1 关系到达 to 数据集。"
  [model from to]
  (loop [frontier #{from} seen #{from}]
    (cond
      (contains? seen to) true
      (empty? frontier) false
      :else (let [nxt (->> frontier
                           (mapcat #(get-in model [:edges %]))
                           (map :to)
                           (remove seen)
                           set)]
              (recur nxt (into seen nxt))))))

(defn atomic-metrics
  "把 ratio / derived 指标展开为 simple 指标。"
  [model ref]
  (let [m (get-in model [:metrics ref])]
    (case (:type m)
      "simple" [ref]
      "ratio" (distinct (mapcat #(atomic-metrics model %) [(:numerator m) (:denominator m)]))
      "derived" (distinct (mapcat #(atomic-metrics model %)
                                  (map second (re-seq #"\{(metric\.[a-z0-9_]+)\}" (:expr m)))))
      [])))

(defn plan-base-datasets
  "计划实际读取的基础数据集 (指标所在数据集, 或明细实体)。"
  [model plan]
  (if (= "detail_query" (:intent plan))
    [(get-in plan [:detail :entity])]
    (->> (:metrics plan)
         (mapcat #(atomic-metrics model (:ref %)))
         (map #(get-in model [:metrics % :measure :dataset]))
         distinct vec)))

(defn datasource-of [model ds]
  (get-in model [:datasets ds :datasource]))

(defn dim-dataset [model dim]
  (get-in model [:dimensions dim :dataset]))

;; ---------------------------------------------------------------- 组件
(defprotocol Releases
  (active-id [this tenant-id])
  (model-of [this release-id]))

(defrecord DbReleases [query-fn cache]
  Releases
  (active-id [_ tenant-id]
    (:release_id (query-fn :get-active-release {:tenant_id tenant-id})))
  (model-of [_ release-id]
    (or (get @cache release-id)
        (when-let [row (query-fn :get-release {:id release-id})]
          (let [m (index-model release-id (->data (:snapshot row)))]
            (swap! cache assoc release-id m)
            m)))))

(defmethod ig/init-key :askdata/releases [_ {:keys [query-fn]}]
  (->DbReleases query-fn (atom {})))
