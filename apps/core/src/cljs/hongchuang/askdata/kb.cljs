(ns hongchuang.askdata.kb
  "知识库页面的状态与事件 (06 §3.10): 上传 (后台解析, 轮询状态)、文档表格、预览片段、检索测试、从资料提取口径建议。"
  (:require
   [clojure.string :as str]
   [re-frame.core :as rf]))

(defn- err-msg [e] (or (get-in e [:error :message]) (when (:humanized e) "请求参数不正确") "请求失败"))

(def max-bytes (* 20 1024 1024))
(def extensions #{"pdf" "docx" "xlsx" "csv" "pptx" "txt" "md"})
(def accept ".pdf,.docx,.xlsx,.csv,.pptx,.txt,.md")
(def legacy {"doc" "docx" "xls" "xlsx" "ppt" "pptx"})

(defn ext-of [file-name]
  (let [n (str/lower-case (str file-name)) i (str/last-index-of n ".")]
    (when i (subs n (inc i)))))

(defn check-file
  "上传前的本地检查 → 错误文字或 nil (服务端同样校验)。"
  [file-name size]
  (let [ext (ext-of file-name)]
    (cond
      (legacy ext) (str file-name ": 旧版 Office 格式, 请另存为 ." (legacy ext) " 后上传")
      (not (extensions ext)) (str file-name ": 不支持的文件类型 (支持 PDF、Word、Excel、PPT、TXT、Markdown、CSV)")
      (> size max-bytes) (str file-name ": 超过 20 MB")
      (zero? size) (str file-name ": 文件是空的"))))

(def busy-status #{"pending" "parsed"})

(defn processing? [items] (boolean (some #(busy-status (:status %)) items)))

;; ---------------------------------------------------------------- 列表与轮询
(rf/reg-event-fx
 ::load
 (fn [{:keys [db]} _]
   {:db (assoc-in db [:kb :loading?] true)
    :http {:url "/kb/documents" :on-ok [::loaded] :on-err [::load-failed]}}))

(rf/reg-event-fx
 ::loaded
 (fn [{:keys [db]} [_ r]]
   (let [items (:items r)
         poll? (and (processing? items) (not (get-in db [:kb :polling?])) (= :kb (get-in db [:route :name])))]
     (cond-> {:db (update db :kb assoc :items items :roles (:roles r) :loading? false :error nil
                          :polling? (or poll? (get-in db [:kb :polling?])))}
       poll? (assoc :dispatch-later {:ms 1500 :dispatch [::poll]})))))

(rf/reg-event-fx
 ::load-failed
 (fn [{:keys [db]} [_ e]]
   {:db (update db :kb assoc :loading? false :error (err-msg e))
    :toast [:error (err-msg e)]}))

(rf/reg-event-fx
 ::poll
 (fn [{:keys [db]} _]
   {:db (assoc-in db [:kb :polling?] false)
    :http {:url "/kb/documents" :on-ok [::polled] :on-err [::load-failed]}}))

(rf/reg-event-fx
 ::polled
 (fn [{:keys [db]} [_ r]]
   (let [before (into {} (map (juxt :id :status)) (get-in db [:kb :items]))
         done (filter #(and (busy-status (before (:id %))) (not (busy-status (:status %)))) (:items r))]
     {:dispatch [::loaded r]
      :fx (vec (for [d done]
                 [:toast (if (= "indexed" (:status d))
                           [:success (str "“" (:title d) "” 已就绪, 共 " (:chunk_count d) " 个片段")]
                           [:error (str "“" (:title d) "” 处理失败: " (:error d))])]))})))

;; ---------------------------------------------------------------- 上传
(rf/reg-event-db ::open-upload (fn [db _] (assoc-in db [:kb :upload-open?] true)))
(rf/reg-event-db ::close-upload (fn [db _] (assoc-in db [:kb :upload-open?] false)))
(rf/reg-event-db ::set-upload-roles (fn [db [_ roles]] (assoc-in db [:kb :upload-roles] (vec roles))))

(rf/reg-event-fx
 ::upload
 (fn [{:keys [db]} [_ {:keys [file_name content_base64]}]]
   {:db (update-in db [:kb :uploading] (fnil inc 0))
    :http {:method "POST" :url "/kb/documents"
           :body {:file_name file_name :content_base64 content_base64 :roles (get-in db [:kb :upload-roles] [])}
           :on-ok [::uploaded] :on-err [::upload-failed file_name]}}))

(rf/reg-event-fx
 ::uploaded
 (fn [{:keys [db]} [_ d]]
   {:db (update-in db [:kb :uploading] dec)
    :toast [:info (str "已上传 “" (:title d) "”, 正在解析…")]
    :dispatch [::load]}))

(rf/reg-event-fx
 ::upload-failed
 (fn [{:keys [db]} [_ file-name e]]
   {:db (update-in db [:kb :uploading] dec)
    :toast [:error (str file-name ": " (err-msg e))]}))

(rf/reg-event-fx ::reject-file (fn [_ [_ msg]] {:toast [:error msg]}))

;; ---------------------------------------------------------------- 编辑 / 重新解析 / 删除
(rf/reg-event-db ::open-edit (fn [db [_ d]] (assoc-in db [:kb :edit] (select-keys d [:id :title :roles]))))
(rf/reg-event-db ::close-edit (fn [db _] (update db :kb dissoc :edit)))
(rf/reg-event-db ::edit (fn [db [_ k v]] (assoc-in db [:kb :edit k] v)))

(rf/reg-event-fx
 ::save-edit
 (fn [{:keys [db]} _]
   (let [{:keys [id title roles]} (get-in db [:kb :edit])]
     {:db (assoc-in db [:kb :edit :saving?] true)
      :http {:method "PUT" :url (str "/kb/documents/" id) :body {:title title :roles (vec roles)}
             :on-ok [::edit-saved] :on-err [::edit-failed]}})))

(rf/reg-event-fx ::edit-saved (fn [{:keys [db]} _] {:db (update db :kb dissoc :edit) :toast [:success "已保存"] :dispatch [::load]}))
(rf/reg-event-fx ::edit-failed (fn [{:keys [db]} [_ e]] {:db (assoc-in db [:kb :edit :saving?] false) :toast [:error (err-msg e)]}))

(rf/reg-event-fx
 ::reprocess
 (fn [_ [_ id]]
   {:http {:method "POST" :url (str "/kb/documents/" id "/reprocess") :on-ok [::reprocessed] :on-err [::failed]}}))

(rf/reg-event-fx ::reprocessed (fn [_ _] {:toast [:info "正在重新解析…"] :dispatch [::load]}))

(rf/reg-event-fx
 ::delete
 (fn [_ [_ id]]
   {:http {:method "DELETE" :url (str "/kb/documents/" id) :on-ok [::deleted id] :on-err [::failed]}}))

(rf/reg-event-fx
 ::deleted
 (fn [{:keys [db]} [_ id]]
   {:db (-> db (update-in [:kb :selected] #(vec (remove #{id} %)))
            (update :kb (fn [k] (if (= id (get-in k [:preview :id])) (dissoc k :preview) k))))
    :toast [:success "已删除"] :dispatch [::load]}))

(rf/reg-event-fx ::failed (fn [_ [_ e]] {:toast [:error (err-msg e)]}))

(rf/reg-event-db ::select (fn [db [_ ids]] (assoc-in db [:kb :selected] (vec ids))))

;; ---------------------------------------------------------------- 预览
(rf/reg-event-fx
 ::open-preview
 (fn [{:keys [db]} [_ id]]
   {:db (assoc-in db [:kb :preview] {:id id :loading? true :q ""})
    :http {:url (str "/kb/documents/" id "/chunks") :on-ok [::preview-loaded id] :on-err [::preview-failed id]}}))

(rf/reg-event-db
 ::preview-loaded
 (fn [db [_ id r]]
   (if (= id (get-in db [:kb :preview :id]))
     (update-in db [:kb :preview] assoc :chunks (:items r) :loading? false)
     db)))

(rf/reg-event-db ::preview-failed (fn [db [_ id e]] (update-in db [:kb :preview] assoc :loading? false :error (err-msg e))))
(rf/reg-event-db ::preview-filter (fn [db [_ q]] (assoc-in db [:kb :preview :q] q)))
(rf/reg-event-db ::close-preview (fn [db _] (update db :kb dissoc :preview)))

;; ---------------------------------------------------------------- 检索测试
(rf/reg-event-db ::search-input (fn [db [_ q]] (assoc-in db [:kb :search :query] q)))

(rf/reg-event-fx
 ::search
 (fn [{:keys [db]} [_ q]]
   (let [q (str/trim (str (or q (get-in db [:kb :search :query]))))]
     (when-not (str/blank? q)
       {:db (update-in db [:kb :search] assoc :query q :loading? true :error nil)
        :http {:method "POST" :url "/kb/search" :body {:query q :k 5} :on-ok [::searched q] :on-err [::search-failed]}}))))

(rf/reg-event-db ::searched (fn [db [_ q r]] (update-in db [:kb :search] assoc :loading? false :result (assoc r :query q))))
(rf/reg-event-db ::search-failed (fn [db [_ e]] (update-in db [:kb :search] assoc :loading? false :error (err-msg e))))

;; ---------------------------------------------------------------- 口径建议
(defn default-selection
  "默认勾选: 新的同义词与口径说明 (冲突的与指标候选不勾选)。"
  [items]
  (set (for [x items :when (and (= "new" (:status x)) (#{"synonym" "definition"} (:type x)))] (:id x))))

(rf/reg-event-fx
 ::open-suggest
 (fn [{:keys [db]} [_ ids]]
   {:db (assoc-in db [:kb :suggest] {:open? true :loading? true :document-ids (vec ids)})
    :http {:method "POST" :url "/kb/suggestions" :body {:document_ids (vec ids)}
           :on-ok [::suggested] :on-err [::suggest-failed]}}))

(rf/reg-event-db
 ::suggested
 (fn [db [_ r]]
   (update-in db [:kb :suggest] assoc :loading? false :result r :checked (default-selection (:items r)) :edits {})))

(rf/reg-event-db ::suggest-failed (fn [db [_ e]] (update-in db [:kb :suggest] assoc :loading? false :error (err-msg e) :code (get-in e [:error :code]))))
(rf/reg-event-db ::close-suggest (fn [db _] (update db :kb dissoc :suggest)))

(rf/reg-event-db
 ::toggle-suggestion
 (fn [db [_ id on?]] (update-in db [:kb :suggest :checked] (fnil (if on? conj disj) #{}) id)))

(rf/reg-event-db
 ::edit-suggestion
 (fn [db [_ id text]]
   (-> db
       (assoc-in [:kb :suggest :edits id] text)
       (update-in [:kb :suggest :checked] (fnil conj #{}) id))))

(defn apply-items
  "勾选的建议 → apply 接口的 items (带上修改过的文字)。"
  [{:keys [result checked edits]}]
  (vec (for [x (:items result)
             :when (and (contains? checked (:id x)) (#{"synonym" "definition"} (:type x)))
             :let [text (str/trim (str (get edits (:id x) (:text x))))]
             :when (not (str/blank? text))]
         (case (:type x)
           "synonym" {:type "synonym" :text text :target (:target x)}
           "definition" {:type "definition" :ref (:ref x) :text text}))))

(rf/reg-event-fx
 ::apply-suggestions
 (fn [{:keys [db]} _]
   (let [items (apply-items (get-in db [:kb :suggest]))]
     (when (seq items)
       {:db (assoc-in db [:kb :suggest :applying?] true)
        :http {:method "POST" :url "/kb/suggestions/apply" :body {:items items}
               :on-ok [::applied] :on-err [::apply-failed]}}))))

(rf/reg-event-fx
 ::applied
 (fn [{:keys [db]} [_ r]]
   (let [failed (:failed r)]
     {:db (if (seq failed)
            (update-in db [:kb :suggest] assoc :applying? false :failed failed)
            (update db :kb dissoc :suggest))
      :fx [[:toast [(if (seq failed) :warning :success)
                    (str "已写入工作区 " (:applied r) " 项" (when (seq failed) (str ", " (count failed) " 项未写入")) ", 发布后生效")]]
           [:http {:url "/semantic/changes" :on-ok [:hongchuang.askdata.model.events/changes-loaded]}]]})))

(rf/reg-event-fx ::apply-failed (fn [{:keys [db]} [_ e]] {:db (assoc-in db [:kb :suggest :applying?] false) :toast [:error (err-msg e)]}))

(rf/reg-event-fx
 ::new-metric
 (fn [{:keys [db]} [_ {:keys [label definition]}]]
   {:db (-> db (update :kb dissoc :suggest)
            (assoc-in [:model :prefill] {:label label :definition_text (or definition "")}))
    :dispatch [:hongchuang.askdata.events/navigate :metric {:ref "new"}]}))

;; ---------------------------------------------------------------- subs
(rf/reg-sub ::state (fn [db _] (:kb db)))
