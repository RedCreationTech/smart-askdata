(ns hongchuang.askdata.events
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.model.form :as form]
   [hongchuang.askdata.router :as router]
   [hongchuang.askdata.run :as run]
   [hongchuang.askdata.sse :as sse]
   [hongchuang.askdata.ui :as ui]
   [re-frame.core :as rf]))

(def api "/api/v1")

;; ---------------------------------------------------------------- effects
(defn- parse-body [t]
  (when (seq t)
    (try
      (js->clj (js/JSON.parse t) :keywordize-keys true)
      (catch :default e
        {:error {:code "bad_response" :message (str "服务端返回的不是合法 JSON: " t)}}))))

(rf/reg-fx
 :http
 (fn [{:keys [method url body on-ok on-err]}]
   (-> (js/fetch (str api url)
                 (clj->js (cond-> {:method (or method "GET") :credentials "same-origin"
                                   :headers {"Content-Type" "application/json" "Accept" "application/json"}}
                            body (assoc :body (js/JSON.stringify (clj->js body))))))
       (.then (fn [resp]
                (-> (.text resp)
                    (.then (fn [t]
                             (let [data (parse-body t)]
                               (if (.-ok resp)
                                 (when on-ok (rf/dispatch (conj on-ok data)))
                                 (let [err (assoc data :status (.-status resp))]
                                   (when (= 401 (.-status resp)) (rf/dispatch [::session-expired]))
                                   (if on-err
                                     (rf/dispatch (conj on-err err))
                                     (rf/dispatch [::http-error err]))))))))))
       (.catch (fn [e]
                 (let [err {:error {:code "network" :message (str "网络请求失败: " e)}}]
                   (if on-err
                     (rf/dispatch (conj on-err err))
                     (rf/dispatch [::http-error err]))))))))

(rf/reg-fx
 :sse
 (fn [{:keys [url body tmp-id]}]
   (sse/open! {:url (str api url) :body body
               :on-event #(rf/dispatch [::sse-event tmp-id %])
               :on-error #(do (when (= 401 (:status %)) (rf/dispatch [::session-expired]))
                             (rf/dispatch [::sse-event tmp-id {:event :error :data %}]))})))

(rf/reg-fx :toast (fn [[kind text]] (ui/toast! kind text)))
(rf/reg-fx :notification (fn [[kind options]] (ui/notify! kind options)))

;; ---------------------------------------------------------------- 失败出口
;; 后端任何一次失败都必须看得见: 没有 on-err 的请求走 ::http-error, 401 额外回到登录页。
(rf/reg-event-fx
 ::http-error
 (fn [_ [_ {:keys [status error]}]]
   {:fx [[:toast [:error (or (:message error)
                             (str "请求失败" (when status (str " (" status ")"))))]]]}))

(rf/reg-event-fx
 ::session-expired
 (fn [{:keys [db]} _]
   ;; 只有"本来登录着"才算失效; 未登录时的 401 (首次 /me) 是正常状态, 不打扰用户。
   (if (:user db)
     {:db (assoc db :user nil)
      :fx [[:toast [:warning "登录已失效, 请重新登录"]]]}
     {})))

;; ---------------------------------------------------------------- 启动 / 登录
(rf/reg-event-fx
 ::init
 (fn [{:keys [db]} _]
   {:db {:user nil :booting? true :conversations [] :runs {:order [] :by-id {}} :draft ""
         :drawer {:open? false :run-id nil :tab :scope} :views {} :model {}
         :route (or (:route db) {:name :ask :params {}})}
    :http {:url "/me" :on-ok [::me-loaded] :on-err [::me-failed]}}))

(rf/reg-event-fx
 ::me-loaded
 (fn [{:keys [db]} [_ me]]
   {:db (assoc db :user me :booting? false)
    :fx [[:http {:url "/conversations" :on-ok [::conversations-loaded]}]
         [:http {:url "/catalog" :on-ok [::catalog-loaded]}]
         (when (some #{"model.edit"} (:permissions me))
           [:http {:url "/releases" :on-ok [:hongchuang.askdata.model.events/releases-loaded]}])
         [:dispatch [::page-init]]]}))

;; ---------------------------------------------------------------- 路由
(rf/reg-event-fx
 ::navigate
 (fn [{:keys [db]} [_ page params]]
   (let [{:keys [original form]} (get-in db [:model :editor])
         target [page (or params {})]
         editing? (= :metric (get-in db [:route :name]))]
     (if (and editing? original (form/dirty? original form)
              (not= target [:metric (get-in db [:route :params])]))
       {:db (assoc-in db [:model :editor :confirm] {:kind :leave :target target})}
       {:navigate target}))))

(rf/reg-event-db ::toggle-sider (fn [db _] (update db :sider-collapsed? not)))

(rf/reg-event-fx
 ::route-changed
 (fn [{:keys [db]} [_ route]]
   {:db (assoc db :route route)
    :dispatch [::page-init]}))

(rf/reg-event-fx
 ::page-init
 (fn [{:keys [db]} _]
   (let [{:keys [name params]} (:route db)]
     (when (and (:user db) (router/allowed? (get-in db [:user :permissions]) name))
       (case name
         :metrics {:fx [[:dispatch [:hongchuang.askdata.model.events/load-list]]]}
         :metric {:fx [(when-not (get-in db [:model :items]) [:dispatch [:hongchuang.askdata.model.events/load-list]])
                       ;; 数据集/维度可能刚在数据源页生成或在数据集页修改过, 下拉数据缺失时重新加载
                       (when (and (get-in db [:model :items]) (not (get-in db [:model :meta])))
                         [:http {:url "/semantic/meta" :on-ok [:hongchuang.askdata.model.events/meta-loaded]}])
                       [:dispatch [:hongchuang.askdata.model.events/open (:ref params)]]]}
         :releases {:fx [[:dispatch [:hongchuang.askdata.model.events/load-releases]]]}
         :graph {:fx [[:dispatch [:hongchuang.askdata.graph/load]]]}
         :asset-lineage {:dispatch [:hongchuang.askdata.views.lineage/open (:kind params) (:id params)]}
         :assets {:dispatch [:hongchuang.askdata.views.assets/load]}
         :sources {:fx [[:dispatch [:hongchuang.askdata.sources/load-list]]]}
         :ddl {:fx [[:dispatch [:hongchuang.askdata.ddl/init]]]}
         :parse {:fx [[:dispatch [:hongchuang.askdata.parse/init]]
                       [:dispatch [:hongchuang.askdata.sources/load-list]]]}
         :graphmine {:fx [[:dispatch [:hongchuang.askdata.graphmine/load]]]}
         :pipeline {:fx [[:dispatch [:hongchuang.askdata.pipelines/load]]
                         [:dispatch [:hongchuang.askdata.pipelines/open (:id params)]]]}
         :pipelines {:fx [[:dispatch [:hongchuang.askdata.pipelines/load]]]}
         :federation {:fx (cond-> [[:dispatch [:hongchuang.askdata.federation/load]]]
                            (some #{"model.edit"} (get-in db [:user :permissions]))
                            (conj [:dispatch [:hongchuang.askdata.sources/load-list]]))}
         :guide {:fx [[:dispatch [:hongchuang.askdata.guide/load]]]}
         :kb {:fx [[:dispatch [:hongchuang.askdata.kb/load]]]}
         :source {:fx [[:dispatch [:hongchuang.askdata.sources/load-detail (parse-long (str (:id params)))]]]}
         :datasets {:fx [[:dispatch [:hongchuang.askdata.datasets/load]]]}
         :ontology {:fx [[:dispatch [:hongchuang.askdata.views.ontology/load]]]}
         :terms {:fx [[:dispatch [:hongchuang.askdata.terms/load]]]}
         :eval {:fx [[:dispatch [:hongchuang.askdata.evaluation/load]]]}
         :runs {:fx [[:dispatch [:hongchuang.askdata.admin/load-runs]]]}
         :users {:fx [[:dispatch [:hongchuang.askdata.admin/load-users]]]}
         :policies {:fx [[:dispatch [:hongchuang.askdata.admin/load-policies]]]}
         :audit {:fx [[:dispatch [:hongchuang.askdata.admin/load-audit (get-in db [:admin :audit :page])]]]}
         nil)))))

(rf/reg-event-db ::me-failed (fn [db _] (assoc db :user nil :booting? false)))

(rf/reg-event-fx
 ::login
 (fn [{:keys [db]} [_ username password]]
   {:db (assoc db :login-error nil)
    :http {:method "POST" :url "/auth/login" :body {:username username :password password}
           :on-ok [::logged-in] :on-err [::login-failed]}}))

(rf/reg-event-fx ::logged-in (fn [_ _] {:http {:url "/me" :on-ok [::me-loaded] :on-err [::me-failed]}}))
(rf/reg-event-fx
 ::login-failed
 (fn [{:keys [db]} [_ e]]
   (let [msg (get-in e [:error :message] "登录失败")]
     {:db (assoc db :login-error msg)
      :toast [:error msg]})))

(rf/reg-event-fx
 ::logout
 (fn [_ _] {:http {:method "POST" :url "/auth/logout" :on-ok [::init] :on-err [::init]}}))

(rf/reg-event-db ::catalog-loaded (fn [db [_ c]] (assoc db :catalog (:metrics c))))

;; ---------------------------------------------------------------- 对话
(rf/reg-event-db ::conversations-loaded (fn [db [_ r]] (assoc db :conversations (:items r))))

(rf/reg-event-fx
 ::select-conversation
 (fn [{:keys [db]} [_ id]]
   {:db (assoc db :active-conv id :runs {:order [] :by-id {}} :drawer {:open? false})
    :http {:url (str "/conversations/" id "/runs") :on-ok [::runs-loaded id]}}))

(rf/reg-event-db
 ::runs-loaded
 (fn [db [_ id r]]
   (if (not= id (:active-conv db))
     db
     (let [runs (map run/from-stored (:items r))]
       (assoc db :runs {:order (mapv :id runs) :by-id (into {} (map (juxt :id identity)) runs)})))))

(rf/reg-event-db
 ::new-conversation
 (fn [db _] (assoc db :active-conv nil :runs {:order [] :by-id {}} :drawer {:open? false})))

(rf/reg-event-db ::set-draft (fn [db [_ v]] (assoc db :draft v)))

;; ---------------------------------------------------------------- 问数
(defn- add-pending [db tmp-id question]
  (-> db
      (update-in [:runs :order] conj tmp-id)
      (assoc-in [:runs :by-id tmp-id] (run/new-run tmp-id question))))

(rf/reg-event-fx
 ::ask
 (fn [{:keys [db]} [_ question]]
   (let [q (some-> question str/trim)]
     (when (seq q)
       (let [tmp (str "tmp_" (random-uuid))
             from-composer? (= q (str/trim (or (:draft db) "")))
             db (-> db
                    (cond-> from-composer? (assoc :draft ""))
                    (add-pending tmp q))]
         (if-let [conv (:active-conv db)]
           {:db db
            :sse {:url (str "/conversations/" conv "/ask") :body {:question q} :tmp-id tmp}}
           {:db db
            :http {:method "POST" :url "/conversations" :body {:title q}
                   :on-ok [::conversation-created tmp q]
                   :on-err [::ask-failed tmp q from-composer?]}}))))))

(rf/reg-event-fx
 ::conversation-created
 (fn [{:keys [db]} [_ tmp q {:keys [id]}]]
   {:db (-> db (assoc :active-conv id)
            (update :conversations #(into [{:id id :title q}] %)))
    :sse {:url (str "/conversations/" id "/ask") :body {:question q} :tmp-id tmp}}))

;; 提问没发出去: 卡片上写明原因, 输入框里的文字还给用户。
(rf/reg-event-fx
 ::ask-failed
 (fn [{:keys [db]} [_ tmp q from-composer? {:keys [error status]}]]
   (let [msg (or (:message error) (str "提问没有发出" (when status (str " (" status ")"))))]
     {:db (-> db
              (cond-> from-composer? (assoc :draft q))
              (assoc-in [:runs :by-id tmp :status] :error)
              (assoc-in [:runs :by-id tmp :error] {:code (or (:code error) "unknown") :message msg}))
      :fx [[:toast [:error msg]]]})))

(rf/reg-event-fx
 ::rerun
 (fn [{:keys [db]} [_ run-id patch]]
   (let [q (get-in db [:runs :by-id run-id :question])
         tmp (str "tmp_" (random-uuid))]
     {:db (add-pending db tmp q)
      :sse {:url (str "/runs/" run-id "/rerun") :body {:plan_patch patch} :tmp-id tmp}})))

(rf/reg-event-db
 ::sse-event
 (fn [db [_ tmp-id {:keys [event data]}]]
   (let [cur-id (get-in db [:runs :alias tmp-id] tmp-id)
         db (if (and (= event :run) (:run_id data))
              (let [real (:run_id data)
                    r (get-in db [:runs :by-id tmp-id])]
                (-> db
                    (update-in [:runs :order] (fn [o] (mapv #(if (= % tmp-id) real %) o)))
                    (update-in [:runs :by-id] #(-> % (dissoc tmp-id) (assoc real r)))
                    (assoc-in [:runs :alias tmp-id] real)))
              db)
         id (get-in db [:runs :alias tmp-id] cur-id)]
     (update-in db [:runs :by-id id] run/apply-event event data))))

(rf/reg-event-fx
 ::feedback
 (fn [{:keys [db]} [_ run-id rating]]
   {:db (assoc-in db [:runs :by-id run-id :feedback] rating)
    :http {:method "POST" :url (str "/runs/" run-id "/feedback") :body {:rating rating :reasons []}}}))

;; ---------------------------------------------------------------- 界面状态
(rf/reg-event-db ::open-drawer (fn [db [_ run-id tab]] (assoc db :drawer {:open? true :run-id run-id :tab (or tab :scope)})))
(rf/reg-event-db ::close-drawer (fn [db _] (assoc-in db [:drawer :open?] false)))
(rf/reg-event-db ::drawer-tab (fn [db [_ tab]] (assoc-in db [:drawer :tab] tab)))
(rf/reg-event-db ::set-view (fn [db [_ run-id v]] (assoc-in db [:views run-id] v)))
