(ns hongchuang.askdata.semantic.labels
  "中文名称建议 (01 §4 “从 Schema 生成草稿”): 扫描到的表/字段没有注释时, 生成的数据集与维度只能用英文名称。
  这里挑出工作区里名称不含汉字的数据集与维度, 带上表/字段的注释、类型与样本值, 请 AI Plane 的大模型给出中文业务名称;
  建议返回给界面, 建模师确认 (可逐个修改或取消) 后再批量写回工作区草稿, 发布后生效。没有配置大模型时返回 409。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.ai.client :as ai]
   [hongchuang.askdata.datasource :as ds]
   [hongchuang.askdata.semantic.workspace :as ws]
   [jsonista.core :as json]))

(defn- fail [status code message] (throw (ex-info message {:status status :code code})))

(defn needs-label?
  "名称里没有汉字: 多半是直接用了英文表名/列名。"
  [label]
  (not (re-find #"[一-鿿]" (str label))))

(defn candidates
  "工作区里名称不含汉字、未废弃的数据集与维度 (refs 非空时只看这些), 附带供模型参考的上下文:
  数据集 → 表名与表注释; 维度 → 列名、所在表与表的名称、列类型、列注释、样本值 (来自扫描结果, 没扫描过时为空;
  维度标为敏感时不带样本值)。"
  [{:keys [query-fn] :as deps} refs]
  (let [live (remove #(= "deprecated" (:status %)) (query-fn :list-objects {:tenant_id ws/tenant-id :kind nil :q nil}))
        wanted (when (seq refs) (set refs))
        defs (into {} (map (juxt :ref #(ws/->data (:definition %)))) live)
        labels (into {} (map (juxt :ref :label)) live)
        tables (into {} (map (juxt (juxt :datasource :schema_name :table_name) identity))
                     (query-fn :list-schema-table-index {:tenant_id ws/tenant-id}))
        table-of (fn [ds-ref] (let [d (defs ds-ref)]
                                (tables [(:datasource d) (get-in d [:source :schema]) (get-in d [:source :table])])))
        picked (filter #(and (#{"dataset" "dimension"} (:kind %)) (needs-label? (:label %))
                             (or (nil? wanted) (wanted (:ref %))))
                       live)
        ds-of #(if (= "dataset" (:kind %)) (:ref %) (:dataset (defs (:ref %))))
        cols (group-by :table_id (ds/columns-of deps (distinct (keep #(:id (table-of (ds-of %))) picked))))
        col-of (fn [t col] (some #(when (= col (:column_name %)) %) (cols (:id t))))]
    (vec (for [r picked
               :let [d (defs (:ref r))]]
           (if (= "dataset" (:kind r))
             {:ref (:ref r) :kind "dataset" :current (:label r)
              :name (or (get-in d [:source :table]) (:ref r)) :comment (:comment (table-of (:ref r)))}
             (let [c (col-of (table-of (:dataset d)) (:expr d))]
               {:ref (:ref r) :kind "dimension" :current (:label r) :dataset (:dataset d)
                :name (:expr d) :table (get-in (defs (:dataset d)) [:source :table]) :table_label (labels (:dataset d))
                :data_type (:data_type c) :comment (:comment c)
                ;; 标为敏感 (脱敏/禁止) 的维度不把样本值发给大模型
                :samples (if (#{"mask" "deny"} (:sensitive d)) [] (vec (take 5 (get-in c [:profile :samples]))))}))))))

(defn suggest!
  "→ {:model :items [{:ref :kind :current :suggested (nil = 模型看不出含义) :name :table …}]}; 没有需要补的对象时 items 为空。"
  [{:keys [ai] :as deps} {:keys [refs]}]
  (let [items (candidates deps refs)]
    (if (empty? items)
      {:model nil :items []}
      (let [{:keys [labels model]} (ai/labels! ai {:items (mapv #(select-keys % [:ref :kind :name :table :table_label :comment
                                                                                  :data_type :samples])
                                                                 items)})
            by-ref (into {} (map (juxt :ref :label)) labels)]
        {:model model :items (mapv #(assoc % :suggested (by-ref (:ref %))) items)}))))

(defn apply!
  "批量改名称: items [{:ref :label}] → 逐个写回工作区草稿 (按当前 revision, 记修改历史), 记审计 semantic.labels。
  名称为空的跳过; 对象不存在、已废弃或不是数据集/维度/指标的跳过。"
  [{:keys [query-fn]} user {:keys [items]}]
  (let [items (for [{:keys [ref label]} items
                    :let [l (str/trim (str label))]
                    :when (not (str/blank? l))]
                [ref l])]
    (when (empty? items) (fail 422 "labels.empty" "没有要修改的名称"))
    (when-let [[ref _] (first (filter #(> (count (second %)) 40) items))]
      (fail 422 "labels.too_long" (str ref " 的名称超过 40 个字")))
    (let [done (vec (for [[ref l] items
                          :let [row (query-fn :get-object {:tenant_id ws/tenant-id :ref ref})]
                          :when (and row (#{"dataset" "dimension" "metric"} (:kind row)) (not= "deprecated" (:status row))
                                     (not= l (:label row)))]
                      (do (ws/update-object! query-fn (:id user) (:kind row) (assoc (ws/->data (:definition row)) :label l)
                                             (:revision row) "修改名称")
                          ref)))]
      (query-fn :audit! {:tenant_id ws/tenant-id :actor_id (:id user) :action "semantic.labels" :object_type "semantic"
                         :object_id nil :detail (json/write-value-as-string {:updated done}) :trace_id nil})
      {:updated (count done) :refs done})))
