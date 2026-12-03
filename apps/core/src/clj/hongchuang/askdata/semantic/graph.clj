(ns hongchuang.askdata.semantic.graph
  "知识图谱 (01 §3.8, 05 §2.5, 06 §3.5): 由语义对象自动生成, 只读。

  节点: 指标 / 维度 / 数据集 / 同义词。边 (rel):
    维度 —属于→ 数据集          数据集 —关联→ 数据集 (N:1)
    指标 —计算自→ 数据集        指标 —按时间→ 维度          指标 —口径过滤→ 维度
    指标 —分子/分母/引用→ 指标  指标 —可按…分析→ 维度 (analysis, 只在聚焦时展开)
    同义词 —同义/值别名/歧义→ 指标或维度"
  (:require
   [hongchuang.askdata.semantic.release :as rel]))

(def analysis-rel "可按…分析")

(defn- node [kind ref label extra] (merge {:id ref :kind kind :label (or label ref)} extra))
(defn- edge [s t r & [extra]] (merge {:source s :target t :rel r} extra))

(defn term-id [t] (str "term:" (:text t)))

(defn- metric-refs-in [expr] (distinct (map second (re-seq #"\{(metric\.[a-z0-9_]+)\}" (str expr)))))

(defn- atomic
  "展开为原子指标; 带 seen 防止工作区里尚未修复的循环引用导致死循环。"
  [model ref seen]
  (if (contains? seen ref)
    []
    (let [m (get-in model [:metrics ref])
          seen (conj seen ref)]
      (case (:type m)
        "simple" [ref]
        "ratio" (distinct (mapcat #(atomic model % seen) [(:numerator m) (:denominator m)]))
        "derived" (distinct (mapcat #(atomic model % seen) (metric-refs-in (:expr m))))
        []))))

(defn analysable-dims
  "指标可按哪些维度分析: 配了白名单用白名单; 否则取所有原子指标的数据集都能沿 N:1 关系到达的维度。"
  [model ref]
  (let [m (get-in model [:metrics ref])
        allowed (:allowed_dimensions m)]
    (if (sequential? allowed)
      (filter #(get-in model [:dimensions %]) allowed)
      (let [bases (->> (atomic model ref #{}) (keep #(get-in model [:metrics % :measure :dataset])) distinct)]
        (if (empty? bases)
          []
          (for [[dref d] (:dimensions model)
                :when (every? #(rel/reachable? model % (:dataset d)) bases)]
            dref))))))

(defn build
  "快照 → 完整图 {:nodes :edges :dangling}。dangling: 端点不存在的边 (例如同义词指向已删除的指标)。"
  [snap]
  (let [model (rel/index-model 0 snap)
        nodes (concat
               (for [d (:datasets snap)] (node "dataset" (:ref d) (:label d) {:datasource (:datasource d)}))
               (for [d (:dimensions snap)] (node "dimension" (:ref d) (:label d) {:type (:type d) :dataset (:dataset d)}))
               (for [m (:metrics snap)] (node "metric" (:ref m) (:label m) {:type (:type m) :definition (:definition_text m)}))
               (for [e (:entities snap)] (node "entity" (:ref e) (:label e)
                                                {:datasets (:datasets e) :provenance (:provenance e)}))
               (for [a (:actions snap)] (node "action" (:ref a) (:label a)
                                              {:type (:kind a) :description (:description a)}))
               (for [t (:terms snap)] (node "term" (term-id t) (:text t) {:term_kind (:kind t)})))
        edges (concat
               (for [d (:dimensions snap)] (edge (:ref d) (:dataset d) "属于"))
               (for [r (:relationships snap)] (edge (:from r) (:to r) "关联" {:cardinality (:cardinality r)}))
               (for [e (:entities snap) d (:datasets e)]
                 (edge (:ref e) d "映射到" {:provenance (:provenance e)}))
               (for [r (:entity_relationships snap)]
                 (edge (:from r) (:to r) (or (:label r) "业务关联")
                       {:ref (:ref r) :cardinality (:cardinality r) :via (:via r) :provenance (:provenance r)}))
               (for [a (:actions snap)]
                 (edge (:ref a) (:entity a) "作用于" {:action_kind (:kind a)}))
               (for [a (:actions snap) :when (:metric a)]
                 (edge (:ref a) (:metric a) "使用指标"))
               (mapcat (fn [m]
                         (let [ref (:ref m)]
                           (case (:type m)
                             "simple" (concat [(edge ref (get-in m [:measure :dataset]) "计算自")]
                                              (when (:time_dimension m) [(edge ref (:time_dimension m) "按时间")])
                                              (for [f (:filters m)] (edge ref (:ref f) "口径过滤")))
                             "ratio" [(edge ref (:numerator m) "分子") (edge ref (:denominator m) "分母")]
                             "derived" (for [x (metric-refs-in (:expr m))] (edge ref x "引用"))
                             [])))
                       (:metrics snap))
               (for [m (:metrics snap) d (analysable-dims model (:ref m))]
                 (edge (:ref m) d analysis-rel {:analysis true}))
               (mapcat (fn [t]
                         (let [tg (:target t) id (term-id t)]
                           (case (:kind t)
                             "synonym" [(edge id tg "同义")]
                             "value_alias" [(edge id (:dim tg) "值别名" {:values (:values tg)})]
                             "ambiguous" (for [x tg] (edge id x "歧义"))
                             [])))
                       (:terms snap)))
        ids (set (map :id nodes))
        {ok true bad false} (group-by #(boolean (and (ids (:source %)) (ids (:target %)))) edges)]
    {:nodes (vec nodes) :edges (vec ok) :dangling (vec bad)}))

(defn- neighbours [edges id]
  (keep #(cond (= id (:source %)) (:target %) (= id (:target %)) (:source %)) edges))

(defn view
  "按需裁剪:
   - 无 focus: 全景 = 除同义词 (terms? 为 true 时保留) 外的全部节点, 不含 “可按…分析” 边 (否则几乎两两相连)。
   - 有 focus: 从 focus 出发沿结构边 (含同义词) 走 depth 步; 再补上与 focus 直接相连的 “可按…分析” 边。"
  [{:keys [nodes edges]} {:keys [focus depth terms?] :or {depth 1}}]
  (let [by-id (into {} (map (juxt :id identity)) nodes)
        structural (remove :analysis edges)]
    (cond
      (and focus (not (by-id focus))) {:focus focus :nodes [] :edges []}
      focus
      (let [reach (loop [frontier #{focus} seen #{focus} d 0]
                    (if (or (>= d depth) (empty? frontier))
                      seen
                      (let [nxt (set (remove seen (mapcat #(neighbours structural %) frontier)))]
                        (recur nxt (into seen nxt) (inc d)))))
            analysis (filter #(and (:analysis %) (or (= focus (:source %)) (= focus (:target %)))) edges)
            keep-ids (into reach (mapcat (juxt :source :target) analysis))]
        {:focus focus
         :nodes (vec (keep by-id keep-ids))
         :edges (vec (concat (filter #(and (keep-ids (:source %)) (keep-ids (:target %))) structural) analysis))})
      :else
      (let [keep? (fn [n] (or terms? (not= "term" (:kind n))))
            ids (set (map :id (filter keep? nodes)))]
        {:nodes (vec (filter keep? nodes))
         :edges (vec (filter #(and (ids (:source %)) (ids (:target %))) structural))}))))

(defn health
  "“业务说法是否都有归宿”: 孤立节点、悬空同义词、没有任何业务说法 (同义词) 的指标。"
  [{:keys [nodes edges dangling]}]
  (let [structural (remove :analysis edges)
        linked (set (mapcat (juxt :source :target) structural))
        termed (set (keep #(when (and (= "同义" (:rel %))) (:target %)) edges))]
    {:counts (frequencies (map :kind nodes))
     :edges (count edges)
     :isolated (vec (for [n nodes :when (and (not (linked (:id n))) (not= "term" (:kind n)))] (select-keys n [:id :kind :label])))
     :dangling_terms (vec (for [e dangling :when (.startsWith ^String (:source e) "term:")] (select-keys e [:source :target :rel])))
     :metrics_without_synonyms (vec (for [n nodes :when (and (= "metric" (:kind n)) (not (termed (:id n))))] (select-keys n [:id :label])))}))
