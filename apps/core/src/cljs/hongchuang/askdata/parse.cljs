(ns hongchuang.askdata.parse
  "多模态/半结构化解析页面状态 (06 §5, 指标 2): 输入文本或文件 → 格式识别 → 大模型生成解析代码
   → 沙箱试跑 → 写入数据源。代码与执行日志都保留在界面上, 便于核对与手改。"
  (:require
   [clojure.string :as str]
   [re-frame.core :as rf]))

(defn- err-msg [e]
  (or (get-in e [:error :message]) (when (:humanized e) "请求参数不正确") "请求失败"))

(def formats {"document_table" "文档表格" "json" "JSON" "jsonl" "JSON Lines" "markdown" "Markdown 表格" "log" "结构化日志"
              "csv" "CSV / 分隔符文本" "kv" "键值对" "yaml" "YAML" "xml" "XML" "text" "自由文本"})
(defn format-label [f] (get formats f (or f "未知")))

(def blank
  {:text "" :file nil
   :detect nil :detecting? false
   :instruction "" :target-fields "" :codegen nil :generating? false
   :code nil :run nil :running? false
   :error nil :loading? false :load-result nil :exporting? nil
   :load {:datasource-id nil :schema "" :table "" :create true}})

(defn- source-body [p]
  (if-let [f (:file p)]
    {:file_name (:name f) :content_base64 (:base64 f)}
    {:text (:text p)}))

(defn- fresh
  "输入变化后, 之前的识别与试跑结果都作废 (写入配置保留)。"
  [p]
  (merge p {:revision (inc (:revision p 0)) :loading? false :exporting? nil
            :detect nil :detect-err nil :detecting? false
            :codegen nil :code nil :generating? false
            :run nil :running? false :error nil :load-result nil}))

(rf/reg-event-db
 ::init
 (fn [db _] (update db :parse #(or % blank))))

(rf/reg-event-fx
 ::load-sources
 (fn [_ _] {:dispatch [:hongchuang.askdata.sources/load-list]}))

(rf/reg-event-db
 ::set-text
 (fn [db [_ v]] (assoc db :parse (assoc (fresh (or (:parse db) blank)) :text v :file nil))))

(rf/reg-event-db
 ::file-read
 (fn [db [_ name base64]]
   (assoc db :parse (assoc (fresh (or (:parse db) blank)) :file {:name name :base64 base64} :text ""))))

(rf/reg-event-db ::clear-file (fn [db _] (update db :parse #(assoc (fresh %) :file nil))))
(rf/reg-event-db ::set-target-fields (fn [db [_ v]] (assoc-in db [:parse :target-fields] v)))
(rf/reg-event-db ::set-instruction (fn [db [_ v]] (assoc-in db [:parse :instruction] v)))
(rf/reg-event-db ::set-error (fn [db [_ msg]] (assoc-in db [:parse :error] msg)))

(defn- for-input [handler]
  (fn [{:keys [db] :as cofx} [event revision & args]]
    (when (= revision (get-in db [:parse :revision]))
      (handler cofx (into [event] args)))))

;; ---------------------------------------------------------------- 识别
(rf/reg-event-fx
 ::detect
 (fn [{:keys [db]} _]
   (let [p (or (:parse db) blank)]
     (if (or (not (str/blank? (:text p))) (:file p))
       {:db (update db :parse merge {:detecting? true :error nil :load-result nil})
        :http {:method "POST" :url "/parse/detect"
               :body (assoc (source-body p) :limit 1000)
               :on-ok [::detected (:revision p)] :on-err [::failed (:revision p) :detecting?]}}
       {:toast [:warning "先粘贴文本或上传文件"]}))))

(rf/reg-event-fx
 ::detected
 (for-input
  (fn [{:keys [db]} [_ r]]
   (let [db (update db :parse merge {:detecting? false :detect r :codegen nil :code nil :run nil})]
     (cond-> {:db db}
       (:requires_llm r)
       (assoc :toast [:warning "没有命中确定性规则, 请用大模型生成解析代码"]))))))

;; ---------------------------------------------------------------- 生成代码 / 试跑
(rf/reg-event-fx
 ::codegen
 (fn [{:keys [db]} _]
   (let [p (or (:parse db) blank)]
     (if (or (not (str/blank? (:text p))) (:file p))
       {:db (update db :parse merge {:generating? true :error nil :load-result nil})
        :http {:method "POST" :url "/parse/codegen"
               :body (assoc (source-body p) :instruction (not-empty (str/trim (:instruction p)))
                            :columns (not-empty (into [] (comp (map str/trim) (remove str/blank?))
                                                      (str/split (or (:target-fields p) "") #"[,，、]")))
                            :limit 1000 :timeout_ms 15000)
               :on-ok [::generated (:revision p)] :on-err [::failed (:revision p) :generating?]}}
       {:toast [:warning "先粘贴文本或上传文件"]}))))

(rf/reg-event-fx
 ::generated
 (for-input
  (fn [{:keys [db]} [_ r]]
   {:db (update db :parse merge {:generating? false :codegen r :code (:code r) :run nil})
    :toast [(if (:fixed r) :warning :success)
            (str "解析代码可用" (when (:fixed r) (str " (第 " (:attempts r) " 次尝试通过)")))]})))

(rf/reg-event-db ::set-code
 (fn [db [_ v]]
   (update db :parse #(cond-> (assoc % :code v :run nil :load-result nil)
                        (not= v (get-in % [:codegen :code])) (assoc :codegen nil)))))

(rf/reg-event-fx
 ::run
 (fn [{:keys [db]} _]
   (let [p (or (:parse db) blank)]
     (if (str/blank? (:code p))
       {:toast [:warning "先识别或生成解析代码"]}
       {:db (update db :parse merge {:running? true :error nil})
        :http {:method "POST" :url "/parse/run"
               :body (assoc (source-body p) :code (:code p) :limit 1000)
               :on-ok [::ran (:revision p)] :on-err [::failed (:revision p) :running?]}}))))

(rf/reg-event-fx
 ::ran
 (for-input
  (fn [{:keys [db]} [_ r]]
   {:db (update db :parse merge {:running? false :run r})
    :toast [:success (str "解析完成: " (:row_count r 0) " 行, " (count (:columns r)) " 个字段")]})))

;; ---------------------------------------------------------------- 写入
(rf/reg-event-db
 ::load-edit
 (fn [db [_ k v]] (assoc-in db [:parse :load k] v)))

(defn current-frame [p]
  (or (:run p) (:preview (:codegen p))
      (when (str/blank? (:code p)) (:parse (:detect p)))))

(rf/reg-fx
 ::download-file
 (fn [{:keys [file_name mime content]}]
   (let [blob (js/Blob. #js [content] #js {:type mime})
         url (js/URL.createObjectURL blob)
         a (.createElement js/document "a")]
     (set! (.-href a) url)
     (set! (.-download a) file_name)
     (.appendChild (.-body js/document) a)
     (.click a)
     (.remove a)
     (js/setTimeout #(js/URL.revokeObjectURL url) 1000))))

(rf/reg-event-fx
 ::export
 (fn [{:keys [db]} [_ output-format]]
   (let [p (or (:parse db) blank)
         frame (current-frame p)]
     (if (empty? (:columns frame))
       {:toast [:warning "没有可导出的解析结果"]}
       {:db (assoc-in db [:parse :exporting?] output-format)
        :http {:method "POST" :url "/parse/export"
               :body (merge (source-body p)
                            {:code (when-not (str/blank? (:code p)) (:code p))
                             :detected_format (get-in p [:detect :detect :format])
                             :output_format output-format
                             :timeout_ms 30000})
               :on-ok [::exported (:revision p)] :on-err [::export-failed (:revision p)]}}))))

(rf/reg-event-fx
 ::exported
 (for-input
  (fn [{:keys [db]} [_ out]]
   {:db (assoc-in db [:parse :exporting?] nil)
    ::download-file out
    :toast [:success (str "已导出全量 " (:row_count out) " 行 → " (:file_name out))]})))

(rf/reg-event-fx
 ::export-failed
 (for-input
  (fn [{:keys [db]} [_ e]]
   (let [msg (err-msg e)]
     {:db (-> db (assoc-in [:parse :exporting?] nil) (assoc-in [:parse :error] msg))
      :toast [:error msg]}))))

(rf/reg-event-fx
 ::load
 (fn [{:keys [db]} _]
   (let [p (or (:parse db) blank)
         {:keys [datasource-id schema table create]} (:load p)
         frame (current-frame p)]
     (cond
       (nil? datasource-id) {:toast [:warning "先选择目标数据源"]}
       (str/blank? table) {:toast [:warning "请填写目标表名"]}
       (empty? (:rows frame)) {:toast [:warning "没有可写入的数据, 先识别或生成解析代码"]}
       :else
       {:db (update db :parse merge {:loading? true :error nil :load-result nil})
        :http {:method "POST" :url (str "/datasources/" datasource-id "/parse/load")
               :body (merge (source-body p)
                            {:table (str/trim table)
                             :schema_name (not-empty (str/trim schema))
                             :columns (:columns frame)
                             :code (when-not (str/blank? (:code p)) (:code p))
                             :detected_format (get-in p [:detect :detect :format])
                             :timeout_ms 30000
                             :create (boolean create)})
               :on-ok [::loaded (:revision p) (.now js/performance)] :on-err [::load-failed (:revision p)]}}))))

(rf/reg-event-fx
 ::loaded
 (for-input
  (fn [{:keys [db]} [_ started r]]
   {:db (update db :parse merge {:loading? false
                                :load-result (assoc r :client_elapsed_ms (- (.now js/performance) started))})
    :toast [:success (str "已写入 " (:inserted r 0) " 行"
                          (when (some? (:total_rows r)) (str ", 表内现有 " (:total_rows r) " 行")))]})))

(rf/reg-event-fx
 ::failed
 (for-input
  (fn [{:keys [db]} [_ flag e]]
   (let [msg (err-msg e)]
     {:db (update db :parse merge {flag false :error msg})
      :toast [:error msg]}))))

(rf/reg-event-fx
 ::load-failed
 (for-input
  (fn [{:keys [db]} [_ e]]
   (let [msg (err-msg e)]
     {:db (update db :parse merge {:loading? false :error msg})
      :toast [:error msg]}))))

;; ---------------------------------------------------------------- subs
(rf/reg-sub ::state (fn [db _] (:parse db)))
(rf/reg-sub ::frame :<- [::state] (fn [p _] (current-frame p)))
