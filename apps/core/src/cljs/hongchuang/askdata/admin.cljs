(ns hongchuang.askdata.admin
  "管理页面的状态与事件 (06 §3.9): 用户与角色、数据权限 (行级策略/授权/模拟)、审计日志、问数运营。"
  (:require
   [clojure.string :as str]
   [re-frame.core :as rf]))

(defn- err-msg [e] (or (get-in e [:error :message]) (when (:humanized e) "请求参数不正确") "请求失败"))

(def permission-names
  {"ask" "问数" "sql.view" "查看 SQL" "export" "导出" "model.edit" "建模" "model.publish" "发布模型"
   "datasource.manage" "数据源管理" "kb.manage" "知识库管理" "policy.manage" "权限管理" "audit.read" "审计" "eval.run" "评测与运营"})

(defn- write [db k {:keys [method url body toast then]}]
  {:db (assoc-in db [:admin k :saving?] true)
   :http {:method method :url url :body body :on-ok [::written k toast then] :on-err [::write-failed k]}})

(rf/reg-event-fx
 ::written
 (fn [{:keys [db]} [_ k toast then _]]
   {:db (-> db (assoc-in [:admin k :saving?] false) (assoc-in [:admin k :modal] nil))
    :toast [:success toast]
    :fx [(when then [:dispatch then])]}))

(rf/reg-event-fx
 ::write-failed
 (fn [{:keys [db]} [_ k e]]
   {:db (-> db (assoc-in [:admin k :saving?] false) (assoc-in [:admin k :modal :error] (err-msg e)))
    :toast [:error (err-msg e)]}))

(rf/reg-event-db ::loaded (fn [db [_ k r]] (update-in db [:admin k] merge r {:loading? false :error nil})))
(rf/reg-event-fx
 ::failed
 (fn [{:keys [db]} [_ k e]]
   {:db (update-in db [:admin k] assoc :loading? false :error (err-msg e))
    :toast [:error (err-msg e)]}))
(rf/reg-event-db ::open-modal (fn [db [_ k m]] (assoc-in db [:admin k :modal] (merge {:open? true} m))))
(rf/reg-event-db ::close-modal (fn [db [_ k]] (assoc-in db [:admin k :modal] nil)))
(rf/reg-event-db ::edit-modal (fn [db [_ k path v]] (-> db (assoc-in (into [:admin k :modal :form] path) v)
                                                          (assoc-in [:admin k :modal :error] nil))))

;; ---------------------------------------------------------------- 用户与角色
(rf/reg-event-fx
 ::load-users
 (fn [{:keys [db]} _]
   {:db (assoc-in db [:admin :users :loading?] true)
    :http {:url "/admin/users" :on-ok [::loaded :users] :on-err [::failed :users]}}))

(defn attrs->rows [attrs] (vec (for [[k v] attrs] {:key (name k) :values (if (sequential? v) (vec v) [(str v)])})))
(defn rows->attrs [rows] (into {} (for [{:keys [key values]} rows :when (not (str/blank? key))] [(str/trim key) (vec values)])))

(rf/reg-event-fx
 ::save-user
 (fn [{:keys [db]} _]
   (let [{:keys [form]} (get-in db [:admin :users :modal])
         body (-> (select-keys form [:username :display_name :email :password :roles :status])
                  (assoc :attributes (rows->attrs (:attrs form))))]
     (write db :users {:method (if (:id form) "PUT" "POST") :url (str "/admin/users" (when (:id form) (str "/" (:id form))))
                       :body body :toast (if (:id form) "已保存用户" "已创建用户") :then [::load-users]}))))

(rf/reg-event-fx
 ::save-role
 (fn [{:keys [db]} _]
   (let [{:keys [form]} (get-in db [:admin :users :modal])]
     (write db :users {:method (if (:id form) "PUT" "POST") :url (str "/admin/roles" (when (:id form) (str "/" (:id form))))
                       :body (select-keys form [:code :name :permissions]) :toast "已保存角色" :then [::load-users]}))))

;; ---------------------------------------------------------------- 数据权限
(rf/reg-event-fx
 ::load-policies
 (fn [{:keys [db]} _]
   {:db (assoc-in db [:admin :policies :loading?] true)
    :fx [[:http {:url "/admin/policies" :on-ok [::loaded :policies] :on-err [::failed :policies]}]
         (when-not (get-in db [:admin :users :items]) [:dispatch [::load-users]])
         (when-not (get-in db [:model :meta])
           [:http {:url "/semantic/meta" :on-ok [:hongchuang.askdata.model.events/meta-loaded]}])]}))

(rf/reg-event-fx
 ::save-row-policy
 (fn [{:keys [db]} [_ form]]
   (let [form (or form (get-in db [:admin :policies :modal :form]))]
     (write db :policies {:method (if (:id form) "PUT" "POST") :url (str "/admin/policies/row" (when (:id form) (str "/" (:id form))))
                          :body (select-keys form [:name :role_id :dim_ref :op :value_expr :datasources :exempt_role_ids :enabled])
                          :toast "已保存行级策略, 立即生效" :then [::load-policies]}))))

(rf/reg-event-fx
 ::delete-row-policy
 (fn [{:keys [db]} [_ id]]
   (write db :policies {:method "DELETE" :url (str "/admin/policies/row/" id) :toast "已删除行级策略" :then [::load-policies]})))

(rf/reg-event-fx
 ::datasource-grant
 (fn [{:keys [db]} [_ role ds granted]]
   (write db :policies {:method "POST" :url "/admin/grants/datasource" :body {:role role :datasource ds :granted granted}
                        :toast (str (if granted "已授权 " "已取消授权 ") role " → " ds) :then [::load-policies]})))

(rf/reg-event-fx
 ::add-metric-grant
 (fn [{:keys [db]} _]
   (let [g (get-in db [:admin :policies :grant])]
     (write db :policies {:method "POST" :url "/admin/grants/metric" :body (select-keys g [:role :selector :effect])
                          :toast "已添加指标授权" :then [::grant-added]}))))

(rf/reg-event-fx
 ::grant-added
 (fn [{:keys [db]} _]
   {:db (assoc-in db [:admin :policies :grant] (select-keys (get-in db [:admin :policies :grant]) [:role]))
    :dispatch [::load-policies]}))

(rf/reg-event-db ::edit-grant (fn [db [_ k v]] (assoc-in db [:admin :policies :grant k] v)))

(rf/reg-event-db ::edit-col (fn [db [_ k v]] (assoc-in db [:admin :policies :col k] v)))

(rf/reg-event-fx
 ::save-column-policy
 (fn [{:keys [db]} [_ form]]
   (let [adding? (nil? form)
         {:keys [id role_id dim_ref mode]} (or form (get-in db [:admin :policies :col]))]
     (cond-> (write db :policies {:method (if id "PUT" "POST") :url (str "/admin/policies/column" (when id (str "/" id)))
                                  :body {:role_id (when-not (= "all" role_id) role_id) :dim_ref dim_ref :mode (or mode "mask")}
                                  :toast "已保存列级策略, 立即生效" :then [::load-policies]})
       adding? (update :db assoc-in [:admin :policies :col] {:role_id (:role_id (get-in db [:admin :policies :col])) :mode "mask"})))))

(rf/reg-event-fx
 ::delete-column-policy
 (fn [{:keys [db]} [_ id]]
   (write db :policies {:method "DELETE" :url (str "/admin/policies/column/" id) :toast "已删除列级策略" :then [::load-policies]})))

(rf/reg-event-fx
 ::delete-metric-grant
 (fn [{:keys [db]} [_ id]]
   (write db :policies {:method "DELETE" :url (str "/admin/grants/metric/" id) :toast "已删除指标授权" :then [::load-policies]})))

(rf/reg-event-db ::edit-sim (fn [db [_ k v]] (assoc-in db [:admin :policies :sim k] v)))

(rf/reg-event-fx
 ::simulate
 (fn [{:keys [db]} _]
   (let [{:keys [user_id question]} (get-in db [:admin :policies :sim])]
     (if (or (nil? user_id) (str/blank? question))
       {:toast [:warning "请选择用户并输入问题"]}
       {:db (update-in db [:admin :policies :sim] assoc :loading? true :result nil)
        :http {:method "POST" :url "/admin/policies/simulate" :body {:user_id user_id :question question}
               :on-ok [::simulated] :on-err [::sim-failed]}}))))

(rf/reg-event-db ::simulated (fn [db [_ r]] (update-in db [:admin :policies :sim] assoc :loading? false :result r)))
(rf/reg-event-fx ::sim-failed (fn [{:keys [db]} [_ e]] {:db (assoc-in db [:admin :policies :sim :loading?] false) :toast [:error (err-msg e)]}))

;; ---------------------------------------------------------------- 审计
(rf/reg-event-fx
 ::load-audit
 (fn [{:keys [db]} [_ page]]
   (let [{:keys [action actor_id object_id range]} (get-in db [:admin :audit :filter])
         page (or page 1)
         qs (str/join "&" (for [[k v] {"action" action "actor_id" actor_id "object_id" object_id
                                       "from" (first range) "to" (second range) "page" page "size" 30}
                                :when (and v (not= "" v))]
                            (str k "=" (js/encodeURIComponent (str v)))))]
     {:db (update-in db [:admin :audit] assoc :loading? true :page page)
      :fx [[:http {:url (str "/admin/audit?" qs) :on-ok [::loaded :audit] :on-err [::failed :audit]}]
           (when (and (not (get-in db [:admin :users :items])) (some #{"policy.manage"} (get-in db [:user :permissions])))
             [:dispatch [::load-users]])]})))

(rf/reg-event-db ::audit-view (fn [db [_ v]] (assoc-in db [:admin :audit :view] v)))

(rf/reg-event-fx
 ::audit-filter
 (fn [{:keys [db]} [_ k v]]
   {:db (assoc-in db [:admin :audit :filter k] v)
    :dispatch [::load-audit 1]}))

;; ---------------------------------------------------------------- 问数运营
(rf/reg-event-fx
 ::load-runs
 (fn [{:keys [db]} _]
   (let [{:keys [kind days open_only]} (merge {:kind "all" :days 30} (get-in db [:admin :runs :filter]))]
     {:db (assoc-in db [:admin :runs :loading?] true)
      :fx [[:http {:url (str "/admin/runs?kind=" kind "&days=" days (when open_only "&open_only=true"))
                   :on-ok [::loaded :runs] :on-err [::failed :runs]}]
           (when-not (get-in db [:model :meta])
             [:http {:url "/semantic/meta" :on-ok [:hongchuang.askdata.model.events/meta-loaded]}])]})))

(rf/reg-event-fx
 ::runs-filter
 (fn [{:keys [db]} [_ k v]]
   (cond-> {:db (assoc-in db [:admin :runs :filter k] v)}
     (not= :merge k) (assoc :dispatch [::load-runs]))))

(rf/reg-event-fx
 ::review
 (fn [{:keys [db]} [_ run-id status]]
   (write db :runs {:method "POST" :url (str "/admin/runs/" run-id "/review") :body {:status status}
                    :toast (if (= "dismissed" status) "已忽略" "已标记为已处理") :then [::load-runs]})))

(rf/reg-event-fx
 ::case-from-run
 (fn [{:keys [db]} _]
   (let [{:keys [form]} (get-in db [:admin :runs :modal])]
     (write db :runs {:method "POST" :url "/admin/cases-from-run"
                      :body (select-keys form [:run_id :code :expect_intent :expect_metrics :title])
                      :toast (str "已加为验收用例 " (:code form)) :then [::load-runs]}))))

(rf/reg-event-fx
 ::check-terms
 (fn [_ [_ question]]
   {:fx [[:dispatch [:hongchuang.askdata.terms/link-test question]]
         [:dispatch [:hongchuang.askdata.events/navigate :terms {}]]]}))

(rf/reg-sub ::state (fn [db [_ k]] (get-in db [:admin k])))
