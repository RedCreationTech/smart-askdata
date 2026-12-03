(ns hongchuang.askdata.federation
  "联邦视图页面的状态与事件 (智治引擎 M4): 列表、编辑器、SQL 校验/试算、保存、参数化查询。"
  (:require
   [clojure.string :as str]
   [re-frame.core :as rf]))

(defn- err-msg [e]
  (or (get-in e [:error :message]) "请求失败"))

(defn blank-editor []
  {:id nil :code "" :name "" :description "" :sql "" :sources []
   :max_rows 1000 :timeout_ms 30000 :status "active"
   :validation nil :result nil :error nil :saving? false :running? false})

(def initial
  {:items nil :loading? false :error nil :editor nil
   :query nil})

;; ---------------------------------------------------------------- 列表
(rf/reg-event-fx
 ::load
 (fn [{:keys [db]} _]
   {:db (assoc-in db [:federation :loading?] true)
    :http {:url "/federation/views" :on-ok [::loaded] :on-err [::load-failed]}}))

(rf/reg-event-db
 ::loaded
 (fn [db [_ r]]
   (update db :federation assoc :items (:items r) :loading? false :error nil)))

(rf/reg-event-db
 ::load-failed
 (fn [db [_ e]]
   (update db :federation assoc :loading? false :error (err-msg e))))

;; ---------------------------------------------------------------- 编辑器
(rf/reg-event-db ::close (fn [db _] (assoc-in db [:federation :editor] nil)))

(rf/reg-event-db
 ::new
 (fn [db _] (assoc-in db [:federation :editor] (blank-editor))))

(rf/reg-event-db
  ::edit
 (fn [db [_ id]]
   (if-let [v (some #(when (= id (:id %)) %) (get-in db [:federation :items]))]
     (assoc-in db [:federation :editor]
               (merge (blank-editor)
                      (select-keys v [:id :code :name :description :sql :sources :max_rows :timeout_ms :status])))
     db)))

(rf/reg-event-db
  ::edit-field
 (fn [db [_ k v]]
   (update-in db [:federation :editor]
              #(cond-> (assoc % k v)
                 (#{:sql :sources} k) (assoc :validation nil :result nil :error nil)))))

(rf/reg-event-fx
 ::validate
 (fn [{:keys [db]} _]
   (let [{:keys [sql sources]} (get-in db [:federation :editor])]
     {:db (assoc-in db [:federation :editor :running?] true)
      :http {:method "POST" :url "/federation/validate" :body {:sql sql :sources sources}
             :on-ok [::validated] :on-err [::editor-failed]}})))

(rf/reg-event-db
 ::validated
 (fn [db [_ r]]
   (update-in db [:federation :editor] assoc :validation r :running? false :error nil)))

(rf/reg-event-fx
 ::preview
 (fn [{:keys [db]} _]
   (let [{:keys [sql sources max_rows timeout_ms]} (get-in db [:federation :editor])]
     {:db (assoc-in db [:federation :editor :running?] true)
      :http {:method "POST" :url "/federation/preview"
             :body {:sql sql :sources sources :params {} :limit max_rows :timeout_ms timeout_ms}
             :on-ok [::previewed] :on-err [::editor-failed]}})))

(rf/reg-event-db
 ::previewed
 (fn [db [_ r]]
   (update-in db [:federation :editor] assoc :result r :running? false :error nil)))

(rf/reg-event-db
 ::editor-failed
 (fn [db [_ e]]
   (update-in db [:federation :editor] assoc :running? false :saving? false :error (err-msg e))))

(rf/reg-event-fx
 ::save
 (fn [{:keys [db]} _]
   (let [{:keys [id code name description sql sources max_rows timeout_ms status]} (get-in db [:federation :editor])
         body {:code code :name name :description description :sql sql :sources sources
               :max_rows max_rows :timeout_ms timeout_ms :status status}]
     {:db (assoc-in db [:federation :editor :saving?] true)
      :http {:method (if id "PATCH" "POST")
             :url (if id (str "/federation/views/" id) "/federation/views")
             :body body :on-ok [::saved] :on-err [::editor-failed]}})))

(rf/reg-event-fx
 ::saved
 (fn [{:keys [db]} [_ v]]
   {:db (assoc-in db [:federation :editor] nil)
    :fx [[:dispatch [::load]]
         [:toast [:success (str "已保存视图 " (:name v))]]]}))

(rf/reg-event-fx
 ::delete
 (fn [_ [_ id]]
   {:http {:method "DELETE" :url (str "/federation/views/" id)
           :on-ok [::deleted] :on-err [::action-failed]}}))

(rf/reg-event-fx
 ::deleted
 (fn [_ _]
   {:fx [[:dispatch [::load]] [:toast [:success "视图已删除"]]]}))

(rf/reg-event-db
 ::action-failed
 (fn [db [_ e]] (assoc-in db [:federation :error] (err-msg e))))

(rf/reg-event-fx
 ::publish
 (fn [{:keys [db]} [_ view]]
   {:db (-> db (assoc-in [:federation :publishing] (:id view))
            (assoc-in [:federation :error] nil))
    :http {:method "POST" :url (str "/federation/views/" (:id view) "/publish")
           :body {:slug (:code view) :name (:name view) :description (:description view)
                  :max_rows (:max_rows view) :timeout_ms (:timeout_ms view)}
           :on-ok [::published] :on-err [::publish-failed]}}))

(rf/reg-event-fx
 ::published
 (fn [{:keys [db]} [_ out]]
   {:db (-> db (assoc-in [:federation :publishing] nil)
            (assoc-in [:federation :published] out))
    :toast [:success "逻辑视图已发布为数据 API"]}))

(rf/reg-event-fx
 ::publish-failed
 (fn [{:keys [db]} [_ e]]
   (let [msg (err-msg e)]
     {:db (-> db (assoc-in [:federation :publishing] nil)
              (assoc-in [:federation :error] msg))
      :toast [:error msg]})))

(rf/reg-event-db ::dismiss-published
                 (fn [db _] (assoc-in db [:federation :published] nil)))

;; ---------------------------------------------------------------- 已保存视图查询
(rf/reg-event-db
  ::open-query
 (fn [db [_ view]]
   (assoc-in db [:federation :query]
             {:view view :params {} :result nil :error nil :running? false})))

(rf/reg-event-db ::close-query (fn [db _] (assoc-in db [:federation :query] nil)))

(rf/reg-event-db
  ::query-param
 (fn [db [_ name value]]
   (-> db (assoc-in [:federation :query :params name] value)
       (update-in [:federation :query] dissoc :result :previous :error))))

(rf/reg-event-fx
 ::run-query
 (fn [{:keys [db]} _]
   (let [{:keys [view params]} (get-in db [:federation :query])
         token (random-uuid)]
     {:db (update-in db [:federation :query] assoc :running? true :pending token :error nil)
      :http {:method "POST" :url (str "/federation/views/" (:id view) "/query")
             :body {:params params} :on-ok [::query-done token params] :on-err [::query-failed token]}})))

(rf/reg-event-db
 ::query-done
 (fn [db [_ token params r]]
   (let [{:keys [pending result last-params]} (get-in db [:federation :query])]
     (if (= pending token)
       (update-in db [:federation :query] assoc :result r :running? false :error nil :pending nil
                  :last-params params :previous (when (and (= last-params params)
                                                          (= (:columns result) (:columns r))) result))
       db))))

(rf/reg-event-db
 ::query-failed
 (fn [db [_ token e]]
   (if (= token (get-in db [:federation :query :pending]))
     (update-in db [:federation :query] assoc :running? false :error (err-msg e) :pending nil)
     db)))

;; ---------------------------------------------------------------- 订阅
(rf/reg-sub ::state (fn [db _] (:federation db)))
(rf/reg-sub ::items :<- [::state] (fn [s _] (:items s)))
(rf/reg-sub ::editor :<- [::state] (fn [s _] (:editor s)))
(rf/reg-sub ::query :<- [::state] (fn [s _] (:query s)))
