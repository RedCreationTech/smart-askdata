(ns hongchuang.askdata.kb.suggest
  "从资料提取口径建议 (01 §7.3, ADR-019): AI Plane 的大模型读资料片段, 对照工作区的指标与维度给出
  同义词、指标口径说明、指标候选 (都带出处); 这里再对照工作区校验 (对象存在、词条是否已有/冲突),
  建模师在界面上勾选或修改后 apply! 写回工作区 (同义词来源记为 “文档”, 口径说明留修改历史), 发布后生效。
  指标候选不自动建: 界面上 “新建指标” 带着名称与口径说明进入指标编辑器, 由建模师补全数据集与表达式。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.ai.client :as ai]
   [hongchuang.askdata.semantic.terms :as terms]
   [hongchuang.askdata.semantic.workspace :as ws]
   [jsonista.core :as json]))

(def tenant-id 1)

(defn- fail [status code message] (throw (ex-info message {:status status :code code})))
(defn- ->json [x] (json/write-value-as-string x))

(defn- context
  "工作区的指标/维度与已有同义词。"
  [query-fn]
  (let [objects (terms/live-objects query-fn)
        rows (for [t (query-fn :list-terms-admin {:tenant_id tenant-id})]
               (assoc t :target (ws/->data (:target t))))
        syns (reduce (fn [m {:keys [kind target status text]}]
                       (if (and (= "synonym" kind) (string? target) (not= "rejected" status))
                         (update m target (fnil conj []) text)
                         m))
                     {} rows)
        of-kind (fn [k] (sort-by key (filter #(= k (::ws/kind (val %))) objects)))]
    {:objects objects
     :terms rows
     :prompt {:metrics (vec (for [[ref o] (of-kind "metric")]
                              {:ref ref :label (:label o) :synonyms (syns ref []) :definition (:definition_text o)}))
              :dimensions (vec (for [[ref o] (of-kind "dimension")]
                                 {:ref ref :label (:label o) :synonyms (syns ref [])}))}}))

(defn- synonym-item [objects term-rows {:keys [text target]} source]
  (let [o (objects target)
        same (filter #(and (= text (:text %)) (= "synonym" (:kind %))) term-rows)
        mine (some #(when (= target (:target %)) %) same)
        other (some #(when (and (not= target (:target %)) (not= "rejected" (:status %))) %) same)
        label-of (some (fn [[ref x]] (when (= text (:label x)) ref)) objects)]
    (when (and o (not (and mine (not= "rejected" (:status mine)))))   ; 已有 (生效或待审核) 的不再建议
      (let [[status message]
            (cond
              (= label-of target) nil
              label-of ["conflict" (str "“" text "”已是 " (:label (objects label-of)) " 的名称")]
              other ["conflict" (str "“" text "”已是 " (or (:label (objects (:target other))) (:target other)) " 的同义词")]
              mine ["new" "之前审核时被拒绝过"]
              :else (try (terms/check-term objects {:text text :kind "synonym" :target target})
                         ["new" nil]
                         (catch clojure.lang.ExceptionInfo e ["conflict" (ex-message e)])))]
        (when status
          {:type "synonym" :text text :target target :target_label (:label o) :target_kind (::ws/kind o)
           :status status :message message :source source})))))

(defn suggest!
  "document_ids → {:items [{:id :type (synonym|definition|new_metric) :status (new|conflict) :source {…}}] :model :chunks …}"
  [{:keys [query-fn ai]} {:keys [document_ids]}]
  (let [rows (query-fn :kb-chunks-of {:tenant_id tenant-id :ids (vec (distinct document_ids))})
        _ (when (empty? rows) (fail 422 "kb.no_chunks" "所选文档还没有可用的内容 (尚未处理完或处理失败)"))
        chunks (vec (map-indexed (fn [i r] {:n (inc i) :title (:title r) :content (:content r)
                                            :location (:location (ws/->data (:metadata r)))
                                            :document_id (:document_id r) :chunk_id (:id r)})
                                 rows))
        by-n (into {} (map (juxt :n identity)) chunks)
        {:keys [objects terms prompt]} (context query-fn)
        r (ai/kb-extract! ai {:chunks (mapv #(select-keys % [:n :title :location :content]) chunks) :objects prompt})
        source (fn [{:keys [n quote]}]
                 (when-let [c (by-n n)] (assoc (select-keys c [:document_id :chunk_id :title :location]) :quote quote)))
        known-texts (into (set (map :label (vals objects))) (map :text terms))
        items (concat
               (keep #(synonym-item objects terms % (source %)) (:synonyms r))
               (for [{:keys [ref text] :as x} (:definitions r)
                     :let [o (objects ref)]
                     :when (and o (= "metric" (::ws/kind o)) (not= (str/trim (str text)) (str/trim (str (:definition_text o)))))]
                 {:type "definition" :ref ref :label (:label o) :current (:definition_text o) :text text
                  :status "new" :source (source x)})
               (for [{:keys [label definition synonyms] :as x} (:new_metrics r)
                     :when (not (known-texts label))]
                 {:type "new_metric" :label label :definition definition
                  :synonyms (vec (remove known-texts synonyms)) :status "new" :source (source x)}))]
    {:items (vec (map-indexed (fn [i x] (assoc x :id (str "s" (inc i)))) items))
     :model (:model r) :chunks (count chunks) :truncated (boolean (:truncated r))
     :batches (:batches r) :failed_batches (:failed_batches r)}))

(defn apply!
  "采纳: items [{:type synonym :text :target} | {:type definition :ref :text}] → 写入工作区。
  逐条校验, 失败的跳过并返回原因; 记审计 kb.suggestions.apply。"
  [{:keys [query-fn]} user {:keys [items]}]
  (let [objects (terms/live-objects query-fn)
        results
        (vec (for [{:keys [type text target ref] :as it} items]
               (try
                 (case type
                   "synonym"
                   (let [t (terms/check-term objects {:text text :kind "synonym" :target target})]
                     (query-fn :insert-term! (assoc t :tenant_id tenant-id :target (->json (:target t))
                                                    :source "document" :created_by (:id user)))
                     {:ok true :type type :text (:text t) :target (:target t)})
                   "definition"
                   (let [row (query-fn :get-object {:tenant_id tenant-id :ref ref})
                         text (str/trim (str text))]
                     (when-not (and row (= "metric" (:kind row)) (not= "deprecated" (:status row)))
                       (fail 422 "kb.suggest.target" (str "指标不存在或已废弃: " ref)))
                     (when (str/blank? text) (fail 422 "kb.suggest.empty" "口径说明不能为空"))
                     (when (> (count text) 500) (fail 422 "kb.suggest.too_long" "口径说明不能超过 500 个字"))
                     (ws/update-object! query-fn (:id user) "metric" (assoc (ws/->data (:definition row)) :definition_text text)
                                        (:revision row) "口径说明 (来自资料)")
                     {:ok true :type type :ref ref})
                   (fail 422 "kb.suggest.type" (str "不支持的建议类型: " type)))
                 (catch clojure.lang.ExceptionInfo e
                   {:ok false :type type :text text :ref (or ref target) :message (ex-message e)}))))
        ok (filter :ok results)]
    (query-fn :audit! {:tenant_id tenant-id :actor_id (:id user) :action "kb.suggestions.apply" :object_type "semantic"
                       :object_id nil :trace_id nil
                       :detail (->json {:synonyms (vec (for [x ok :when (= "synonym" (:type x))] [(:text x) (:target x)]))
                                        :definitions (vec (for [x ok :when (= "definition" (:type x))] (:ref x)))
                                        :failed (count (remove :ok results))})})
    {:applied (count ok) :failed (vec (remove :ok results))}))
