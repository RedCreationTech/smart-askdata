(ns hongchuang.askdata.model.form
  "指标编辑器的纯函数: 表单 ⇄ 定义、类型切换、本地校验、分组。与服务端 workspace/MetricSchema 保持一致,
  本地校验只做即时提示, 最终以服务端校验为准。"
  (:require
   [clojure.string :as str]))

(def types
  [["simple" "原子指标" "一个度量 + 口径过滤"]
   ["ratio" "比率指标" "分子 ÷ 分母"]
   ["derived" "派生指标" "指标间算术"]])

(def aggs [["sum" "求和 sum"] ["count" "计数 count"] ["count_distinct" "去重计数 count_distinct"]
           ["avg" "平均 avg"] ["min" "最小 min"] ["max" "最大 max"]])

(def additivities [["additive" "可加"] ["semi_additive" "半可加 (时间上不可加)"] ["non_additive" "不可加"]])

(def filter-ops [["in" "属于"] ["not_in" "不属于"] ["=" "="] ["!=" "≠"] [">" ">"] [">=" "≥"] ["<" "<"] ["<=" "≤"]
                 ["between" "介于"] ["like" "包含"] ["is_null" "为空"] ["not_null" "不为空"]])

(def no-value-ops #{"is_null" "not_null"})

(def time-presets [["this_year" "今年"] ["last_month" "上个月"] ["last_quarter" "上季度"]
                   ["last_12_months" "近 12 个月"] ["last_year" "去年"]])

(def grains [["" "不分时间"] ["month" "按月"] ["quarter" "按季"] ["week" "按周"] ["day" "按日"] ["year" "按年"]])

(def common-keys [:ref :label :type :additivity :allowed_dimensions :format :owner :tags :definition_text])

(def type-keys {"simple" [:measure :filters :time_dimension]
                "ratio" [:numerator :denominator]
                "derived" [:expr]})

(defn blank-metric []
  {:ref "metric." :label "" :type "simple"
   :measure {:dataset "" :agg "sum" :expr ""} :filters [] :time_dimension ""
   :additivity "additive" :format {:unit "" :decimals 2} :owner "" :tags [] :definition_text ""})

(defn switch-type
  "切换类型: 保留公共字段, 类型专属字段取已有值或默认值。"
  [m t]
  (let [defaults {"simple" {:measure {:dataset "" :agg "sum" :expr ""} :filters [] :time_dimension ""}
                  "ratio" {:numerator "" :denominator "" :additivity "non_additive"}
                  "derived" {:expr ""}}
        base (select-keys m common-keys)
        own (select-keys m (type-keys t))]
    (merge (defaults t) base own {:type t}
           (when (= "ratio" t) {:additivity "non_additive"}))))

(defn- blank->nil [v] (if (and (string? v) (str/blank? v)) nil v))

(defn parse-values
  "\"a, b，c\" → [\"a\" \"b\" \"c\"]"
  [s]
  (->> (str/split (str s) #"[,，、]") (map str/trim) (remove str/blank?) vec))

(defn- clean-filter [{:keys [ref op values]}]
  (cond-> {:ref ref :op op}
    (not (no-value-ops op)) (assoc :values (vec (if (string? values) (parse-values values) values)))))

(defn ->definition
  "表单 → 提交给服务端的定义: 去掉空值、只保留当前类型相关字段。"
  [m]
  (let [t (:type m)
        fmt (let [{:keys [unit decimals scale]} (:format m)
                  d (cond (number? decimals) decimals
                          (and (string? decimals) (re-matches #"\d+" decimals)) (js/parseInt decimals)
                          :else nil)]
              (cond-> {}
                (not (str/blank? unit)) (assoc :unit (str/trim unit))
                d (assoc :decimals d)
                (not (str/blank? scale)) (assoc :scale scale)))
        tags (->> (if (string? (:tags m)) (parse-values (:tags m)) (:tags m)) (map str/trim) (remove str/blank?) vec)
        base (cond-> {:ref (str/trim (str (:ref m))) :label (str/trim (str (:label m))) :type t}
               (:additivity m) (assoc :additivity (:additivity m))
               (seq fmt) (assoc :format fmt)
               (blank->nil (:owner m)) (assoc :owner (str/trim (:owner m)))
               (seq tags) (assoc :tags tags)
               (blank->nil (:definition_text m)) (assoc :definition_text (str/trim (:definition_text m)))
               (vector? (:allowed_dimensions m)) (assoc :allowed_dimensions (vec (:allowed_dimensions m))))]
    (case t
      "simple" (cond-> (assoc base
                              :measure (-> (:measure m) (select-keys [:dataset :agg :expr]) (update :expr #(str/trim (str %))))
                              :filters (->> (:filters m) (remove #(str/blank? (:ref %))) (mapv clean-filter)))
                 (blank->nil (:time_dimension m)) (assoc :time_dimension (:time_dimension m)))
      "ratio" (assoc base :numerator (:numerator m) :denominator (:denominator m))
      "derived" (assoc base :expr (str/trim (str (:expr m))))
      base)))

(defn derived-refs
  "派生表达式里 {metric.x} 引用的指标。"
  [expr]
  (vec (distinct (map second (re-seq #"\{(metric\.[a-z0-9_]+)\}" (str expr))))))

(defn local-errors
  "即时校验。metric-refs: 可引用的指标 ref 集合。返回 {字段 消息}。"
  [m metric-refs]
  (let [d (->definition m)
        ref (:ref d)]
    (cond-> {}
      (not (re-matches #"^metric\.[a-z][a-z0-9_]*$" ref))
      (assoc :ref "ref 形如 metric.snake_case, 只能用小写字母、数字和下划线")
      (str/blank? (:label d)) (assoc :label "请填写名称")
      (and (= "simple" (:type d)) (str/blank? (get-in d [:measure :dataset]))) (assoc :dataset "请选择数据集")
      (and (= "simple" (:type d)) (str/blank? (get-in d [:measure :expr]))) (assoc :measure-expr "请填写度量表达式")
      (and (= "simple" (:type d)) (some #(and (not (no-value-ops (:op %))) (empty? (:values %))) (:filters d)))
      (assoc :filters "口径过滤需要填写取值")
      (and (= "ratio" (:type d)) (str/blank? (:numerator d))) (assoc :numerator "请选择分子")
      (and (= "ratio" (:type d)) (str/blank? (:denominator d))) (assoc :denominator "请选择分母")
      (and (= "ratio" (:type d)) (some #{ref} [(:numerator d) (:denominator d)])) (assoc :numerator "不能引用自身")
      (and (= "derived" (:type d)) (empty? (derived-refs (:expr d)))) (assoc :expr "用 {metric.xxx} 引用至少一个指标")
      (and (= "derived" (:type d)) (some #{ref} (derived-refs (:expr d)))) (assoc :expr "不能引用自身")
      (and (= "derived" (:type d)) (seq (remove (conj (set metric-refs) ref) (derived-refs (:expr d)))))
      (assoc :expr (str "未知指标: " (str/join "、" (remove (conj (set metric-refs) ref) (derived-refs (:expr d))))))
      (and (= "derived" (:type d)) (re-find #"(?i)\b(select|from|where|union|;)\b|;" (str (:expr d))))
      (assoc :expr "只允许指标引用、常数与 + − × ÷ 括号"))))

(defn dirty? [original form]
  (not= (->definition original) (->definition form)))

(defn grouped
  "列表按首个标签分组, 组内按名称排序; 无标签归入 其他。"
  [items]
  (->> items
       (group-by #(or (first (:tags %)) "其他"))
       (sort-by (fn [[tag xs]] [(= tag "其他") (- (count xs)) tag]))
       (mapv (fn [[tag xs]] [tag (vec (sort-by :label xs))]))))

(defn matches? [q {:keys [label ref tags]} synonyms]
  (let [q (str/lower-case (str/trim (str q)))]
    (or (str/blank? q)
        (some #(str/includes? (str/lower-case (str %)) q) (concat [label ref] tags synonyms)))))

(defn preview-dimensions
  "试算可选维度: 原子指标只列出从度量数据集可达的维度; 白名单优先。"
  [m {:keys [dimensions reachable]}]
  (let [allowed (:allowed_dimensions m)
        ds (get-in m [:measure :dataset])
        reach (set (get reachable (keyword ds) (get reachable ds)))]
    (cond
      (vector? allowed) (filter #(some #{(:ref %)} allowed) dimensions)
      (and (= "simple" (:type m)) (seq reach)) (filter #(reach (:dataset %)) dimensions)
      :else dimensions)))

(defn with-formats
  "试算结果列上补全指标格式 (AI Plane 返回的列不带格式)。"
  [result metric]
  (update result :columns (fn [cs] (mapv #(if (= (:ref %) (:ref metric)) (assoc % :format (:format metric)) %) cs))))

(defn release-diff-summary [{:keys [added changed removed]}]
  (str/join " · " (remove nil? [(when (seq added) (str "新增 " (count added)))
                                (when (seq changed) (str "修改 " (count changed)))
                                (when (seq removed) (str "删除 " (count removed)))])))


;; ---------------------------------------------------------------- 版本对比
(def field-names
  {"label" "名称" "type" "类型" "expr" "表达式" "measure" "度量" "measure.expr" "度量表达式" "measure.agg" "聚合方式"
   "measure.dataset" "度量数据集" "filters" "口径过滤" "time_dimension" "时间维度" "format" "格式" "format.unit" "单位"
   "format.decimals" "小数位" "format.style" "显示样式" "definition_text" "口径说明" "allowed_dimensions" "可用维度" "tags" "标签"
   "owner" "负责人" "numerator" "分子" "denominator" "分母" "primary_key" "主键" "detail_fields" "明细字段"
   "default_time_dimension" "默认时间维度" "source" "来源" "source.table" "来源表" "source.schema" "来源 schema"
   "datasource" "数据源" "dataset" "所属数据集" "on" "关联字段" "cardinality" "基数" "value_index" "值索引"
   "value_labels" "值标签" "sensitive" "敏感级别" "time_grains" "时间粒度" "text" "说法" "kind" "种类" "target" "指向"
   "synonyms" "同义词" "hierarchy" "层级"})

(defn field-name [path] (get field-names path path))

(defn show-value
  "字段值的展示: 空 → —; 字符串/数字原样; 其他 (数组、对象) 用紧凑 JSON。"
  [v]
  (cond (nil? v) "—"
        (or (string? v) (number? v) (boolean? v)) (str v)
        :else (js/JSON.stringify (clj->js v))))
