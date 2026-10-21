(ns hongchuang.askdata.semantic.terms
  "同义词管理 (05 §2.5, 06 §3.4): 校验、增改、审核、CSV 导入导出、来自问数反馈的建议、测试链接。

  三种词条 (target 形状与 Release 快照一致):
  - synonym     说法 → 一个指标/维度/数据集 ref, 如 “营业额” → \"metric.sales_revenue\"
  - value_alias 说法 → 维度取值, 如 “感冒药” → {\"dim\": \"dim.product_category\", \"values\": [\"感冒类\"]}
  - ambiguous   说法有多种口径, 问到时必定澄清, 如 “业绩” → [\"metric.sales_revenue\", \"metric.sales_target\"]

  状态: approved 生效 (进入工作区快照, 发布后影响问数) / draft 待审核 (问数反馈生成的建议) / rejected 已拒绝。"
  (:require
   [clojure.string :as str]
   [clojure.tools.logging :as log]
   [hongchuang.askdata.ai.client :as ai]
   [hongchuang.askdata.ask :as ask]
   [hongchuang.askdata.semantic.release :as rel]
   [hongchuang.askdata.semantic.workspace :as ws]
   [jsonista.core :as json]))

(def tenant-id ws/tenant-id)
(def kind-names {"synonym" "同义词" "value_alias" "值别名" "ambiguous" "歧义词"})
(def kind-aliases (merge (into {} (map (fn [[k v]] [v k]) kind-names))
                         {"同义" "synonym" "值" "value_alias" "别名" "value_alias" "歧义" "ambiguous"}
                         (zipmap (keys kind-names) (keys kind-names))))

(defn- fail [status code message & [extra]]
  (throw (ex-info message (merge {:status status :code code} extra))))

(defn- ->json [x] (json/write-value-as-string x))

;; ---------------------------------------------------------------- 工作区对象
(defn live-objects
  "{ref 定义}: 工作区里未废弃的对象, 定义带 ::ws/kind。"
  [query-fn]
  (into {} (for [o (ws/load-objects query-fn) :when (not= "deprecated" (::ws/status o))] [(:ref o) o])))

(defn- kind-of [objects ref] (::ws/kind (objects ref)))

(defn- resolve-ref
  "ref 或名称 → ref。名称须唯一; allowed: 允许的对象类型集合。"
  [objects allowed s]
  (let [s (str/trim (str s))]
    (cond
      (and (objects s) (allowed (kind-of objects s))) s
      :else (let [hits (for [[ref o] objects :when (and (allowed (::ws/kind o)) (= s (:label o)))] ref)]
              (case (count hits)
                1 (first hits)
                0 nil
                (fail 422 "term.ambiguous_target" (str "名称“" s "”对应多个对象, 请改用 ref: " (str/join "、" hits))))))))

(defn check-term
  "校验并规范化一条词条 → {:text :kind :target}; 不合法时抛 422。objects 为 live-objects。"
  [objects {:keys [text kind target]}]
  (let [text (str/trim (str text))
        kind (kind-aliases (str/trim (str kind)))]
    (when (str/blank? text) (fail 422 "term.invalid" "词条不能为空"))
    (when (> (count text) 40) (fail 422 "term.invalid" "词条不能超过 40 个字"))
    (when-not kind (fail 422 "term.kind" "类型须为 同义词 / 值别名 / 歧义词"))
    (let [target
          (case kind
            "synonym"
            (or (resolve-ref objects #{"metric" "dimension" "dataset"} (if (map? target) (:ref target) target))
                (fail 422 "term.target" (str "找不到目标对象: " target " (须为未废弃的指标、维度或数据集)")))
            "value_alias"
            (let [{:keys [dim values value]} (if (map? target) target {})
                  dim (resolve-ref objects #{"dimension"} dim)
                  values (->> (or values (when value [value])) (map #(str/trim (str %))) (remove str/blank?) distinct vec)]
              (when-not dim (fail 422 "term.target" "值别名须指定一个未废弃的维度"))
              (when (empty? values) (fail 422 "term.target" "值别名至少对应一个取值"))
              {:dim dim :values values})
            "ambiguous"
            (let [refs (->> (if (sequential? target) target [target])
                            (map #(or (resolve-ref objects #{"metric"} %)
                                      (fail 422 "term.target" (str "找不到指标: " %))))
                            distinct vec)]
              (when (< (count refs) 2) (fail 422 "term.target" "歧义词至少对应两个指标"))
              refs))]
      ;; 说法本身就是某个对象的名称: 同义词多余, 值别名/歧义会让名称失效
      (when-let [[ref o] (first (filter (fn [[_ o]] (= text (:label o))) objects))]
        (if (and (= kind "synonym") (= target ref))
          (fail 422 "term.redundant" (str "“" text "”已是" (:label o) "的名称, 无需添加"))
          (when-not (= kind "ambiguous")
            (fail 422 "term.conflict" (str "“" text "”已是 " ref " 的名称, 不能再指向别的对象")))))
      {:text text :kind kind :target target})))

;; ---------------------------------------------------------------- 展示
(defn- target-view
  "目标的可读文字与是否悬空 (指向的对象不存在或已废弃)。"
  [objects kind target]
  (let [label #(or (:label (objects %)) %)
        missing (fn [refs] (vec (remove objects refs)))]
    (case kind
      "synonym" {:target_text (label target) :broken (missing [target])}
      "value_alias" (let [vl (:value_labels (objects (:dim target)))
                          show #(str (or (get vl (keyword (str %))) (get vl (str %)) %))]
                      {:target_text (str (label (:dim target)) "：" (str/join "、" (map show (:values target))))
                       :broken (missing [(:dim target)])})
      "ambiguous" {:target_text (str/join " / " (map label target)) :broken (missing target)}
      {:target_text (str target) :broken []})))

(defn list-all [query-fn]
  (let [objects (live-objects query-fn)]
    (vec (for [t (query-fn :list-terms-admin {:tenant_id tenant-id})
               :let [target (ws/->data (:target t))]]
           (merge (select-keys t [:id :text :kind :source :status :created_at :created_by_name])
                  {:target target}
                  (target-view objects (:kind t) target))))))

;; ---------------------------------------------------------------- 增改 / 审核
(defn- audit! [query-fn user action id detail]
  (query-fn :audit! {:tenant_id tenant-id :actor_id (:id user) :action action :object_type "term"
                     :object_id (str id) :detail (->json detail) :trace_id nil}))

(defn create! [query-fn user term]
  (let [t (check-term (live-objects query-fn) term)
        {:keys [id]} (query-fn :insert-term! (assoc t :tenant_id tenant-id :target (->json (:target t))
                                                  :source "manual" :created_by (:id user)))]
    (assoc t :id id)))

(defn- unique-violation? [e]
  (some #(when (instance? java.sql.SQLException %) (= "23505" (.getSQLState ^java.sql.SQLException %)))
        (take-while some? (iterate ex-cause e))))

(defn update! [query-fn user id term]
  (when-not (query-fn :get-term {:tenant_id tenant-id :id id}) (fail 404 "term.not_found" "词条不存在"))
  (let [t (check-term (live-objects query-fn) term)]
    (try (query-fn :update-term! (assoc t :tenant_id tenant-id :id id :target (->json (:target t))))
         (catch Exception e
           (if (unique-violation? e) (fail 409 "term.conflict" "已有相同的词条与目标") (throw e))))
    (audit! query-fn user "term.update" id t)
    (assoc t :id id)))

(defn review!
  "采纳 (approved) 或拒绝 (rejected)。采纳前重新校验, 目标已被废弃的建议不能采纳。"
  [query-fn user ids status]
  (when-not (#{"approved" "rejected"} status) (fail 422 "term.status" "状态须为 approved 或 rejected"))
  (let [objects (live-objects query-fn)
        rows (vec (for [id ids] (or (query-fn :get-term {:tenant_id tenant-id :id id}) (fail 404 "term.not_found" "词条不存在"))))]
    ;; 先全部校验再写入, 批量采纳要么全部成功要么都不改
    (when (= "approved" status)
      (doseq [row rows]
        (try (check-term objects {:text (:text row) :kind (:kind row) :target (ws/->data (:target row))})
             (catch clojure.lang.ExceptionInfo e
               (fail 422 (:code (ex-data e)) (str "“" (:text row) "”: " (ex-message e)))))))
    (doseq [row rows]
      (query-fn :set-term-status! {:tenant_id tenant-id :id (:id row) :status status})
      (audit! query-fn user (str "term." (if (= "approved" status) "approve" "reject")) (:id row) {:text (:text row)}))
    {:updated (count rows)}))

;; ---------------------------------------------------------------- CSV
(defn parse-csv
  "RFC 4180 的常用子集: 逗号分隔, 双引号包裹 (内部 \"\" 转义), 支持 \\r\\n。返回行向量。"
  [s]
  (loop [cs (seq (str/replace (str s) #"^\uFEFF" "")) field (StringBuilder.) row [] rows [] quoted? false]
    (if-let [c (first cs)]
      (cond
        quoted? (cond
                  (and (= c \") (= \" (second cs))) (recur (nnext cs) (.append field \") row rows true)
                  (= c \") (recur (next cs) field row rows false)
                  :else (recur (next cs) (.append field c) row rows true))
        (= c \") (recur (next cs) field row rows true)
        (= c \,) (recur (next cs) (StringBuilder.) (conj row (str field)) rows false)
        (= c \return) (recur (next cs) field row rows false)
        (= c \newline) (recur (next cs) (StringBuilder.) [] (conj rows (conj row (str field))) false)
        :else (recur (next cs) (.append field c) row rows false))
      (let [row (conj row (str field))]
        (vec (remove #(every? str/blank? %) (if (= row [""]) rows (conj rows row))))))))

(defn- csv-cell [s]
  (let [s (str s)]
    (if (re-find #"[\",\n\r]" s) (str "\"" (str/replace s "\"" "\"\"") "\"") s)))

(defn- target->cell [kind target]
  (case kind
    "value_alias" (str (:dim target) "=" (str/join "|" (:values target)))
    "ambiguous" (str/join "|" target)
    (str target)))

(defn- cell->target [kind s]
  (let [s (str/trim (str s))]
    (case kind
      "value_alias" (let [[dim vs] (str/split s #"[=＝]" 2)]
                      {:dim (str/trim (str dim)) :values (str/split (str vs) #"[|｜]")})
      "ambiguous" (str/split s #"[|｜]")
      s)))

(defn export-csv
  "导出已生效与待审核的词条 (目标用 ref, 可原样再导入)。"
  [query-fn]
  (str "\uFEFF词条,类型,目标,状态\n"
       (str/join (for [t (list-all query-fn) :when (not= "rejected" (:status t))]
                   (str (str/join "," (map csv-cell [(:text t) (kind-names (:kind t)) (target->cell (:kind t) (:target t))
                                                      (if (= "approved" (:status t)) "生效" "待审核")]))
                        "\n")))))

(defn import!
  "CSV (词条,类型,目标) 批量导入; 首行是表头时跳过。dry-run 只校验不写入。
  目标写法: 同义词 = ref 或名称; 值别名 = 维度=值1|值2; 歧义词 = 指标1|指标2。"
  [query-fn user {:keys [csv dry_run]}]
  (let [objects (live-objects query-fn)
        rows (parse-csv csv)
        _ (when (> (count rows) 2001) (fail 422 "term.import_too_large" "一次最多导入 2000 行"))
        rows (if (some-> (ffirst rows) str/trim (#{"词条" "text" "说法"})) (map-indexed #(vector (+ 2 %1) %2) (rest rows))
                 (map-indexed #(vector (inc %1) %2) rows))
        checked (for [[line [text kind target]] rows]
                  (try (let [k (kind-aliases (str/trim (str kind)))]
                         {:line line :term (check-term objects {:text text :kind kind :target (cell->target k target)})})
                       (catch clojure.lang.ExceptionInfo e
                         {:line line :error {:line line :text text :message (ex-message e)}})))
        ok (keep :term checked)
        errors (vec (keep :error checked))]
    (when-not dry_run
      (doseq [t ok]
        (query-fn :insert-term! (assoc t :tenant_id tenant-id :target (->json (:target t)) :source "import" :created_by (:id user))))
      (audit! query-fn user "term.import" "csv" {:rows (count rows) :imported (count ok) :errors (count errors)}))
    {:rows (count rows) :valid (count ok) :imported (if dry_run 0 (count ok)) :errors errors
     :preview (vec (for [t (take 20 ok)] (merge t (target-view objects (:kind t) (:target t)))))}))

;; ---------------------------------------------------------------- 问数反馈 → 同义词建议
(defn suggest-from-choice!
  "用户回应 “指标库里没有这个说法” 的澄清并选了某个指标: 生成待审核的同义词建议 (说法 → 该指标)。
  说法取自计划证据里触发澄清的片段 (via vector / model); 失败只记日志, 不影响问数。"
  [query-fn user raw-plan patch]
  (try
    (let [reason (get-in raw-plan [:clarify :reason])
          refs (map :ref (:metrics patch))]
      (when (and (= "clarify" (:intent raw-plan)) (#{"missing_metric" "low_confidence"} reason) (= 1 (count refs)))
        (let [ref (first refs)
              span (some #(when (and (= ref (:target %)) (#{"vector" "model"} (:via %))) (:span %)) (:evidence raw-plan))
              objects (live-objects query-fn)]
          (when (and span (<= 2 (count span) 12) (objects ref) (not= span (:label (objects ref))))
            (let [t (check-term objects {:text span :kind "synonym" :target ref})]
              (when (seq (query-fn :suggest-term! (assoc t :tenant_id tenant-id :target (->json ref)
                                                         :source "feedback" :created_by (:id user))))
                (log/info "问数反馈生成同义词建议" span "→" ref)
                t))))))
    (catch Exception e
      (log/debug "未生成同义词建议:" (ex-message e))
      nil)))

;; ---------------------------------------------------------------- 测试链接
(defn link-test
  "source = workspace (默认, 含未发布的同义词) | release (当前生效版本)。"
  [{:keys [query-fn ai releases]} {:keys [question source]}]
  (when (str/blank? question) (fail 422 "term.invalid" "请输入一句问题"))
  (let [release-id (or (rel/active-id releases tenant-id) (fail 409 "release.none" "还没有生效的语义模型版本"))]
    (ai/link! ai (cond-> {:question (str/trim question) :release_id release-id :today (str (ask/today))}
                   (not= "release" source) (assoc :snapshot (dissoc (ws/snapshot query-fn) :release))))))
